"""
Route Diversity Algorithms

Implements multiple diversity metrics for route recommendation:
1. Fréchet Distance - Sequence-aware path similarity
2. Angular Diversity - Directional difference
3. POI Uniqueness - Different places visited
4. Composite Score - Weighted combination
5. Pareto Front - Multi-objective optimization
"""

import numpy as np
from math import radians, cos, sin, asin, sqrt, atan2, degrees
from typing import List, Dict, Tuple
import logging

logger = logging.getLogger(__name__)


def haversine_distance(
    coord1: Tuple[float, float], coord2: Tuple[float, float]
) -> float:
    """Calculate great-circle distance between two coordinates in meters"""
    lat1, lon1 = coord1
    lat2, lon2 = coord2

    lat1, lon1, lat2, lon2 = map(radians, [lat1, lon1, lat2, lon2])

    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlon / 2) ** 2
    c = 2 * asin(sqrt(a))

    return c * 6371000


def calculate_bearing(
    coord1: Tuple[float, float], coord2: Tuple[float, float]
) -> float:
    """Calculate compass bearing from coord1 to coord2 (0-360 degrees)"""
    lat1, lon1 = map(radians, coord1)
    lat2, lon2 = map(radians, coord2)

    dlon = lon2 - lon1
    x = sin(dlon) * cos(lat2)
    y = cos(lat1) * sin(lat2) - sin(lat1) * cos(lat2) * cos(dlon)

    bearing = atan2(x, y)
    bearing = degrees(bearing)
    bearing = (bearing + 360) % 360

    return bearing


def frechet_distance(
    route1_coords: List[Tuple[float, float]], route2_coords: List[Tuple[float, float]]
) -> float:
    """
    Calculate discrete Fréchet distance between two routes

    Returns distance in meters. Lower = more similar.

    Interpretation:
        0-100m: Nearly identical
        100-500m: Very similar
        500-1000m: Moderately similar
        1000m+: Different routes
    """
    MAX_PTS = 25

    def _downsample(coords, max_pts):
        if len(coords) <= max_pts:
            return coords
        step = len(coords) / max_pts
        return [coords[int(i * step)] for i in range(max_pts)]

    route1_coords = _downsample(route1_coords, MAX_PTS)
    route2_coords = _downsample(route2_coords, MAX_PTS)

    n = len(route1_coords)
    m = len(route2_coords)

    if n == 0 or m == 0:
        return float("inf")

    ca = np.zeros((n, m))
    ca[0][0] = haversine_distance(route1_coords[0], route2_coords[0])

    for i in range(1, n):
        ca[i][0] = max(
            ca[i - 1][0], haversine_distance(route1_coords[i], route2_coords[0])
        )

    for j in range(1, m):
        ca[0][j] = max(
            ca[0][j - 1], haversine_distance(route1_coords[0], route2_coords[j])
        )

    for i in range(1, n):
        for j in range(1, m):
            dist = haversine_distance(route1_coords[i], route2_coords[j])
            ca[i][j] = max(dist, min(ca[i - 1][j], ca[i][j - 1], ca[i - 1][j - 1]))

    return ca[n - 1][m - 1]


def angular_diversity(
    route1_coords: List[Tuple[float, float]],
    route2_coords: List[Tuple[float, float]],
    num_sectors: int = 8,
) -> float:
    """
    Calculate angular diversity based on compass sectors (0-1, 1=different)
    """

    def get_sectors(coords):
        if len(coords) < 2:
            return set()

        sectors = set()
        for i in range(len(coords) - 1):
            bearing = calculate_bearing(coords[i], coords[i + 1])
            sector = int(bearing / (360 / num_sectors)) % num_sectors
            sectors.add(sector)

        return sectors

    sectors1 = get_sectors(route1_coords)
    sectors2 = get_sectors(route2_coords)

    if not sectors1 or not sectors2:
        return 0.0

    intersection = len(sectors1 & sectors2)
    union = len(sectors1 | sectors2)

    if union == 0:
        return 0.0

    return 1 - (intersection / union)


def poi_uniqueness_score(route1_pois: List[Dict], route2_pois: List[Dict]) -> float:
    """
    Calculate POI uniqueness (0-1, 1=completely different)
    """

    if not route1_pois or not route2_pois:
        return 1.0

    names1 = set(poi.get("name", "") for poi in route1_pois if poi.get("name"))
    names2 = set(poi.get("name", "") for poi in route2_pois if poi.get("name"))

    if names1 or names2:
        name_intersection = len(names1 & names2)
        name_union = len(names1 | names2)
        name_overlap = name_intersection / name_union if name_union > 0 else 0
    else:
        name_overlap = 0

    kinds1 = set(poi.get("kind", "") for poi in route1_pois if poi.get("kind"))
    kinds2 = set(poi.get("kind", "") for poi in route2_pois if poi.get("kind"))

    if kinds1 or kinds2:
        kind_intersection = len(kinds1 & kinds2)
        kind_union = len(kinds1 | kinds2)
        kind_overlap = kind_intersection / kind_union if kind_union > 0 else 0
    else:
        kind_overlap = 0

    total_overlap = 0.7 * name_overlap + 0.3 * kind_overlap

    return 1 - total_overlap


def composite_diversity_score(
    route1: Dict,
    route2: Dict,
    weights: Tuple[float, float, float] = (0.4, 0.3, 0.3),
    frechet_threshold: float = 2000.0,
) -> float:
    """
    Calculate composite diversity (0-1, 1=very different)

    Interpretation:
        0.0-0.3: Too similar (reject)
        0.3-0.4: Borderline
        0.4-0.6: Good diversity
        0.6+: Very diverse
    """

    w_frechet, w_angular, w_poi = weights

    frechet = frechet_distance(route1["coords"], route2["coords"])
    frechet_normalized = min(frechet / frechet_threshold, 1.0)

    angular = angular_diversity(route1["coords"], route2["coords"])

    poi_unique = poi_uniqueness_score(route1.get("pois", []), route2.get("pois", []))

    diversity = (
        w_frechet * frechet_normalized + w_angular * angular + w_poi * poi_unique
    )

    return diversity


def is_dominated(
    route: Dict,
    other_routes: List[Dict],
    objectives: List[str] = ["distance_deviation", "poi_score", "diversity_score"],
) -> bool:
    """
    Check if route is Pareto-dominated by any other route.

    A route R is dominated if there exists another route R' such that:
    - R' is strictly better than R on at least one objective, AND
    - R' is not worse than R on any objective

    Uses object identity (is) not equality (==) to skip self-comparison,
    so routes without an 'id' field are handled correctly.

    Objectives:
        distance_deviation: deviation from time budget (minimise — lower is better)
        poi_score:          POI relevance score (maximise)
        diversity_score:    geometric diversity vs other routes (maximise)
    """
    for other in other_routes:
        if other is route:
            continue

        dominates = True  # other dominates route on all objectives
        strictly_better = False  # other is strictly better on at least one

        for obj in objectives:
            route_val = route.get(obj, 0)
            other_val = other.get(obj, 0)

            # distance_deviation: minimise (lower is better)
            if obj == "distance_deviation":
                if other_val > route_val:
                    dominates = False
                    break
                elif other_val < route_val:
                    strictly_better = True
            else:
                # poi_score, diversity_score: maximise (higher is better)
                if other_val < route_val:
                    dominates = False
                    break
                elif other_val > route_val:
                    strictly_better = True

        if dominates and strictly_better:
            return True

    return False


def build_pareto_front(
    candidate_routes: List[Dict], objectives: List[str] = None, budget_m: float = None
) -> List[Dict]:
    """
    Build Pareto front from candidate routes.

    Args:
        candidate_routes: Routes with poi_score and diversity_score already set
        objectives:       Objective names (default: distance_deviation, poi_score,
                          diversity_score)
        budget_m:         Target route distance in metres. Used to compute
                          distance_deviation. If None, uses route's own distance
                          as deviation (all routes treated equally on distance).

    Returns:
        Non-dominated routes (Pareto front). Always returns at least one route.
    """
    if not candidate_routes:
        return []

    if objectives is None:
        objectives = ["distance_deviation", "poi_score", "diversity_score"]

    # Compute distance_deviation for each route
    for route in candidate_routes:
        dist = route.get("distance", 0)
        if budget_m and budget_m > 0:
            route["distance_deviation"] = abs(dist - budget_m) / budget_m
        else:
            route["distance_deviation"] = 0.0

    pareto_front = [
        route
        for route in candidate_routes
        if not is_dominated(route, candidate_routes, objectives)
    ]

    # Safety: always return at least one route
    if not pareto_front:
        pareto_front = [max(candidate_routes, key=lambda r: r.get("poi_score", 0))]

    logger.info(
        f"Pareto front: {len(pareto_front)}/{len(candidate_routes)} routes "
        f"({len(pareto_front)/len(candidate_routes)*100:.0f}% non-dominated)"
    )

    return pareto_front


def compare_similarity_methods(route1: Dict, route2: Dict) -> Dict:
    """
    Compare all metrics for analysis/reporting
    """
    frechet = frechet_distance(route1["coords"], route2["coords"])

    return {
        "frechet_distance_m": frechet,
        "frechet_normalized": min(frechet / 2000, 1.0),
        "angular_diversity": angular_diversity(route1["coords"], route2["coords"]),
        "poi_uniqueness": poi_uniqueness_score(
            route1.get("pois", []), route2.get("pois", [])
        ),
        "composite_diversity": composite_diversity_score(route1, route2),
    }
