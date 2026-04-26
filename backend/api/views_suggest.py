from django.http import JsonResponse, HttpResponseBadRequest
from django.views.decorators.http import require_GET
from django.contrib.gis.geos import Point
from django.contrib.gis.measure import D

import time
import networkx as nx
import json

from pois.models import POI
from api.utils.graph import (
    load_graph,
    as_simple_digraph,
    nearest_node,
    path_length_m,
    path_coords_lonlat,
    astar_heuristic,
    calculate_bearing,
    calculate_jaccard_similarity,
    path_to_edges,
    penalize_edges,
    frechet_similarity,
    bidirectional_astar_path,
)
from api.utils.graph_cache import get_simple_graph, nearest_node_fast, nodes_in_radius
from api.utils.directions import generate_directions

DEFAULT_PACE = 80.0

# Diversity configuration constants
DISTANCE_MIN_FACTOR = 0.85
DISTANCE_MAX_FACTOR = 1.15
NON_LOOP_SIMILARITY_MAX = 0.5  # 50% max overlap between routes
LOOP_OUT_RETURN_SIMILARITY_MAX = (
    0.5  # 50% max overlap outbound vs return
)
LOOP_INTER_SIMILARITY_MAX = (
    0.6  # 60% max overlap between different loops
)
EDGE_PENALTY_MULTIPLIER = 3.0
LOOP_FORWARD_PENALTY = 7.5  # Heavily penalize using exact outbound edges
LOOP_REVERSE_PENALTY = 2.5  # Lightly penalize reverse direction
CANDIDATES_PER_SECTOR = 5  # Backup candidates per direction
MAX_CANDIDATES_TO_TRY = 75  # Performance limit
MAX_TIME_BUDGET = (
    15.0
)
MIN_ANGULAR_SEPARATION = 30.0
FRECHET_MIN_DISTANCE_M = 150.0

_POI_CATEGORY_ALIASES = {
    "pub": "bar",
    "pubs": "bar",
    "bars": "bar",
    "cafes": "cafe",
    "parks": "park",
    "restaurants": "restaurant",
}


def _normalise_poi_kind(kind):
    if not kind:
        return kind
    return _POI_CATEGORY_ALIASES.get(
        kind.lower().strip(), kind.lower().strip()
    )  # Routes with Fréchet distance below this are rejected as too similar


def _end_poi_bonus_for_path(coords_lonlat, near_kind, radius_m):
    if not near_kind or not coords_lonlat:
        return 0.0, None, None, None

    try:
        r = float(radius_m)
        if r <= 0:
            return 0.0, None, None, None
    except (TypeError, ValueError):
        return 0.0, None, None, None

    end_lon, end_lat = coords_lonlat[-1]
    end_point = Point(end_lon, end_lat, srid=4326)

    # Geography field supports dwithin with meters directly
    qs = POI.objects.filter(
        category__iexact=near_kind, geom__dwithin=(end_point, D(m=r))
    )

    poi = qs.first()
    if poi:
        return 0.2, poi.id, poi.name, poi.category
    return 0.0, None, None, None


def select_diverse_candidates(G, start, candidates, k, candidates_per_sector=5):
    """
    Select geographically diverse candidates using angular sectors.
    Divides 360Â° into k sectors and picks best candidates from each direction.

    Args:
        G: Graph
        start: Start node ID
        candidates: List of (score, node, bearing) tuples
        k: Number of sectors (usually same as number of routes wanted)
        candidates_per_sector: How many backups per sector

    Returns:
        List of diverse candidate nodes
    """
    if not candidates:
        return []

    # Divide 360Â° into k sectors
    sector_size = 360.0 / k

    # Organize candidates by sector
    sectors = {i: [] for i in range(k)}

    for candidate in candidates:
        bearing = candidate[2]
        sector = int(bearing / sector_size) % k
        sectors[sector].append(candidate)

    # Sort each sector by score and pick top candidates
    diverse_candidates = []
    for sector_id in range(k):
        sector_candidates = sectors[sector_id]
        sector_candidates.sort(key=lambda x: x[0])  # Sort by score (best first)
        # Take up to candidates_per_sector from each sector
        for candidate in sector_candidates[:candidates_per_sector]:
            diverse_candidates.append(candidate)

    return diverse_candidates


def generate_non_loop_routes(
    G, start, target_distance, k, near_kind=None, radius_m=400.0, t0=None, seen_poi_ids=None
):
    """
    Generate diverse non-loop routes with ENFORCED POI constraints.

    Algorithm:
    1. If near_kind specified, ONLY use POI nodes as destinations
    2. If no near_kind, use regular nodes
    3. Apply angular diversity (sector-based selection)
    4. Generate routes with A* pathfinding
    5. Check Jaccard similarity with existing routes
    6. Reject routes with >50% overlap

    Args:
        G: Graph (simplified DiGraph)
        start: Start node ID
        target_distance: Desired route length in meters
        k: Number of diverse routes to generate
        near_kind: Optional POI category to REQUIRE at endpoint
        radius_m: POI search radius
        t0: Start time for timeout checking

    Returns:
        List of route feature dicts
    """
    if t0 is None:
        t0 = time.time()

    lo = target_distance * DISTANCE_MIN_FACTOR
    hi = target_distance * DISTANCE_MAX_FACTOR

    # Step 1: Find POI or regular candidates with bearings
    scored = []

    if near_kind:
        # Only use POIs as destinations
        start_lat = G.nodes[start]["y"]
        start_lon = G.nodes[start]["x"]
        start_point = Point(start_lon, start_lat, srid=4326)

        # Search in larger radius to find enough POIs
        search_radius = target_distance * 1.5

        pois = POI.objects.filter(
            category__iexact=near_kind, geom__dwithin=(start_point, D(m=search_radius))
        ).exclude(id__in=seen_poi_ids or [])

        poi_list = list(pois[:50])
        print(
            f"[POI ENFORCED] Found {len(poi_list)} {near_kind} POIs in {search_radius:.0f}m radius"
        )

        for poi in poi_list:
            try:
                poi_lat = poi.geom.y
                poi_lon = poi.geom.x
                poi_node = nearest_node_fast(poi_lat, poi_lon)

                # Estimate distance to POI
                h = astar_heuristic(start, poi_node, G)

                # More lenient distance check for POIs
                if h < lo * 0.4 or h > hi * 2.0:
                    continue

                bearing = calculate_bearing(G, start, poi_node)
                score = abs(h - target_distance)
                scored.append(
                    (score, poi_node, bearing, poi.id, poi.name, poi.category)
                )

            except Exception as e:
                print(f"Skipping POI {poi.id}: {e}")
                continue

        print(f"[POI ENFORCED] {len(scored)} POIs in acceptable distance range")

        if not scored:
            print(f"[POI ENFORCED] No {near_kind} POIs found in acceptable range!")
            return []

    else:
        # Regular mode — KDTree annulus query instead of full graph scan
        start_lat = G.nodes[start]["y"]
        start_lon = G.nodes[start]["x"]
        outer_nodes = nodes_in_radius(start_lat, start_lon, hi * 1.5)
        for n, d in outer_nodes:
            if n == start:
                continue
            y, x = d.get("y"), d.get("x")
            if y is None or x is None:
                continue
            h = astar_heuristic(start, n, G)
            if h < lo * 0.5 or h > hi * 1.5:
                continue
            bearing = calculate_bearing(G, start, n)
            score = abs(h - target_distance)
            scored.append((score, n, bearing, None, None, None))

    if not scored:
        return []

    # Step 2: Apply angular diversity with minimum separation
    scored.sort(key=lambda x: x[0])  # best (lowest error) first

    sector_size = 360.0 / k
    sectors = {i: [] for i in range(k)}
    for candidate in scored:
        bearing = candidate[2]
        sector = int(bearing / sector_size) % k
        sectors[sector].append(candidate)

    # Primary: one best candidate per sector (enforces angular spread)
    primary_candidates = []
    used_bearings = []

    for sector_id in range(k):
        sector_candidates = sectors[sector_id]
        sector_candidates.sort(key=lambda x: x[0])
        for candidate in sector_candidates[:CANDIDATES_PER_SECTOR]:
            bearing = candidate[2]
            min_sep = float("inf")
            for ub in used_bearings:
                diff = abs(bearing - ub)
                if diff > 180:
                    diff = 360 - diff
                min_sep = min(min_sep, diff)
            if not used_bearings or min_sep >= MIN_ANGULAR_SEPARATION:
                primary_candidates.append(candidate)
                used_bearings.append(bearing)
                break

    if not primary_candidates:
        primary_candidates = [sectors[i][0] for i in range(k) if sectors[i]]

    # Backup: remaining candidates from all sectors, sorted by score
    # These are tried if primary candidates fail diversity or pathing checks
    primary_set = set(id(c) for c in primary_candidates)
    backup_candidates = [
        c for sector_id in range(k)
        for c in sectors[sector_id]
        if id(c) not in primary_set
    ]
    backup_candidates.sort(key=lambda x: x[0])

    diverse_candidates = primary_candidates + backup_candidates

    # Step 3: Generate routes with diversity enforcement
    accepted_routes = []
    accepted_paths = []
    tried = 0

    for candidate_data in diverse_candidates:
        tried += 1
        if tried > MAX_CANDIDATES_TO_TRY:
            break

        if time.time() - t0 > MAX_TIME_BUDGET:
            break

        # Unpack candidate data (handle both POI and non-POI)
        if len(candidate_data) >= 6:
            score, end, bearing, poi_id, poi_name, poi_category = candidate_data
        else:
            # Old format (score, node, bearing) or just node
            if isinstance(candidate_data, tuple) and len(candidate_data) >= 2:
                score, end = candidate_data[0], candidate_data[1]
            else:
                end = candidate_data
            poi_id, poi_name, poi_category = None, None, None

        # Bidirectional A* for outbound path
        try:
            path = bidirectional_astar_path(
                G,
                start,
                end,
                heuristic=lambda u, v: astar_heuristic(u, v, G),
                weight="length",
            )
        except Exception:
            try:
                path = nx.astar_path(
                    G,
                    start,
                    end,
                    heuristic=lambda u, v: astar_heuristic(u, v, G),
                    weight="length",
                )
            except (nx.NetworkXNoPath, nx.NodeNotFound):
                continue

        length_m = path_length_m(G, path)

        # Check if length is acceptable
        if not (lo <= length_m <= hi):
            continue

        # Step 4: Check similarity with existing routes
        max_similarity = 0.0
        for existing_path in accepted_paths:
            similarity = calculate_jaccard_similarity(path, existing_path)
            max_similarity = max(max_similarity, similarity)

        # Reject if too similar by Jaccard (edge overlap)
        if max_similarity > NON_LOOP_SIMILARITY_MAX:
            continue

        # Reject if too similar by Fréchet distance (geometric shape).
        # Catches parallel routes that share no edges but trace the same corridor.
        coords = path_coords_lonlat(G, path)
        frechet_too_similar = False
        for accepted_route in accepted_routes:
            existing_coords = accepted_route["geometry"]["coordinates"]
            if frechet_similarity(coords, existing_coords, FRECHET_MIN_DISTANCE_M):
                frechet_too_similar = True
                break
        if frechet_too_similar:
            continue

        # Step 5: Calculate score and accept route
        # coords already computed above for Fréchet check

        # Base score: accuracy to target distance
        accuracy_score = 1.0 - abs(length_m - target_distance) / max(
            target_distance, 1.0
        )
        accuracy_score = max(0.0, accuracy_score)

        # POI bonus - use POI info from candidate if available
        if poi_id:
            poi_bonus = 0.2
        else:
            poi_bonus = 0.0

        # Diversity bonus
        diversity_bonus = (1.0 - max_similarity) * 0.1

        total_score = accuracy_score + poi_bonus + diversity_bonus
        total_score = min(total_score, 1.0)

        # Generate directions
        directions = generate_directions(G, path)

        # Create route feature
        route = {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": coords},
            "properties": {
                "route_type": "non-loop",
                "length_m": round(length_m, 1),
                "duration_s": int(length_m / DEFAULT_PACE * 60),
                "score": round(total_score, 3),
                "max_similarity": round(max_similarity, 3),
                "bearing_deg": round(bearing if len(candidate_data) >= 3 else 0, 1),
                "end_poi_id": poi_id,
                "end_poi_name": poi_name,
                "end_poi_category": poi_category,
                "directions": directions,
            },
        }

        accepted_routes.append(route)
        accepted_paths.append(path)

        if len(accepted_routes) >= k:
            break

    return accepted_routes


def generate_loop_routes(
    G, start, target_distance, k, near_kind=None, radius_m=400.0, t0=None, seen_poi_ids=None
):

    if t0 is None:
        t0 = time.time()

    # Calculate distance budgets - VERY RELAXED FOR USABILITY
    midpoint_distance = target_distance / 2.0
    acceptable_outbound_lo = midpoint_distance * 0.50  # Was 0.70
    acceptable_outbound_hi = midpoint_distance * 1.60  # Was 1.40
    acceptable_return_lo = midpoint_distance * 0.40  # Was 0.60
    acceptable_return_hi = midpoint_distance * 1.70  # Was 1.50

    # Overall loop distance bounds - VERY RELAXED
    loop_lo = target_distance * 0.60  # Was 0.75
    loop_hi = target_distance * 1.40  # Was 1.25

    print(f"\n=== Loop Generation Debug ===")
    print(f"Target distance: {target_distance:.0f}m")
    print(f"Midpoint target: {midpoint_distance:.0f}m")
    print(
        f"Outbound acceptable: [{acceptable_outbound_lo:.0f}, {acceptable_outbound_hi:.0f}]m"
    )
    print(
        f"Return acceptable: [{acceptable_return_lo:.0f}, {acceptable_return_hi:.0f}]m"
    )
    print(f"Total acceptable: [{loop_lo:.0f}, {loop_hi:.0f}]m")

    # Step 1: Find midpoint candidates with better diversity
    candidates = []

    # POI candidates
    if near_kind:
        start_lat = G.nodes[start]["y"]
        start_lon = G.nodes[start]["x"]
        start_point = Point(start_lon, start_lat, srid=4326)
        search_radius = midpoint_distance * 1.5

        pois = POI.objects.filter(
            category__iexact=near_kind, geom__dwithin=(start_point, D(m=search_radius))
        ).exclude(id__in=seen_poi_ids or [])



        poi_list = list(pois[:30])
        print(
            f"[LOOP POI ENFORCED] Found {len(poi_list)} {near_kind} POIs in {search_radius:.0f}m radius"
        )

        for poi in poi_list:
            try:
                poi_lat = poi.geom.y
                poi_lon = poi.geom.x
                poi_node = nearest_node_fast(poi_lat, poi_lon)
                distance = astar_heuristic(start, poi_node, G)

                if (
                    distance < midpoint_distance * 0.5
                    or distance > midpoint_distance * 1.5
                ):
                    continue

                bearing = calculate_bearing(G, start, poi_node)
                score = abs(distance - midpoint_distance) * 0.3  # Even higher priority
                candidates.append(
                    (score, poi_node, bearing, poi.id, poi.name, poi.category)
                )
            except Exception:
                continue

        print(f"[LOOP POI ENFORCED] {len(candidates)} POIs in acceptable range")

        # If POI is specified, ONLY use POI candidates
        if not candidates:
            print(
                f"[LOOP POI ENFORCED] No {near_kind} POIs found - cannot generate routes!"
            )
            return []

    else:
        start_lat = G.nodes[start]["y"]
        start_lon = G.nodes[start]["x"]
        outer_nodes = nodes_in_radius(start_lat, start_lon, midpoint_distance * 1.5)
        for n, d in outer_nodes:
            if n == start:
                continue
            y, x = d.get("y"), d.get("x")
            if y is None or x is None:
                continue
            h = astar_heuristic(start, n, G)
            if h < midpoint_distance * 0.5 or h > midpoint_distance * 1.5:
                continue
            bearing = calculate_bearing(G, start, n)
            score = abs(h - midpoint_distance)
            candidates.append((score, n, bearing, None, None, None))

    if not candidates:
        print(f"No candidates found!")
        return []

    print(f"Found {len(candidates)} total candidates")

    # Step 2: Enhanced angular diversity with minimum separation
    candidates.sort(key=lambda x: x[0])

    sector_size = 360.0 / k
    sectors = {i: [] for i in range(k)}

    for score, node, bearing, poi_id, poi_name, poi_category in candidates:
        sector = int(bearing / sector_size) % k
        sectors[sector].append((score, node, bearing, poi_id, poi_name, poi_category))

    # Select diverse midpoints with minimum angular separation
    diverse_midpoints = []
    used_bearings = []

    for sector_id in range(k):
        sector_candidates = sectors[sector_id]
        sector_candidates.sort(key=lambda x: x[0])

        for score, node, bearing, poi_id, poi_name, poi_category in sector_candidates[
            :10
        ]:  # Check more candidates
            # Ensure minimum angular separation from already selected
            min_separation = float("inf")
            for used_bearing in used_bearings:
                angular_diff = abs(bearing - used_bearing)
                if angular_diff > 180:
                    angular_diff = 360 - angular_diff
                min_separation = min(min_separation, angular_diff)

            if not used_bearings or min_separation >= MIN_ANGULAR_SEPARATION:
                diverse_midpoints.append(
                    (score, node, bearing, poi_id, poi_name, poi_category)
                )
                used_bearings.append(bearing)
                break

    if not diverse_midpoints:
        # Fallback: just use best from each sector without separation check
        print(f"Using fallback: no angular separation requirement")
        for sector_id in range(k):
            if sectors[sector_id]:
                sectors[sector_id].sort(key=lambda x: x[0])
                diverse_midpoints.append(sectors[sector_id][0])

    print(f"After angular diversity: {len(diverse_midpoints)} midpoints selected")

    # ---- Step 3: Generate loops with COMPLETE edge blocking
    accepted_loops = []
    accepted_full_paths = []
    tried = 0
    attempts_log = []

    # Track rejection reasons for summary
    rejections = {
        "outbound_no_path": 0,
        "outbound_length": 0,
        "return_no_path": 0,
        "return_length": 0,
        "total_length": 0,
        "out_return_sim": 0,
        "inter_loop_sim": 0,
    }

    for score, midpoint, bearing, poi_id, poi_name, poi_category in diverse_midpoints:
        tried += 1
        if tried > MAX_CANDIDATES_TO_TRY:
            break

        if time.time() - t0 > MAX_TIME_BUDGET:
            print(f"Time budget exceeded at {tried} attempts")
            break

        # PHASE A: Outbound path — use bidirectional A*
        # Falls back to standard A* if bidirectional raises any exception.
        try:
            outbound_path = bidirectional_astar_path(
                G,
                start,
                midpoint,
                heuristic=lambda u, v: astar_heuristic(u, v, G),
                weight="length",
            )
        except Exception:
            try:
                outbound_path = nx.astar_path(
                    G,
                    start,
                    midpoint,
                    heuristic=lambda u, v: astar_heuristic(u, v, G),
                    weight="length",
                )
            except (nx.NetworkXNoPath, nx.NodeNotFound):
                rejections["outbound_no_path"] += 1
                attempts_log.append(f"Midpoint {tried}: Outbound path not found")
                continue

        outbound_length = path_length_m(G, outbound_path)

        if not (acceptable_outbound_lo <= outbound_length <= acceptable_outbound_hi):
            rejections["outbound_length"] += 1
            attempts_log.append(
                f"Midpoint {tried}: Outbound length {outbound_length:.0f}m "
                f"outside [{acceptable_outbound_lo:.0f}, {acceptable_outbound_hi:.0f}]"
            )
            continue

        # PHASE B: Block outbound edges for return path diversity
        outbound_edges = path_to_edges(outbound_path)
        outbound_edge_set = set(outbound_edges)
        outbound_bidirectional = outbound_edge_set | {
            (v, u) for u, v in outbound_edge_set
        }

        return_path = None
        strategy_used = None

        # Strategy 1: O(1) subgraph view — no copy cost
        def _edge_filter(u, v, _k=None):
            return (u, v) not in outbound_bidirectional

        G_view = nx.subgraph_view(G, filter_edge=_edge_filter)
        try:
            return_path = nx.astar_path(
                G_view,
                midpoint,
                start,
                heuristic=lambda u, v: astar_heuristic(u, v, G),
                weight="length",
            )
            strategy_used = "complete_block"
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            pass

        # Strategy 2: in-place weight mutation, guaranteed restore
        if return_path is None:
            saved = {}
            for u, v in outbound_edge_set:
                if G.has_edge(u, v):
                    saved[(u, v)] = G[u][v]["length"]
                    G[u][v]["length"] *= 15.0
                if G.has_edge(v, u):
                    saved[(v, u)] = G[v][u]["length"]
                    G[v][u]["length"] *= 3.0
            try:
                return_path = nx.astar_path(
                    G,
                    midpoint,
                    start,
                    heuristic=lambda u, v: astar_heuristic(u, v, G),
                    weight="length",
                )
                strategy_used = "hybrid"
            except (nx.NetworkXNoPath, nx.NodeNotFound):
                pass
            finally:
                for (u, v), w in saved.items():
                    if G.has_edge(u, v):
                        G[u][v]["length"] = w

        # Strategy 3: very heavy penalty last resort
        if return_path is None:
            saved = {}
            for u, v in outbound_edge_set:
                if G.has_edge(u, v):
                    saved[(u, v)] = G[u][v]["length"]
                    G[u][v]["length"] *= 50.0
                if G.has_edge(v, u):
                    saved[(v, u)] = G[v][u]["length"]
                    G[v][u]["length"] *= 8.0
            try:
                return_path = nx.astar_path(
                    G,
                    midpoint,
                    start,
                    heuristic=lambda u, v: astar_heuristic(u, v, G),
                    weight="length",
                )
                strategy_used = "heavy_penalty"
            except (nx.NetworkXNoPath, nx.NodeNotFound):
                rejections["return_no_path"] += 1
                attempts_log.append(
                    f"Midpoint {tried}: No return path found (all strategies failed)"
                )
            finally:
                for (u, v), w in saved.items():
                    if G.has_edge(u, v):
                        G[u][v]["length"] = w
            if return_path is None:
                continue

        # Calculate return length on ORIGINAL graph
        return_length = path_length_m(G, return_path)

        if not (acceptable_return_lo <= return_length <= acceptable_return_hi):
            rejections["return_length"] += 1
            attempts_log.append(
                f"Midpoint {tried}: Return length {return_length:.0f}m "
                f"outside [{acceptable_return_lo:.0f}, {acceptable_return_hi:.0f}]"
            )
            continue

        total_length = outbound_length + return_length
        if not (loop_lo <= total_length <= loop_hi):
            rejections["total_length"] += 1
            attempts_log.append(
                f"Midpoint {tried}: Total length {total_length:.0f}m "
                f"outside [{loop_lo:.0f}, {loop_hi:.0f}]"
            )
            continue

        # PHASE C: Check outbound vs return similarity
        outbound_return_similarity = calculate_jaccard_similarity(
            outbound_path, return_path
        )

        if outbound_return_similarity > LOOP_OUT_RETURN_SIMILARITY_MAX:
            rejections["out_return_sim"] += 1
            attempts_log.append(
                f"Midpoint {tried}: Out/return similarity {outbound_return_similarity:.2%} "
                f"> {LOOP_OUT_RETURN_SIMILARITY_MAX:.2%}"
            )
            continue

        # PHASE D: Check inter-loop similarity
        full_loop_path = outbound_path + return_path[1:]

        max_similarity = 0.0
        for existing_full_path in accepted_full_paths:
            similarity = calculate_jaccard_similarity(
                full_loop_path, existing_full_path
            )
            max_similarity = max(max_similarity, similarity)

        if max_similarity > LOOP_INTER_SIMILARITY_MAX:
            rejections["inter_loop_sim"] += 1
            attempts_log.append(
                f"Midpoint {tried}: Inter-loop similarity {max_similarity:.2%} "
                f"> {LOOP_INTER_SIMILARITY_MAX:.2%}"
            )
            continue

        # PHASE E: Fréchet distance check — reject geometrically parallel loops
        # even if they share no edges (e.g. two routes around the same block).
        loop_coords = path_coords_lonlat(G, full_loop_path)
        frechet_too_similar = False
        for accepted_loop in accepted_loops:
            existing_coords = accepted_loop["geometry"]["coordinates"]
            if frechet_similarity(loop_coords, existing_coords, FRECHET_MIN_DISTANCE_M):
                frechet_too_similar = True
                rejections["inter_loop_sim"] += 1
                attempts_log.append(
                    f"Midpoint {tried}: Rejected by Fréchet distance (too geometrically similar)"
                )
                break
        if frechet_too_similar:
            continue

        # SUCCESS: Accept this loop
        coords = loop_coords  # already computed for Fréchet check above

        # Calculate score
        accuracy = 1.0 - abs(total_length - target_distance) / max(target_distance, 1.0)
        accuracy = max(0.0, accuracy)

        poi_bonus = 0.2 if poi_id else 0.0
        diversity_bonus = (1.0 - outbound_return_similarity) * 0.20  # Increased weight
        variety_bonus = (1.0 - max_similarity) * 0.15  # Increased weight

        total_score = accuracy + poi_bonus + diversity_bonus + variety_bonus

        # Generate directions
        directions = generate_directions(G, full_loop_path)
        outbound_directions = generate_directions(G, outbound_path)
        return_directions = generate_directions(G, return_path)

        midpoint_coords = [G.nodes[midpoint]["x"], G.nodes[midpoint]["y"]]

        loop = {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": coords},
            "properties": {
                "route_type": "loop",
                "total_length_m": round(total_length, 1),
                "outbound_length_m": round(outbound_length, 1),
                "return_length_m": round(return_length, 1),
                "duration_s": int(total_length / DEFAULT_PACE * 60),
                "score": round(total_score, 3),
                "outbound_return_similarity": round(outbound_return_similarity, 3),
                "max_similarity": round(max_similarity, 3),
                "destination_poi_id": poi_id,
                "end_poi_name": poi_name,
                "end_poi_category": poi_category,
                "destination_coords": midpoint_coords,
                "directions": directions,
                "outbound_directions": outbound_directions,
                "return_directions": return_directions,
                "strategy_used": strategy_used,  # For debugging
            },
        }

        accepted_loops.append(loop)
        accepted_full_paths.append(full_loop_path)
        attempts_log.append(
            f"âœ“ Midpoint {tried}: SUCCESS - {strategy_used}, "
            f"lengths {outbound_length:.0f}+{return_length:.0f}={total_length:.0f}m, "
            f"sims {outbound_return_similarity:.2%}/{max_similarity:.2%}"
        )

        if len(accepted_loops) >= k:
            break

    # DETAILED SUMMARY LOGGING
    print(f"\n=== Loop Generation Summary ===")
    print(f"Tried: {tried} midpoints")
    print(f"Accepted: {len(accepted_loops)} loops")
    print(f"Time: {time.time() - t0:.2f}s")

    if rejections:
        print(f"\nRejection breakdown:")
        for reason, count in rejections.items():
            if count > 0:
                print(f"  {reason}: {count}")

    if len(accepted_loops) < k:
        print(f"\nFailed attempts (last 10):")
        for log in attempts_log[-10:]:
            if not log.startswith("âœ“"):
                print(f"  {log}")

    if accepted_loops:
        print(f"\nAccepted loops:")
        for log in attempts_log:
            if log.startswith("âœ“"):
                print(f"  {log}")

    print(f"=== End Loop Generation ===\n")

    return accepted_loops


@require_GET
def suggest_routes(request):
    """
    Suggest diverse walking routes with optional loop support.

    Query parameters:
        - lat, lon: Start location (required)
        - time_min: Duration in minutes (default: 60)
        - pace_m_per_min: Walking pace (default: 80)
        - k: Number of routes to generate (1-5, default: 3)
        - loop: Request circular routes (true/false, default: false)
        - near_poi_kind: Optional POI category (pub, cafe, park, etc.)
        - near_poi_radius_m: POI search radius (default: 400)

    Returns:
        GeoJSON FeatureCollection with diverse routes
    """
    t0 = time.time()

    # Parse required parameters
    try:
        lat = float(request.GET.get("lat"))
        lon = float(request.GET.get("lon"))
    except (TypeError, ValueError):
        return HttpResponseBadRequest("lat and lon required")

    # Parse optional parameters
    time_min = float(request.GET.get("time_min", 60))
    pace = float(request.GET.get("pace_m_per_min", DEFAULT_PACE))
    k = max(1, min(int(request.GET.get("k", 3)), 5))
    loop_param = request.GET.get("loop", "false").lower()
    is_loop = loop_param in ("true", "1", "yes")

    near_kind = request.GET.get("near_poi_kind")
    if near_kind:
        near_kind = _normalise_poi_kind(near_kind)
    radius_m = float(request.GET.get("near_poi_radius_m", 400.0))

    seen_poi_ids_raw = request.GET.get("seen_poi_ids", "[]")
    try:
        seen_poi_ids = list(json.loads(seen_poi_ids_raw))
    except (ValueError, TypeError):
        seen_poi_ids = []



    # Load graph (from cache — precomputed at startup)
    Gs = get_simple_graph()

    # Find start node
    try:
        start = nearest_node_fast(lat, lon)
    except ValueError as e:
        return JsonResponse(
            {
                "type": "FeatureCollection",
                "features": [],
                "meta": {"reason": str(e)},
            },
            status=200,
        )

    # Calculate distance budget
    target_distance = pace * time_min

    if is_loop:
        results = generate_loop_routes(
            Gs, start, target_distance, k, near_kind, radius_m, t0, seen_poi_ids
        )
    else:
        results = generate_non_loop_routes(
            Gs, start, target_distance, k, near_kind, radius_m, t0, seen_poi_ids
        )

    # Fallback: If no results, try with relaxed constraints and a fresh time budget
    if not results:
        t_fallback = time.time()
        if is_loop:
            results = generate_loop_routes(
                Gs, start, target_distance, k, near_kind, radius_m * 1.5, t_fallback, seen_poi_ids
            )
        else:
            results = generate_non_loop_routes(
                Gs, start, target_distance, k, near_kind, radius_m * 1.5, t_fallback, seen_poi_ids
            )

    # Return results
    shown_poi_ids = [
        f["properties"].get("end_poi_id") or f["properties"].get("destination_poi_id")
        for f in results
        if (f["properties"].get("end_poi_id") or f["properties"].get("destination_poi_id"))
    ]

    meta = {
        "requested": k,
        "returned": len(results),
        "loop": is_loop,
        "target_distance_m": round(target_distance, 1),
        "computation_time_s": round(time.time() - t0, 2),
        "shown_poi_ids": shown_poi_ids,
    }

    return JsonResponse(
        {"type": "FeatureCollection", "features": results, "meta": meta}
    )
