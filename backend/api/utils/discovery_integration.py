# backend/api/utils/discovery_integration.py
"""
Integration module for diversity algorithms with discovery route generation

This module provides functions to enhance the existing route generation
with Fréchet distance, Angular diversity, and Pareto front optimization.
"""

from typing import List, Dict, Tuple
import logging

from api.utils.route_diversity import (
    composite_diversity_score,
    build_pareto_front,
    frechet_distance,
    angular_diversity,
    poi_uniqueness_score,
)

logger = logging.getLogger(__name__)


def calculate_route_diversity_metrics(routes: List[Dict]) -> List[Dict]:
    """
    Calculate diversity scores for all routes

    For each route, calculates its minimum diversity score against all other routes.
    This is used to filter out routes that are too similar to others.

    Args:
        routes: List of route dicts with 'coords' field
               Each route should have: coords (list of (lat, lon) tuples)

    Returns:
        Same routes list with 'diversity_score' added to each route

    """
    if len(routes) <= 1:
        # Single route has no diversity comparison
        for route in routes:
            route["diversity_score"] = 1.0
        return routes

    logger.info(f"Calculating diversity for {len(routes)} routes...")

    for i, route in enumerate(routes):
        diversity_scores = []

        for j, other_route in enumerate(routes):
            if i == j:
                continue

            try:
                # Calculate composite diversity
                diversity = composite_diversity_score(route, other_route)
                diversity_scores.append(diversity)

            except Exception as e:
                logger.warning(
                    f"Error calculating diversity between routes {i} and {j}: {e}"
                )
                diversity_scores.append(0.5)  # Default moderate diversity

        # Store minimum diversity (most similar other route)
        route["diversity_score"] = min(diversity_scores) if diversity_scores else 1.0

    return routes


def filter_by_diversity_threshold(
    routes: List[Dict], min_diversity: float = 0.35
) -> List[Dict]:
    """
    Filter routes by minimum diversity threshold

    Args:
        routes: List of routes with 'diversity_score' and 'poi_score'
        min_diversity: Minimum diversity threshold (0-1)

    Returns:
        Filtered list of diverse routes
    """
    if not routes:
        return []

    # Sort by POI score (keep best routes)
    sorted_routes = sorted(routes, key=lambda r: r.get("poi_score", 0), reverse=True)

    diverse_routes = []

    for route in sorted_routes:
        # First route always included
        if not diverse_routes:
            diverse_routes.append(route)
            continue

        # Check diversity against already-selected routes
        min_div = min(
            composite_diversity_score(route, selected) for selected in diverse_routes
        )

        if min_div >= min_diversity:
            diverse_routes.append(route)
        else:
            logger.debug(
                f"Filtered route with diversity {min_div:.2f} "
                f"(below threshold {min_diversity:.2f})"
            )

    logger.info(
        f"Diversity filtering: {len(diverse_routes)}/{len(routes)} routes kept "
        f"(threshold: {min_diversity:.2f})"
    )

    return diverse_routes


def apply_pareto_optimization(
    routes: List[Dict], objectives: List[str] = None, budget_m: float = None
) -> List[Dict]:
    """
    Apply Pareto front optimisation to routes.
    """
    if objectives is None:
        objectives = ["distance_deviation", "poi_score", "diversity_score"]

    # Ensure defaults for missing fields
    for route in routes:
        route.setdefault("diversity_score", 0.5)
        route.setdefault("poi_score", 70)

    pareto_front = build_pareto_front(routes, objectives, budget_m=budget_m)

    logger.info(
        f"Pareto optimisation: {len(pareto_front)}/{len(routes)} on front "
        f"({len(routes) - len(pareto_front)} dominated)"
    )

    return pareto_front


def prepare_routes_for_diversity(routes: List[Dict]) -> List[Dict]:
    """
    Prepare routes for diversity calculation

    Ensures all routes have the required 'coords' and 'pois' fields
    in the format expected by diversity algorithms.

    Args:
        routes: List of routes from discovery generation

    Returns:
        Routes with standardized format
    """
    prepared = []

    for route in routes:
        # Extract coordinates
        if "path_coords" in route:
            # LonLat format from API
            coords = [(lat, lon) for lon, lat in route["path_coords"]]
        elif "coords" in route:
            # Already in correct format
            coords = route["coords"]
        else:
            logger.warning("Route missing coordinates, skipping")
            continue

        # Prepare POIs
        pois = []
        if "pois_along_route" in route:
            for poi in route["pois_along_route"]:
                pois.append({"name": poi.get("name", ""), "kind": poi.get("kind", "")})
        elif "end_poi" in route and route["end_poi"]:
            pois.append(
                {
                    "name": route["end_poi"].get("name", ""),
                    "kind": route["end_poi"].get("kind", ""),
                }
            )

        # Create prepared route
        prepared_route = {
            **route,  # Keep all original fields
            "coords": coords,
            "pois": pois,
            "distance": route.get("distance", route.get("path_distance_m", 0)),
            "poi_score": route.get("poi_score", route.get("score", 70)),
        }

        prepared.append(prepared_route)

    return prepared


def enhance_discovery_routes(
    routes: List[Dict],
    max_routes: int = 5,
    use_pareto: bool = True,
    min_diversity: float = 0.35,
    budget_m: float = None,
) -> List[Dict]:
    """
    Enhance routes with diversity scoring, Pareto optimisation, and fill-back.

    Args:
        routes:       Raw routes from discovery generation (k+2 surplus)
        max_routes:   Number of routes to return (= k requested by user)
        use_pareto:   Whether to apply Pareto optimisation (default True)
        min_diversity: Minimum composite diversity threshold (0-1)
        budget_m:     Target distance in metres — used for distance_deviation
                      objective so routes aren't penalised for being slightly
                      longer if they reach a better POI

    Returns:
        List of max_routes enhanced routes, always exactly max_routes long
        if enough candidates exist.
    """
    if not routes:
        return []

    logger.info(f"Enhancing {len(routes)} routes (max_routes={max_routes})")

    # Step 1: Prepare — normalise coords and POI fields
    prepared = prepare_routes_for_diversity(routes)
    logger.info(f"Prepared {len(prepared)} routes")

    if len(prepared) <= max_routes:
        # Not enough surplus to filter — return all sorted by poi_score
        for r in prepared:
            r["diversity_score"] = 1.0
        return sorted(prepared, key=lambda r: r.get("poi_score", 0), reverse=True)

    # Step 2: Compute pairwise diversity FIRST so Pareto has real values
    prepared = calculate_route_diversity_metrics(prepared)

    if use_pareto:
        # Step 3: Pareto front on (distance_deviation, poi_score, diversity_score)
        pareto_routes = apply_pareto_optimization(prepared, budget_m=budget_m)
        logger.info(f"Pareto front: {len(pareto_routes)} routes")

        # Step 4: Fill back if Pareto pruned too many
        # Add best non-Pareto routes by poi_score until we have max_routes
        if len(pareto_routes) < max_routes:
            pareto_ids = {id(r) for r in pareto_routes}
            fill_candidates = sorted(
                [r for r in prepared if id(r) not in pareto_ids],
                key=lambda r: (r.get("poi_score", 0) + r.get("diversity_score", 0)),
                reverse=True,
            )
            needed = max_routes - len(pareto_routes)
            pareto_routes = pareto_routes + fill_candidates[:needed]
            logger.info(f"Filled back to {len(pareto_routes)} routes")

        candidates = pareto_routes
    else:
        candidates = prepared

    # Step 5: Sort by blended score and return top max_routes
    # Blend: 70% poi_score (normalised 0-1) + 30% diversity_score
    max_poi = max((r.get("poi_score", 0) for r in candidates), default=1) or 1
    final = sorted(
        candidates,
        key=lambda r: (
            0.7 * (r.get("poi_score", 0) / max_poi) + 0.3 * r.get("diversity_score", 0)
        ),
        reverse=True,
    )[:max_routes]

    logger.info(f"Final: {len(final)} routes returned")
    return final


def get_diversity_comparison_report(routes: List[Dict]) -> Dict:
    """
    Generate diversity comparison report for analysis

    Args:
        routes: Routes with diversity scores

    Returns:
        Report dict with statistics
    """
    if len(routes) < 2:
        return {
            "num_routes": len(routes),
            "avg_diversity": 1.0,
            "min_diversity": 1.0,
            "max_diversity": 1.0,
        }

    diversity_scores = [r.get("diversity_score", 0) for r in routes]

    # Calculate pairwise metrics
    frechet_distances = []
    angular_diversities = []

    for i in range(len(routes)):
        for j in range(i + 1, len(routes)):
            try:
                freq = frechet_distance(routes[i]["coords"], routes[j]["coords"])
                frechet_distances.append(freq)

                ang = angular_diversity(routes[i]["coords"], routes[j]["coords"])
                angular_diversities.append(ang)
            except:
                pass

    return {
        "num_routes": len(routes),
        "avg_diversity": sum(diversity_scores) / len(diversity_scores),
        "min_diversity": min(diversity_scores),
        "max_diversity": max(diversity_scores),
        "avg_frechet_m": sum(frechet_distances) / len(frechet_distances)
        if frechet_distances
        else 0,
        "avg_angular": sum(angular_diversities) / len(angular_diversities)
        if angular_diversities
        else 0,
    }
