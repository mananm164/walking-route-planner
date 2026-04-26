"""
Discovery Route Generator
Creates routes enriched with POIs based on user interests.

Route types:
1. POI-targeted routes  - walk to a single high-scoring POI and back
2. Multi-POI routes     - visit 2-3 interesting places in one route
3. Theme routes         - "Food tour", "Art walk", etc.
"""

import networkx as nx
from django.contrib.gis.geos import Polygon
from django.utils import timezone

from api.utils.graph import (
    load_graph,
    as_simple_digraph,
    nearest_node,
    path_length_m,
    path_coords_lonlat,
    astar_heuristic,
    haversine_m,
    path_to_edges,
    frechet_similarity,
    calculate_bearing,
    bidirectional_astar_path,
)
from api.utils.graph_cache import (
    get_graph_for_region,
    nearest_node_fast,
    nearest_node_for_region,
)
from api.utils.poi_scorer import (
    find_and_rank_pois,
    find_pois_along_route,
    calculate_poi_score,
)
from api.utils.directions import generate_directions
from api.views_suggest import generate_loop_routes
from api.utils.discovery_integration import enhance_discovery_routes
from pois.models import POI


def generate_poi_targeted_route(G, start_node, target_poi, time_min, pace=80.0):
    """
    Generate a two-leg route: walk TO the POI, return via a different path.

    The POI is the destination: the user walks there and back. The return
    path is forced to differ from the outbound path using edge blocking.

    Returns route dict or None.
    """
    target_distance = pace * time_min

    try:
        poi_node = nearest_node(G, target_poi.geom.y, target_poi.geom.x)
    except ValueError:
        return None

    if poi_node == start_node:
        return None

    # Outbound: start -> POI via bidirectional A*
    # Falls back to standard A* if bidirectional raises any exception.
    try:
        outbound_path = bidirectional_astar_path(
            G,
            start_node,
            poi_node,
            heuristic=lambda u, v: astar_heuristic(u, v, G),
            weight="length",
        )
    except Exception:
        try:
            outbound_path = nx.astar_path(
                G,
                start_node,
                poi_node,
                heuristic=lambda u, v: astar_heuristic(u, v, G),
                weight="length",
            )
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return None

    dist_to_poi = path_length_m(G, outbound_path)

    if dist_to_poi < target_distance * 0.10:
        return None
    if dist_to_poi * 2 > target_distance * 1.40:
        return None

    # Return: POI -> start via different path
    outbound_edges = set(path_to_edges(outbound_path))
    # Also block reverse direction of outbound edges
    outbound_edges_bidirectional = outbound_edges | {(v, u) for u, v in outbound_edges}

    return_path = None
    strategy_used = None

    # Forward edges penalised 15x, reverse edges 3x
    return_path = None
    strategy_used = None

    outbound_forward = {(u, v) for u, v in outbound_edges}
    original_weights = {}
    for u, v in outbound_forward:
        if G.has_edge(u, v):
            original_weights[(u, v)] = G[u][v]["length"]
            G[u][v]["length"] *= 15.0
        if G.has_edge(v, u):
            original_weights[(v, u)] = G[v][u]["length"]
            G[v][u]["length"] *= 3.0
    try:
        return_path = nx.astar_path(
            G,
            poi_node,
            start_node,
            heuristic=lambda u, v: astar_heuristic(u, v, G),
            weight="length",
        )
        strategy_used = "forward_penalty"
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        pass
    finally:
        for (u, v), w in original_weights.items():
            if G.has_edge(u, v):
                G[u][v]["length"] = w

    # Last resort: unconstrained return
    if return_path is None:
        try:
            return_path = nx.astar_path(
                G,
                poi_node,
                start_node,
                heuristic=lambda u, v: astar_heuristic(u, v, G),
                weight="length",
            )
            strategy_used = "direct"
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return None

    return_dist = path_length_m(G, return_path)
    total_distance = dist_to_poi + return_dist

    # Reject if total is less than 50% of budget
    if total_distance < target_distance * 0.50:
        print(
            f"[discovery] POI route to {target_poi.name} too short "
            f"({total_distance:.0f}m vs {target_distance:.0f}m budget, "
            f"strategy={strategy_used}) — skipping"
        )
        return None

    full_path = outbound_path + return_path[1:]
    coords = path_coords_lonlat(G, full_path)

    print(
        f"[discovery] POI route to {target_poi.name}: "
        f"{dist_to_poi:.0f}m out + {return_dist:.0f}m back = "
        f"{total_distance:.0f}m total ({strategy_used})"
    )

    # Generate turn-by-turn directions
    try:
        directions = generate_directions(G, full_path)
        outbound_directions = generate_directions(G, outbound_path)
        return_directions = generate_directions(G, return_path)
    except Exception:
        directions = []
        outbound_directions = []
        return_directions = []

    return {
        "type": "walking",
        "route_type": "poi-targeted",
        "geometry": {"type": "LineString", "coordinates": coords},
        "properties": {
            "total_length_m": total_distance,
            "duration_min": round(total_distance / pace, 1),
            "duration_s": int((total_distance / pace) * 60),
            "is_loop": True,
            "is_one_way": False,
            "target_poi_id": target_poi.id,
            "target_poi_name": target_poi.name,
            "target_poi_category": target_poi.category,
            "outbound_m": round(dist_to_poi),
            "return_m": round(return_dist),
            "return_strategy": strategy_used,
            "directions": directions,
            "outbound_directions": outbound_directions,
            "return_directions": return_directions,
        },
    }


def generate_multi_poi_route(G, start_node, poi_list, time_min, pace=80.0):
    """
    Generate a route visiting multiple POIs (nearest-neighbour chain),
    padded to fill ~80-100% of the time budget with a waypoint detour
    after the last POI.
    Returns route dict or None.
    """
    import random

    if len(poi_list) < 2:
        return None

    target_distance = pace * time_min
    poi_nodes = []
    for poi in poi_list:
        try:
            poi_nodes.append((poi, nearest_node(G, poi.geom.y, poi.geom.x)))
        except ValueError:
            continue

    if len(poi_nodes) < 2:
        return None

    # Phase 1: chain through all POIs
    full_path = []
    total_distance = 0.0
    current_node = start_node

    for poi, poi_node in poi_nodes:
        try:
            seg = nx.astar_path(
                G,
                current_node,
                poi_node,
                heuristic=lambda u, v: astar_heuristic(u, v, G),
                weight="length",
            )
            total_distance += path_length_m(G, seg)
            full_path.extend(seg if not full_path else seg[1:])
            current_node = poi_node
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return None

    # Reject if POIs alone already exceed budget
    if total_distance > target_distance * 1.1:
        return None

    # Phase 2: pad remaining budget with a waypoint detour
    remaining = target_distance - total_distance
    last_poi_node = current_node

    if remaining > target_distance * 0.25:
        # Find a waypoint that uses up ~45% of remaining distance from last POI
        waypoint_target = remaining * 0.45
        all_nodes = list(G.nodes(data=True))
        random.shuffle(all_nodes)

        best_waypoint = None
        best_score = float("inf")

        for n, d in all_nodes[:800]:
            if n == last_poi_node or n == start_node:
                continue
            y, x = d.get("y"), d.get("x")
            if y is None or x is None:
                continue
            h = astar_heuristic(last_poi_node, n, G)
            if h < waypoint_target * 0.3 or h > waypoint_target * 1.8:
                continue
            score = abs(h - waypoint_target)
            if score < best_score:
                best_score = score
                best_waypoint = n

        if best_waypoint is not None:
            try:
                seg_to_wp = nx.astar_path(
                    G,
                    last_poi_node,
                    best_waypoint,
                    heuristic=lambda u, v: astar_heuristic(u, v, G),
                    weight="length",
                )
                seg_wp_home = nx.astar_path(
                    G,
                    best_waypoint,
                    start_node,
                    heuristic=lambda u, v: astar_heuristic(u, v, G),
                    weight="length",
                )
                detour_dist = path_length_m(G, seg_to_wp) + path_length_m(
                    G, seg_wp_home
                )
                if total_distance + detour_dist <= target_distance * 1.15:
                    full_path.extend(seg_to_wp[1:])
                    full_path.extend(seg_wp_home[1:])
                    total_distance += detour_dist
                    current_node = start_node
            except (nx.NetworkXNoPath, nx.NodeNotFound):
                pass

    # Phase 3: return to start if not already there
    if current_node != start_node:
        try:
            home = nx.astar_path(
                G,
                current_node,
                start_node,
                heuristic=lambda u, v: astar_heuristic(u, v, G),
                weight="length",
            )
            total_distance += path_length_m(G, home)
            full_path.extend(home[1:])
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return None

    # Reject if still too short
    if total_distance < target_distance * 0.40:
        return None

    # Generate turn-by-turn directions
    try:
        directions = generate_directions(G, full_path)
    except Exception:
        directions = []

    return {
        "type": "walking",
        "route_type": "multi-poi",
        "geometry": {
            "type": "LineString",
            "coordinates": path_coords_lonlat(G, full_path),
        },
        "properties": {
            "total_length_m": total_distance,
            "duration_min": round(total_distance / pace, 1),
            "duration_s": int((total_distance / pace) * 60),
            "poi_count": len(poi_nodes),
            "pois": [
                {
                    "id": poi.id,
                    "name": poi.name,
                    "category": poi.category,
                    "lat": poi.geom.y,
                    "lon": poi.geom.x,
                }
                for poi, _ in poi_nodes
            ],
            "directions": directions,
        },
    }


def _find_pois_in_corridor(
    start_lat,
    start_lon,
    dest_lat,
    dest_lon,
    categories,
    attributes,
    negated_categories,
    negated_attributes,
    suggested_categories,
    timing,
    corridor_buffer_m=400,
    limit=8,
):
    """
    Find and score POIs within an elliptical corridor between start and
    destination.

    Returns a list of score dicts from calculate_poi_score, sorted by total_score descending.
    """

    straight_line = haversine_m(start_lat, start_lon, dest_lat, dest_lon)
    ellipse_threshold = straight_line + corridor_buffer_m

    # Bounding box in degrees
    deg_buf = (corridor_buffer_m + straight_line / 2) / 111_320.0
    min_lat = min(start_lat, dest_lat) - deg_buf
    max_lat = max(start_lat, dest_lat) + deg_buf
    min_lon = min(start_lon, dest_lon) - deg_buf
    max_lon = max(start_lon, dest_lon) + deg_buf

    bbox = Polygon.from_bbox((min_lon, min_lat, max_lon, max_lat))
    bbox.srid = 4326

    queryset = POI.objects.filter(
        fresh_until__gte=timezone.now(),
        geom__within=bbox,
    )
    if categories:
        queryset = queryset.filter(category__in=categories)
    if negated_categories:
        queryset = queryset.exclude(category__in=negated_categories)

    candidates = list(queryset[:150])

    # Ellipse filter
    corridor_pois = []
    for poi in candidates:
        d_start = haversine_m(poi.geom.y, poi.geom.x, start_lat, start_lon)
        d_dest = haversine_m(poi.geom.y, poi.geom.x, dest_lat, dest_lon)
        if d_start + d_dest <= ellipse_threshold:
            corridor_pois.append(poi)

    if not corridor_pois:
        return []

    preferences = {
        "categories": categories or [],
        "suggested_categories": suggested_categories or [],
        "attributes": attributes or [],
        "negated_categories": negated_categories or [],
        "negated_attributes": negated_attributes or [],
        "reference_point": (start_lat, start_lon),
        "max_distance_m": ellipse_threshold,
        "timing": timing,
    }

    scored = [calculate_poi_score(p, preferences) for p in corridor_pois]
    scored = [s for s in scored if s["total_score"] > 0]
    scored.sort(key=lambda x: x["total_score"], reverse=True)
    return scored[:limit]


def generate_one_way_route(
    G,
    start_node,
    dest_node,
    waypoint_pois,
    time_min,
    pace=80.0,
):
    """
    Generate a one-way walking route: start -> [optional POI waypoints] -> destination.

    This is a practical approximation of the Orienteering Problem greedy
    heuristic (Vansteenwegen et al., 2011).

    Returns route dict with route_type='one-way-via', or None if no
    path to the destination exists.
    """
    budget_m = pace * time_min
    max_m = budget_m * 1.20

    # Direct path — used as baseline and as fallback
    try:
        direct_path = nx.astar_path(
            G,
            start_node,
            dest_node,
            heuristic=lambda u, v: astar_heuristic(u, v, G),
            weight="length",
        )
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        print("[one-way] No direct path to destination")
        return None

    direct_dist = path_length_m(G, direct_path)

    if direct_dist > max_m:
        print(f"[one-way] Direct path {direct_dist:.0f}m exceeds budget {max_m:.0f}m")
        return None

    # Pre-compute (poi, poi_node, detour_cost) for each candidate waypoint.
    # detour cost = d(start->poi) + d(poi->dest) - d(start->dest)
    candidates = []
    for sp in waypoint_pois:
        poi = sp["poi"]
        try:
            poi_node = nearest_node(G, poi.geom.y, poi.geom.x)
        except ValueError:
            continue

        try:
            d_start_poi = path_length_m(
                G,
                nx.astar_path(
                    G,
                    start_node,
                    poi_node,
                    heuristic=lambda u, v: astar_heuristic(u, v, G),
                    weight="length",
                ),
            )
            d_poi_dest = path_length_m(
                G,
                nx.astar_path(
                    G,
                    poi_node,
                    dest_node,
                    heuristic=lambda u, v: astar_heuristic(u, v, G),
                    weight="length",
                ),
            )
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            continue

        detour = max(0.0, d_start_poi + d_poi_dest - direct_dist)
        candidates.append(
            {
                "poi": poi,
                "poi_node": poi_node,
                "detour_m": detour,
                "sp": sp,
            }
        )

    # Sort by detour cost ascending (greedy cheapest-first insertion)
    candidates.sort(key=lambda c: c["detour_m"])

    accepted = []
    prefix_m = 0.0  # distance accumulated in accepted segments so far
    current_start = start_node

    for cand in candidates:
        poi_node = cand["poi_node"]

        # Re-path from current tail of the accepted chain to this waypoint,
        # then from waypoint to destination.
        try:
            seg_to_wp = nx.astar_path(
                G,
                current_start,
                poi_node,
                heuristic=lambda u, v: astar_heuristic(u, v, G),
                weight="length",
            )
            seg_to_dest = nx.astar_path(
                G,
                poi_node,
                dest_node,
                heuristic=lambda u, v: astar_heuristic(u, v, G),
                weight="length",
            )
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            continue

        # Total route distance if this waypoint is inserted
        new_total = (
            prefix_m + path_length_m(G, seg_to_wp) + path_length_m(G, seg_to_dest)
        )

        if new_total > max_m:
            continue  # Over budget

        accepted.append(
            {
                "poi": cand["poi"],
                "poi_node": poi_node,
                "sp": cand["sp"],
                "seg": seg_to_wp,
            }
        )
        prefix_m += path_length_m(G, seg_to_wp)
        current_start = poi_node

        if len(accepted) >= 3:
            break

    # Assemble final path
    if not accepted:
        full_path = direct_path
        total_distance = direct_dist
        via_pois = []
        print(f"[one-way] No waypoints fit budget — direct path ({direct_dist:.0f}m)")
    else:
        full_path = []
        total_distance = 0.0
        current = start_node

        for wp in accepted:
            seg = wp["seg"]
            total_distance += path_length_m(G, seg)
            full_path.extend(seg if not full_path else seg[1:])
            current = wp["poi_node"]

        # Final leg: last waypoint -> destination
        try:
            last_seg = nx.astar_path(
                G,
                current,
                dest_node,
                heuristic=lambda u, v: astar_heuristic(u, v, G),
                weight="length",
            )
            total_distance += path_length_m(G, last_seg)
            full_path.extend(last_seg[1:])
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            # Fall back to direct if last leg fails
            full_path = direct_path
            total_distance = direct_dist
            accepted = []

        via_pois = [
            {
                "id": wp["poi"].id,
                "name": wp["poi"].name,
                "category": wp["poi"].category,
                "score": wp["sp"]["total_score"],
                "lat": wp["poi"].geom.y,
                "lon": wp["poi"].geom.x,
            }
            for wp in accepted
        ]
        names = " -> ".join(p["name"] for p in via_pois)
        print(f"[one-way] {len(accepted)} waypoint(s): {names} ({total_distance:.0f}m)")

    if not full_path or len(full_path) < 2:
        return None

    return {
        "type": "walking",
        "route_type": "one-way-via",
        "geometry": {
            "type": "LineString",
            "coordinates": path_coords_lonlat(G, full_path),
        },
        "properties": {
            "total_length_m": total_distance,
            "duration_s": int((total_distance / pace) * 60),
            "is_one_way": True,
            "via_pois": via_pois,
            "via_poi_count": len(via_pois),
            "destination": {
                "lat": G.nodes[dest_node]["y"],
                "lon": G.nodes[dest_node]["x"],
            },
        },
    }


def generate_one_way_discovery_routes(
    start_lat,
    start_lon,
    parsed_query,
    time_min=60,
    pace=80.0,
    k=3,
):
    """
    Orchestrate one-way route generation when parsed_query['destination'] is
    set (intent == 'one_way').

    Generates up to k route variants:
      Variant 0  — direct route, no waypoints
      Variant 1  — route via the single highest-scoring corridor POI
      Variant 2  — route via the top-2 scoring corridor POIs
      Variant 3  — route via the 2nd and 3rd scoring POIs (different combo)

    Args:
        start_lat/lon:  user's GPS position (route origin)
        parsed_query:   full v2 parsed query dict
        time_min:       time budget in minutes
        pace:           walking pace in m/min
        k:              max number of routes to return

    Returns:
        List of route dicts (may be empty if destination is unreachable).
    """
    destination = parsed_query.get("destination")
    if not destination:
        return []

    dest_lat = destination["lat"]
    dest_lon = destination["lon"]
    dest_name = destination.get("name", "destination")

    try:
        G = get_graph_for_region(start_lat, start_lon)
        start_node = nearest_node_for_region(start_lat, start_lon)
        dest_node = nearest_node_for_region(dest_lat, dest_lon)
    except Exception:
        return []

    print(
        f"[one-way] {start_lat:.4f},{start_lon:.4f} -> {dest_name} ({dest_lat:.4f},{dest_lon:.4f})"
    )

    # Buffer scales with straight-line distance: short trips get tighter
    # corridors, long trips allow wider deviation (capped at 600 m).
    straight_line = haversine_m(start_lat, start_lon, dest_lat, dest_lon)
    corridor_buffer_m = max(200, min(600, straight_line * 0.25))

    corridor_pois = _find_pois_in_corridor(
        start_lat=start_lat,
        start_lon=start_lon,
        dest_lat=dest_lat,
        dest_lon=dest_lon,
        categories=parsed_query.get("categories", []),
        attributes=parsed_query.get("attributes", []),
        negated_categories=parsed_query.get("negated_categories", []),
        negated_attributes=parsed_query.get("negated_attributes", []),
        suggested_categories=parsed_query.get("suggested_categories", []),
        timing=parsed_query.get("timing"),
        corridor_buffer_m=corridor_buffer_m,
        limit=8,
    )
    print(
        f"[one-way] Found {len(corridor_pois)} corridor POIs (buffer {corridor_buffer_m:.0f}m)"
    )

    poi_sets = [
        [],  # Variant 0: direct
        corridor_pois[:1],  # Variant 1: single best POI
        corridor_pois[:2],  # Variant 2: top-2 POIs
        corridor_pois[1:3],  # Variant 3: 2nd+3rd POIs (different path)
    ]

    routes = []
    for poi_set in poi_sets[: k + 1]:
        route = generate_one_way_route(
            G=G,
            start_node=start_node,
            dest_node=dest_node,
            waypoint_pois=poi_set,
            time_min=time_min,
            pace=pace,
        )
        if route is None:
            continue

        # Attach aggregate POI score
        via = route["properties"].get("via_pois", [])
        if via:
            matched = [
                sp for sp in corridor_pois if sp["poi_id"] in {p["id"] for p in via}
            ]
            poi_score = (
                sum(sp["total_score"] for sp in matched) / len(matched)
                if matched
                else 50
            )
        else:
            poi_score = 50  # Direct route — neutral score

        route["properties"]["poi_score"] = poi_score
        route["properties"]["destination_name"] = dest_name
        routes.append(route)

        if len(routes) >= k:
            break

    # Deduplicate by distance bucket
    seen_buckets = set()
    deduped = []
    for r in routes:
        bucket = round(r["properties"]["total_length_m"] / 50) * 50
        if bucket not in seen_buckets:
            seen_buckets.add(bucket)
            deduped.append(r)

    deduped.sort(key=lambda r: r["properties"].get("poi_score", 0), reverse=True)
    print(f"[one-way] Returning {len(deduped)} route(s) to {dest_name}")
    return deduped[:k]


# Feature-biased A* weight function
_FEATURE_DISCOUNT = {
    "canal": 0.15,  # ~7x cheaper — strong enough to overcome longer towpath routes
    "river": 0.20,  # slightly softer, river paths less uniformly tagged
    "waterfront": 0.20,
    "park_path": 0.55,  # park paths sparsely tagged — mild bias only
}


def _make_waterway_weight_fn(route_feature: str):
    """
    Return a weight callable suitable for nx.astar_path(..., weight=fn).

    Args:
        route_feature: 'canal' | 'river' | 'waterfront' | 'park_path'

    Returns:
        Callable (u, v, data) -> float
    """
    discount = _FEATURE_DISCOUNT.get(route_feature, 1.0)
    # waterway_type values that match this feature request
    target_type = route_feature if route_feature in ("canal", "river") else None

    def weight_fn(u, v, data):
        length = data.get("length", 1.0)
        if not data.get("waterway_adjacent", False):
            return length
        # If the user asked for a specific type (canal/river), only discount
        # edges of that type.  For generic 'waterfront'/'park_path', discount
        # all waterway-adjacent edges.
        if target_type is None or data.get("waterway_type") == target_type:
            return length * discount
        return length

    return weight_fn


def generate_linear_feature_routes(
    G,
    start_node,
    route_feature: str,
    time_min: int,
    pace: float = 80.0,
    k: int = 3,
):
    """
    Generate loop routes that spend sustained time along a waterway.

    Strategy: Corridor-chaining

    1. Build a subgraph of connected waterway edges.
    2. Find the waterway node nearest to the user.
    3. Walk along the towpath graph for multiple sequential nodes to build
       a canal corridor of the right length.
    4. Route: start -> corridor_entry -> walk corridor -> corridor_exit -> start.
    """

    weight_fn = _make_waterway_weight_fn(route_feature)
    target_distance = pace * time_min

    # Step 1: Build the waterway subgraph
    target_type = route_feature if route_feature in ("canal", "river") else None

    waterway_edges = []
    waterway_nodes = set()
    for u, v, d in G.edges(data=True):
        if not d.get("waterway_adjacent", False):
            continue
        if target_type and d.get("waterway_type") != target_type:
            continue
        waterway_edges.append((u, v))
        waterway_nodes.add(u)
        waterway_nodes.add(v)

    print(
        f"[linear] {len(waterway_nodes)} waterway nodes, "
        f"{len(waterway_edges)} waterway edges for '{route_feature}'"
    )

    if len(waterway_nodes) < 3:
        print(f"[linear] Not enough waterway nodes for {route_feature}")
        return []

    # Build a lightweight subgraph of just the waterway edges
    # so we can traverse along the canal sequentially
    WG = nx.DiGraph()
    for u, v in waterway_edges:
        length = G[u][v].get("length", 50.0)
        WG.add_edge(u, v, length=length)
        # Add reverse if it exists in G (towpaths are usually bidirectional)
        if G.has_edge(v, u) and G[v][u].get("waterway_adjacent", False):
            WG.add_edge(v, u, length=G[v][u].get("length", length))

    # Step 2: Find nearest waterway node to user
    entry_candidates = []
    for n in waterway_nodes:
        dist = astar_heuristic(start_node, n, G)
        if dist < target_distance * 0.35:  # canal must be reachable
            entry_candidates.append((dist, n))

    if not entry_candidates:
        print(
            f"[linear] No reachable waterway nodes within "
            f"{target_distance * 0.35:.0f}m"
        )
        return []

    entry_candidates.sort(key=lambda x: x[0])
    print(f"[linear] {len(entry_candidates)} reachable entry points")

    # Step 3: For each entry point, walk along the canal
    canal_budget_m = target_distance * 0.50

    accepted_routes = []
    # Very relaxed bounds — a shorter canal route is still far better
    # than falling back to a generic POI loop with 0% canal.
    loop_lo = target_distance * 0.30
    loop_hi = target_distance * 1.60
    tried_entries = set()

    # Try multiple entry points for route diversity
    for entry_dist, entry_node in entry_candidates[:8]:
        if len(accepted_routes) >= k * 3:
            break

        # Walk along the waterway subgraph from this entry point
        for direction_idx in range(2):
            if len(accepted_routes) >= k * 3:
                break

            # BFS/DFS along the waterway graph to find a corridor
            corridor = _walk_along_waterway(
                WG,
                entry_node,
                canal_budget_m,
                reverse=(direction_idx == 1),
            )

            if len(corridor) < 3:
                continue

            exit_node = corridor[-1]

            combo = (entry_node, exit_node)
            if combo in tried_entries or (exit_node, entry_node) in tried_entries:
                continue
            tried_entries.add(combo)

            # Step 4: Route start->entry, walk corridor, exit->start

            # Leg 1: start -> canal entry (biased A* to prefer waterway approach)
            try:
                approach = nx.astar_path(
                    G,
                    start_node,
                    entry_node,
                    heuristic=lambda u, v: astar_heuristic(u, v, G),
                    weight=weight_fn,
                )
            except (nx.NetworkXNoPath, nx.NodeNotFound):
                continue

            # Leg 2: canal corridor
            # Route through the actual graph edges along the corridor
            canal_path = []
            canal_ok = True
            for i in range(len(corridor) - 1):
                cu, cv = corridor[i], corridor[i + 1]
                if G.has_edge(cu, cv):
                    if not canal_path:
                        canal_path.append(cu)
                    canal_path.append(cv)
                else:
                    # Gap in the towpath — try to bridge via short A* hop
                    try:
                        bridge = nx.astar_path(
                            G,
                            cu,
                            cv,
                            heuristic=lambda u, v: astar_heuristic(u, v, G),
                            weight=weight_fn,
                        )
                        seg_len = path_length_m(G, bridge)
                        if seg_len > 500:  # bridge too long, gap is real
                            canal_ok = False
                            break
                        if not canal_path:
                            canal_path.extend(bridge)
                        else:
                            canal_path.extend(bridge[1:])
                    except (nx.NetworkXNoPath, nx.NodeNotFound):
                        canal_ok = False
                        break

            if not canal_ok or len(canal_path) < 3:
                continue

            # Leg 3: canal exit -> start (biased A*, different from approach)
            approach_edges = set(path_to_edges(approach))

            def _return_weight(u, v, data):
                length = data.get("length", 1.0)
                # Discount waterway edges
                if data.get("waterway_adjacent", False):
                    if target_type is None or data.get("waterway_type") == target_type:
                        length *= 0.15
                # Penalise reusing approach edges for diversity
                if (u, v) in approach_edges:
                    length *= 5.0
                return length

            try:
                return_leg = nx.astar_path(
                    G,
                    exit_node,
                    start_node,
                    heuristic=lambda u, v: astar_heuristic(u, v, G),
                    weight=_return_weight,
                )
            except (nx.NetworkXNoPath, nx.NodeNotFound):
                # Fallback: unpenalised return
                try:
                    return_leg = nx.astar_path(
                        G,
                        exit_node,
                        start_node,
                        heuristic=lambda u, v: astar_heuristic(u, v, G),
                        weight=weight_fn,
                    )
                except (nx.NetworkXNoPath, nx.NodeNotFound):
                    continue

            # Assemble full path
            full_path = approach + canal_path[1:] + return_leg[1:]
            approach_dist = path_length_m(G, approach)
            canal_dist = path_length_m(G, canal_path)
            return_dist = path_length_m(G, return_leg)
            total_distance = approach_dist + canal_dist + return_dist

            if not (loop_lo <= total_distance <= loop_hi):
                print(
                    f"[linear] Rejected: {total_distance:.0f}m "
                    f"outside [{loop_lo:.0f}, {loop_hi:.0f}]"
                )
                continue

            # Count waterway fraction
            waterway_edge_count = sum(
                1
                for u, v in zip(full_path[:-1], full_path[1:])
                if G.has_edge(u, v) and G[u][v].get("waterway_adjacent", False)
            )
            total_edges = len(full_path) - 1
            waterway_fraction = waterway_edge_count / total_edges if total_edges else 0

            # Must have at least 1 waterway edge
            if waterway_edge_count == 0:
                continue

            coords = path_coords_lonlat(G, full_path)
            accepted_routes.append(
                {
                    "type": "walking",
                    "route_type": "linear-feature",
                    "geometry": {"type": "LineString", "coordinates": coords},
                    "properties": {
                        "total_length_m": total_distance,
                        "duration_s": int((total_distance / pace) * 60),
                        "duration_min": round(total_distance / pace, 1),
                        "route_feature": route_feature,
                        "waterway_fraction": round(waterway_fraction, 2),
                        "canal_distance_m": round(canal_dist),
                        "approach_m": round(approach_dist),
                        "return_m": round(return_dist),
                        "poi_score": 60 + waterway_fraction * 40,
                        "directions": generate_directions(G, full_path)
                        if full_path
                        else [],
                    },
                }
            )
            print(
                f"[linear] ✓ {route_feature} loop {total_distance:.0f}m "
                f"({waterway_fraction:.0%} waterway, "
                f"{canal_dist:.0f}m on {route_feature})"
            )

    if not accepted_routes:
        print(f"[linear] No valid corridor routes generated")
        return []

    # Rank by waterway coverage and return top k
    accepted_routes.sort(
        key=lambda r: r["properties"].get("waterway_fraction", 0),
        reverse=True,
    )
    print(
        f"[linear] Returning {min(k, len(accepted_routes))} of "
        f"{len(accepted_routes)} candidates"
    )
    return accepted_routes[:k]


def _walk_along_waterway(WG, start_node, budget_m, reverse=False):
    """
    Walk along the waterway subgraph from start_node, collecting nodes
    until the cumulative distance reaches budget_m.

    Uses greedy traversal — at each node, pick the neighbour that
    continues most linearly (avoids doubling back). If reverse=True,
    walk in the opposite direction from the first edge.

    Returns a list of node IDs forming the corridor.
    """
    import math

    corridor = [start_node]
    visited = {start_node}
    total_dist = 0.0
    current = start_node

    def _get_coords(node):
        if WG.has_node(node):
            return WG.nodes[node].get("y", 0), WG.nodes[node].get("x", 0)
        return 0, 0

    def _straight_line_m(n1, n2):
        y1, x1 = _get_coords(n1)
        y2, x2 = _get_coords(n2)
        dlat = math.radians(y2 - y1)
        dlon = math.radians(x2 - x1)
        a = (
            math.sin(dlat / 2) ** 2
            + math.cos(math.radians(y1))
            * math.cos(math.radians(y2))
            * math.sin(dlon / 2) ** 2
        )
        return 2 * math.asin(math.sqrt(a)) * 6_371_000

    for _ in range(300):  # safety limit
        if total_dist >= budget_m:
            break

        # Get neighbours in the waterway subgraph
        if reverse:
            neighbours = list(WG.predecessors(current))
        else:
            neighbours = list(WG.successors(current))

        # Filter out already-visited nodes
        neighbours = [n for n in neighbours if n not in visited]

        if not neighbours:
            # Try the other direction
            alt = list(WG.successors(current) if reverse else WG.predecessors(current))
            neighbours = [n for n in alt if n not in visited]

        if not neighbours:
            # Dead end — try to bridge to the nearest unvisited waterway node within 300m
            bridge_target = None
            bridge_dist = 300.0
            for candidate in WG.nodes():
                if candidate in visited:
                    continue
                d = _straight_line_m(current, candidate)
                if d < bridge_dist:
                    bridge_dist = d
                    bridge_target = candidate

            if bridge_target is not None:
                total_dist += bridge_dist
                corridor.append(bridge_target)
                visited.add(bridge_target)
                current = bridge_target
                continue
            else:
                break

        # Pick the neighbour that continues most linearly (smallest turn)
        if len(corridor) >= 2:
            prev_y, prev_x = _get_coords(corridor[-2])
            curr_y, curr_x = _get_coords(current)

            heading = math.atan2(curr_x - prev_x, curr_y - prev_y)

            def angle_diff(n):
                ny, nx_ = _get_coords(n)
                next_heading = math.atan2(nx_ - curr_x, ny - curr_y)
                diff = abs(heading - next_heading)
                if diff > math.pi:
                    diff = 2 * math.pi - diff
                return diff

            neighbours.sort(key=angle_diff)

        next_node = neighbours[0]

        # Get edge length
        if WG.has_edge(current, next_node):
            edge_len = WG[current][next_node].get("length", 50.0)
        elif WG.has_edge(next_node, current):
            edge_len = WG[next_node][current].get("length", 50.0)
        else:
            edge_len = _straight_line_m(current, next_node)

        total_dist += edge_len
        corridor.append(next_node)
        visited.add(next_node)
        current = next_node

    return corridor


def generate_discovery_routes(lat, lon, parsed_query, time_min=60, pace=80.0, k=3):
    """
    Top-level orchestrator. Dispatches to the correct strategy based on parsed_query['intent']
    """
    # BRANCH A: One-way routing
    if parsed_query.get("intent") == "one_way" and parsed_query.get("destination"):
        routes = generate_one_way_discovery_routes(
            start_lat=lat,
            start_lon=lon,
            parsed_query=parsed_query,
            time_min=time_min,
            pace=pace,
            k=k,
        )
        if routes:
            return routes
        # Destination unreachable or no path found — fall through to loops
        print("[discovery] One-way generation failed, falling back to loop discovery")

    # BRANCH B: Linear feature routing (canal / river)
    if parsed_query.get("intent") == "linear_feature" and parsed_query.get(
        "route_feature"
    ):
        try:
            G = get_graph_for_region(lat, lon)
            start_node = nearest_node_for_region(lat, lon)
        except Exception:
            return []

        routes = generate_linear_feature_routes(
            G=G,
            start_node=start_node,
            route_feature=parsed_query["route_feature"],
            time_min=time_min,
            pace=pace,
            k=k,
        )
        if routes:
            return routes
        # No waterway edges found near the user
        # — fall through to standard loop discovery as graceful degradation.
        print(
            f"[discovery] Linear feature routing failed for '{parsed_query['route_feature']}', falling back to loops"
        )

    # BRANCH C: Loop-based discovery (original logic)
    try:
        G = get_graph_for_region(lat, lon)
        start_node = nearest_node_for_region(lat, lon)
    except Exception:
        return []

    routes = []

    # Use area-constrained reference point for POI scoring if available
    ref_point = parsed_query.get("reference_point", (lat, lon))

    # Compute distance bounds based on time budget.
    target_distance = pace * time_min
    half_budget = target_distance / 2.0

    # POI should be at roughly half the time budget away.
    poi_min_distance_m = max(300.0, half_budget * 0.50)
    poi_max_distance_m = half_budget * 1.20

    base_preferences = {
        "categories": parsed_query.get("categories", []),
        "suggested_categories": parsed_query.get("suggested_categories", []),
        "attributes": parsed_query.get("attributes", []),
        "negated_categories": parsed_query.get("negated_categories", []),
        "negated_attributes": parsed_query.get("negated_attributes", []),
        "reference_point": ref_point,
        "timing": parsed_query.get("timing"),
        "seen_poi_ids": parsed_query.get("seen_poi_ids", []),
    }

    # First pass: budget-aware search with min/max distance.
    # ideal_distance_m tells the scorer to reward POIs near the walk midpoint.
    preferences = {
        **base_preferences,
        "max_distance_m": poi_max_distance_m,
        "min_distance_m": poi_min_distance_m,
        "ideal_distance_m": half_budget,
    }

    print(
        f"[discovery] POI search: min={poi_min_distance_m:.0f}m max={poi_max_distance_m:.0f}m "
        f"(budget={target_distance:.0f}m)"
    )

    top_pois = find_and_rank_pois(preferences, limit=15)

    if not top_pois:
        print("[discovery] No POIs in budget range — widening search")
        preferences = {
            **base_preferences,
            "max_distance_m": max(poi_max_distance_m * 2, 3000),
            "min_distance_m": 0,
        }
        top_pois = find_and_rank_pois(preferences, limit=15)

    if not top_pois:
        print("[discovery] No POIs found matching criteria")
    else:
        print(f"[discovery] Found {len(top_pois)} POIs")

    # Angular sector diversity + Fréchet rejection
    for sp in top_pois:
        try:
            poi_node = nearest_node_fast(sp["poi"].geom.y, sp["poi"].geom.x)
            sp["_bearing"] = calculate_bearing(G, start_node, poi_node)
        except Exception:
            sp["_bearing"] = 0.0

    sector_size = 360.0 / max(k * 3, 8)
    sectors = {}
    for sp in top_pois:
        sector = int(sp["_bearing"] / sector_size)
        sectors.setdefault(sector, []).append(sp)

    MIN_ANGULAR_SEP = 30.0
    selected_pois = []
    used_bearings = []
    for sector_id in sorted(sectors.keys()):
        best = sorted(sectors[sector_id], key=lambda x: x["total_score"], reverse=True)
        for sp in best:
            bearing = sp["_bearing"]
            if used_bearings:
                min_sep = min(
                    abs(bearing - ub)
                    if abs(bearing - ub) <= 180
                    else 360 - abs(bearing - ub)
                    for ub in used_bearings
                )
                if min_sep < MIN_ANGULAR_SEP:
                    continue
            selected_pois.append(sp)
            used_bearings.append(bearing)
            break

    selected_ids = {sp["poi_id"] for sp in selected_pois}
    for sp in top_pois:
        if len(selected_pois) >= k * 2:
            break
        if sp["poi_id"] not in selected_ids:
            selected_pois.append(sp)
            selected_ids.add(sp["poi_id"])

    print(
        f"[discovery] Angular diversity: {len(selected_pois)} POIs from "
        f"{len(top_pois)} across {len(sectors)} sectors"
    )

    DISCOVERY_FRECHET_MIN_M = 100.0
    accepted_routes = []

    for scored_poi in selected_pois:
        if len(accepted_routes) >= k + 2:
            break
        poi = scored_poi["poi"]
        route = generate_poi_targeted_route(G, start_node, poi, time_min, pace)
        if route is None:
            continue
        coords = route["geometry"]["coordinates"]
        too_similar = False
        for existing in accepted_routes:
            if frechet_similarity(
                coords, existing["geometry"]["coordinates"], DISCOVERY_FRECHET_MIN_M
            ):
                print(f"[discovery] Route to {poi.name} rejected — Fréchet too similar")
                too_similar = True
                break
        if too_similar:
            continue
        route["properties"]["poi_score"] = scored_poi["total_score"]
        route["properties"]["poi_score_breakdown"] = scored_poi["breakdown"]
        accepted_routes.append(route)
        print(
            f"[discovery] ✓ Route to {poi.name} "
            f"(score: {scored_poi['total_score']:.1f}, "
            f"bearing: {scored_poi['_bearing']:.0f}°, "
            f"out={route['properties']['outbound_m']}m, "
            f"back={route['properties']['return_m']}m, "
            f"strategy={route['properties'].get('return_strategy')})"
        )

    routes.extend(accepted_routes)

    if parsed_query.get("include_multi_poi", False) and len(top_pois) >= 2:
        for combo in [top_pois[:2], top_pois[1:3], top_pois[:3]]:
            poi_objects = [sp["poi"] for sp in combo]
            route = generate_multi_poi_route(G, start_node, poi_objects, time_min, pace)
            if route:
                route["properties"]["poi_score"] = sum(
                    sp["total_score"] for sp in combo
                ) / len(combo)
                routes.append(route)

    # Fallback to standard loops
    if not routes:
        print("[discovery] Falling back to standard loops")
        try:
            fallback = generate_loop_routes(
                G,
                start_node,
                pace * time_min,
                k,
                near_kind=None,
                radius_m=400.0,
                t0=None,
            )
            routes.extend(fallback)
        except (ImportError, TypeError) as e:
            print(f"[discovery] Fallback failed ({e})")
            return []

    routes.sort(key=lambda r: r.get("properties", {}).get("poi_score", 0), reverse=True)
    print(f"[discovery] {len(routes)} candidate routes before Pareto")

    # Apply Pareto with fill-back
    # Fill-back guarantees the system returns k routes even if Pareto is aggressive.
    if len(routes) > k:
        try:
            prepared = []
            for route in routes:
                coords = route["geometry"]["coordinates"]
                props = route.get("properties", {})
                pois_list = []
                if props.get("target_poi_name"):
                    pois_list.append(
                        {
                            "name": props["target_poi_name"],
                            "kind": props.get("target_poi_category", ""),
                        }
                    )
                for p in props.get("pois", []):
                    pois_list.append(
                        {"name": p.get("name", ""), "kind": p.get("category", "")}
                    )
                prepared.append(
                    {
                        **route,
                        "coords": [(c[1], c[0]) for c in coords],
                        "pois": pois_list,
                        "distance": props.get("total_length_m", 0),
                        "poi_score": props.get("poi_score", 70),
                    }
                )

            enhanced = enhance_discovery_routes(
                routes=prepared,
                max_routes=k,
                use_pareto=True,
                min_diversity=0.35,
                budget_m=target_distance,
            )
            # Propagate diversity_score back into route properties for frontend
            for r in enhanced:
                r.setdefault("properties", {})["diversity_score"] = r.get(
                    "diversity_score", 0
                )
            print(
                f"[discovery] Returning {len(enhanced)} routes after Pareto+fill-back"
            )
            return enhanced
        except Exception as e:
            import traceback

            print(f"[discovery] Pareto enhancement failed ({e}), using sort-and-slice")
            traceback.print_exc()

    print(f"[discovery] Returning {min(len(routes), k)} routes")
    return routes[:k]


def enrich_route_with_nearby_pois(route, categories=None, buffer_m=200, limit=5):
    """Attach nearby POIs to a route dict (adds 'pois_along_route' key)."""
    if "geometry" not in route or "coordinates" not in route["geometry"]:
        return route

    pois = find_pois_along_route(
        route["geometry"]["coordinates"],
        categories=categories,
        buffer_m=buffer_m,
        limit=limit,
    )
    route["pois_along_route"] = [
        {
            "id": p["poi_id"],
            "name": p["poi_name"],
            "category": p["poi_category"],
            "score": p["total_score"],
            "lat": p["poi"].geom.y,
            "lon": p["poi"].geom.x,
        }
        for p in pois
    ]
    return route


# THEME-BASED ROUTE GENERATION
THEMES = {
    "food_tour": {
        "categories": ["restaurant", "cafe", "bar"],
        "description": "Explore local dining spots",
    },
    "culture_walk": {
        "categories": ["museum", "gallery", "entertainment"],
        "description": "Discover cultural venues",
    },
    "nature_escape": {
        "categories": ["park"],
        "attributes": ["quiet"],
        "description": "Peaceful green spaces",
    },
    "coffee_crawl": {"categories": ["cafe"], "description": "Best cafes in the area"},
    "pub_trail": {"categories": ["bar"], "description": "Historic pubs and bars"},
}


def generate_theme_route(lat, lon, theme, time_min=60, pace=80.0):
    """Generate a route for a predefined theme. Returns route dict or None."""
    if theme not in THEMES:
        return None

    cfg = THEMES[theme]
    parsed_query = {
        "categories": cfg.get("categories", []),
        "attributes": cfg.get("attributes", []),
        "negated_categories": [],
        "negated_attributes": [],
        "suggested_categories": [],
        "max_distance_m": 1000,
    }

    routes = generate_discovery_routes(lat, lon, parsed_query, time_min, pace, k=1)
    if routes:
        routes[0]["properties"]["theme"] = theme
        routes[0]["properties"]["theme_description"] = cfg["description"]
        return routes[0]
    return None
