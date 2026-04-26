"""
Discovery Route Generator
Creates routes enriched with POIs based on user interests.

Route types:
1. POI-targeted routes  — walk to a single high-scoring POI and back
2. Multi-POI routes     — visit 2-3 interesting places in one route
3. Theme routes         — "Food tour", "Art walk", etc.
"""

import networkx as nx

from api.utils.graph import (
    load_graph,
    as_simple_digraph,
    nearest_node,
    path_length_m,
    path_coords_lonlat,
    astar_heuristic,
    haversine_m,
    path_to_edges,
)
from api.utils.graph_cache import get_simple_graph, nearest_node_fast
from api.utils.poi_scorer import (
    find_and_rank_pois,
    find_pois_along_route,
    calculate_poi_score,
)

# ------------------------------------------------------------------ #
# IMPORTANT: use pois.models.POI (category field, geography=True)     #
# NOT api.models.POI (kind field, legacy model)                       #
# ------------------------------------------------------------------ #
from pois.models import POI


def generate_poi_targeted_route(G, start_node, target_poi, time_min, pace=80.0):
    """
    Generate a two-leg route: walk TO the POI, return via a different path.

    The POI is the destination — the user walks there and back. The return
    path is forced to differ from the outbound path using edge blocking
    (same strategy as generate_loop_routes), so the walker sees different
    streets in each direction.

    POI should be at roughly half the budget distance for a natural walk.
    Total route distance targets 80-110% of the full time budget.

    Uses pois.models.POI.category (not api.models.POI.kind).
    Returns route dict or None.
    """
    target_distance = pace * time_min

    try:
        poi_node = nearest_node(G, target_poi.geom.y, target_poi.geom.x)
    except ValueError:
        return None

    if poi_node == start_node:
        return None

    # --- Outbound: start → POI ---
    try:
        outbound_path = nx.astar_path(
            G, start_node, poi_node,
            heuristic=lambda u, v: astar_heuristic(u, v, G),
            weight='length',
        )
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        return None

    dist_to_poi = path_length_m(G, outbound_path)

    # POI must be reachable and worth walking to (at least 15% of budget
    # each way, and round trip must fit within 120% of budget)
    if dist_to_poi < target_distance * 0.15:
        return None
    if dist_to_poi * 2 > target_distance * 1.2:
        return None

    # --- Return: POI → start via different path ---
    # Use NetworkX subgraph view to exclude outbound edges without copying
    # the full graph. SubGraph views are O(1) to create — they share the
    # underlying data structure and simply filter edge access.
    outbound_edges = set(path_to_edges(outbound_path))
    # Also block reverse direction of outbound edges
    outbound_edges_bidirectional = outbound_edges | {(v, u) for u, v in outbound_edges}

    return_path = None
    strategy_used = None

    # Strategy 1: filtered subgraph view — excludes outbound edges entirely
    # nx.subgraph_view is O(1) and shares underlying data — no copy needed
    def edge_filter_strict(u, v, _k=None):
        return (u, v) not in outbound_edges_bidirectional

    G_view = nx.subgraph_view(G, filter_edge=edge_filter_strict)
    try:
        return_path = nx.astar_path(
            G_view, poi_node, start_node,
            heuristic=lambda u, v: astar_heuristic(u, v, G),
            weight='length',
        )
        strategy_used = 'edge_filtered'
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        pass

    # Strategy 2: only block forward direction (allow reverse at penalty)
    if return_path is None:
        outbound_forward = {(u, v) for u, v in outbound_edges}

        # Store and temporarily multiply weights for forward edges only
        original_weights = {}
        for u, v in outbound_forward:
            if G.has_edge(u, v):
                original_weights[(u, v)] = G[u][v]['length']
                G[u][v]['length'] *= 8.0

        try:
            return_path = nx.astar_path(
                G, poi_node, start_node,
                heuristic=lambda u, v: astar_heuristic(u, v, G),
                weight='length',
            )
            strategy_used = 'forward_penalty'
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            pass
        finally:
            # Always restore weights
            for (u, v), w in original_weights.items():
                if G.has_edge(u, v):
                    G[u][v]['length'] = w

    if return_path is None:
        # Last resort: direct return (may share edges with outbound)
        try:
            return_path = nx.astar_path(
                G, poi_node, start_node,
                heuristic=lambda u, v: astar_heuristic(u, v, G),
                weight='length',
            )
            strategy_used = 'direct'
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return None

    return_dist = path_length_m(G, return_path)
    total_distance = dist_to_poi + return_dist

    # Reject if total is less than 60% of budget (POI genuinely too close)
    if total_distance < target_distance * 0.60:
        print(f"[discovery] POI route to {target_poi.name} too short "
              f"({total_distance:.0f}m vs {target_distance:.0f}m budget, "
              f"strategy={strategy_used}) — skipping")
        return None

    full_path = outbound_path + return_path[1:]
    coords = path_coords_lonlat(G, full_path)

    print(f"[discovery] POI route to {target_poi.name}: "
          f"{dist_to_poi:.0f}m out + {return_dist:.0f}m back = "
          f"{total_distance:.0f}m total ({strategy_used})")

    return {
        'type': 'walking',
        'route_type': 'poi-targeted',
        'geometry': {'type': 'LineString', 'coordinates': coords},
        'properties': {
            'total_length_m':      total_distance,
            'duration_min':        round(total_distance / pace, 1),
            'duration_s':          int((total_distance / pace) * 60),
            'target_poi_id':       target_poi.id,
            'target_poi_name':     target_poi.name,
            'target_poi_category': target_poi.category,
            'outbound_m':          round(dist_to_poi),
            'return_m':            round(return_dist),
            'return_strategy':     strategy_used,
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

    # --- Phase 1: chain through all POIs ---
    full_path = []
    total_distance = 0.0
    current_node = start_node

    for poi, poi_node in poi_nodes:
        try:
            seg = nx.astar_path(
                G, current_node, poi_node,
                heuristic=lambda u, v: astar_heuristic(u, v, G),
                weight='length',
            )
            total_distance += path_length_m(G, seg)
            full_path.extend(seg if not full_path else seg[1:])
            current_node = poi_node
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return None

    # Reject if POIs alone already exceed budget
    if total_distance > target_distance * 1.1:
        return None

    # --- Phase 2: pad remaining budget with a waypoint detour ---
    remaining = target_distance - total_distance
    last_poi_node = current_node

    if remaining > target_distance * 0.25:
        # Find a waypoint that uses up ~45% of remaining distance from last POI
        waypoint_target = remaining * 0.45
        all_nodes = list(G.nodes(data=True))
        random.shuffle(all_nodes)

        best_waypoint = None
        best_score = float('inf')

        for n, d in all_nodes[:800]:
            if n == last_poi_node or n == start_node:
                continue
            y, x = d.get('y'), d.get('x')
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
                    G, last_poi_node, best_waypoint,
                    heuristic=lambda u, v: astar_heuristic(u, v, G),
                    weight='length',
                )
                seg_wp_home = nx.astar_path(
                    G, best_waypoint, start_node,
                    heuristic=lambda u, v: astar_heuristic(u, v, G),
                    weight='length',
                )
                detour_dist = path_length_m(G, seg_to_wp) + path_length_m(G, seg_wp_home)
                if total_distance + detour_dist <= target_distance * 1.15:
                    full_path.extend(seg_to_wp[1:])
                    full_path.extend(seg_wp_home[1:])
                    total_distance += detour_dist
                    current_node = start_node
            except (nx.NetworkXNoPath, nx.NodeNotFound):
                pass

    # --- Phase 3: return home if not already there ---
    if current_node != start_node:
        try:
            home = nx.astar_path(
                G, current_node, start_node,
                heuristic=lambda u, v: astar_heuristic(u, v, G),
                weight='length',
            )
            total_distance += path_length_m(G, home)
            full_path.extend(home[1:])
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return None

    # Reject if still too short
    if total_distance < target_distance * 0.40:
        return None

    return {
        'type': 'walking',
        'route_type': 'multi-poi',
        'geometry': {'type': 'LineString', 'coordinates': path_coords_lonlat(G, full_path)},
        'properties': {
            'total_length_m': total_distance,
            'duration_min': round(total_distance / pace, 1),
            'duration_s': int((total_distance / pace) * 60),
            'poi_count': len(poi_nodes),
            'pois': [
                {'id': poi.id, 'name': poi.name, 'category': poi.category,
                 'lat': poi.geom.y, 'lon': poi.geom.x}
                for poi, _ in poi_nodes
            ],
        },
    }


def _find_pois_in_corridor(
    start_lat, start_lon,
    dest_lat, dest_lon,
    categories, attributes,
    negated_categories, negated_attributes,
    suggested_categories,
    timing,
    corridor_buffer_m=400,
    limit=8,
):
    """
    Find and score POIs within an elliptical corridor between start and
    destination.

    The DB pre-filter uses a bounding box; the ellipse condition is then
    applied in Python:
        d(poi, start) + d(poi, dest)  ≤  straight_line_dist + corridor_buffer_m
    This forms a true ellipse with foci at start and dest, concentrating
    results along the natural walking corridor rather than off to one side.

    Returns a list of score dicts from calculate_poi_score (same schema as
    find_and_rank_pois), sorted by total_score descending.
    """
    from django.contrib.gis.geos import Polygon
    from django.utils import timezone

    straight_line     = haversine_m(start_lat, start_lon, dest_lat, dest_lon)
    ellipse_threshold = straight_line + corridor_buffer_m

    # Bounding box in degrees (rough pre-filter only)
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

    # Ellipse filter in Python
    corridor_pois = []
    for poi in candidates:
        d_start = haversine_m(poi.geom.y, poi.geom.x, start_lat, start_lon)
        d_dest  = haversine_m(poi.geom.y, poi.geom.x, dest_lat,  dest_lon)
        if d_start + d_dest <= ellipse_threshold:
            corridor_pois.append(poi)

    if not corridor_pois:
        return []

    preferences = {
        'categories':           categories or [],
        'suggested_categories': suggested_categories or [],
        'attributes':           attributes or [],
        'negated_categories':   negated_categories or [],
        'negated_attributes':   negated_attributes or [],
        'reference_point':      (start_lat, start_lon),
        'max_distance_m':       ellipse_threshold,
        'timing':               timing,
    }

    scored = [calculate_poi_score(p, preferences) for p in corridor_pois]
    scored = [s for s in scored if s['total_score'] > 0]
    scored.sort(key=lambda x: x['total_score'], reverse=True)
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
    Generate a one-way walking route: start → [optional POI waypoints] → destination.

    Waypoint insertion strategy (greedy nearest-insertion):
    - Sort candidate waypoints by detour cost (extra metres vs. direct path).
    - Insert cheapest waypoints first until the time budget (+ 20% overage) is
      exhausted.  Accepts at most 3 waypoints to keep routes legible.
    - If no waypoints fit, returns the direct path as a valid fallback.

    This is a practical approximation of the Orienteering Problem greedy
    heuristic (Vansteenwegen et al., 2011).

    Returns route dict with route_type='one-way-via', or None if no
    path to the destination exists.
    """
    budget_m = pace * time_min
    max_m    = budget_m * 1.20  # 20% overage tolerance

    # Direct path — used as baseline and as fallback
    try:
        direct_path = nx.astar_path(
            G, start_node, dest_node,
            heuristic=lambda u, v: astar_heuristic(u, v, G),
            weight='length',
        )
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        print("[one-way] No direct path to destination")
        return None

    direct_dist = path_length_m(G, direct_path)

    if direct_dist > max_m:
        print(f"[one-way] Direct path {direct_dist:.0f}m exceeds budget {max_m:.0f}m")
        return None

    # Pre-compute (poi, poi_node, detour_cost) for each candidate waypoint.
    # detour cost = d(start→poi) + d(poi→dest) - d(start→dest)
    candidates = []
    for sp in waypoint_pois:
        poi = sp['poi']
        try:
            poi_node = nearest_node(G, poi.geom.y, poi.geom.x)
        except ValueError:
            continue

        try:
            d_start_poi = path_length_m(G, nx.astar_path(
                G, start_node, poi_node,
                heuristic=lambda u, v: astar_heuristic(u, v, G),
                weight='length',
            ))
            d_poi_dest = path_length_m(G, nx.astar_path(
                G, poi_node, dest_node,
                heuristic=lambda u, v: astar_heuristic(u, v, G),
                weight='length',
            ))
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            continue

        detour = max(0.0, d_start_poi + d_poi_dest - direct_dist)
        candidates.append({
            'poi':      poi,
            'poi_node': poi_node,
            'detour_m': detour,
            'sp':       sp,
        })

    # Sort by detour cost ascending (greedy cheapest-first insertion)
    candidates.sort(key=lambda c: c['detour_m'])

    accepted       = []
    prefix_m       = 0.0   # distance accumulated in accepted segments so far
    current_start  = start_node

    for cand in candidates:
        poi_node = cand['poi_node']

        # Re-path from current tail of the accepted chain to this waypoint,
        # then from waypoint to destination.
        try:
            seg_to_wp   = nx.astar_path(
                G, current_start, poi_node,
                heuristic=lambda u, v: astar_heuristic(u, v, G),
                weight='length',
            )
            seg_to_dest = nx.astar_path(
                G, poi_node, dest_node,
                heuristic=lambda u, v: astar_heuristic(u, v, G),
                weight='length',
            )
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            continue

        # Total route distance if this waypoint is inserted
        new_total = (
            prefix_m
            + path_length_m(G, seg_to_wp)
            + path_length_m(G, seg_to_dest)
        )

        if new_total > max_m:
            continue  # Over budget — try next (might be a cheaper detour)

        accepted.append({
            'poi':      cand['poi'],
            'poi_node': poi_node,
            'sp':       cand['sp'],
            'seg':      seg_to_wp,
        })
        prefix_m      += path_length_m(G, seg_to_wp)
        current_start  = poi_node

        if len(accepted) >= 3:
            break

    # Assemble final path
    if not accepted:
        full_path      = direct_path
        total_distance = direct_dist
        via_pois       = []
        print(f"[one-way] No waypoints fit budget — direct path ({direct_dist:.0f}m)")
    else:
        full_path      = []
        total_distance = 0.0
        current        = start_node

        for wp in accepted:
            seg = wp['seg']
            total_distance += path_length_m(G, seg)
            full_path.extend(seg if not full_path else seg[1:])
            current = wp['poi_node']

        # Final leg: last waypoint → destination
        try:
            last_seg = nx.astar_path(
                G, current, dest_node,
                heuristic=lambda u, v: astar_heuristic(u, v, G),
                weight='length',
            )
            total_distance += path_length_m(G, last_seg)
            full_path.extend(last_seg[1:])
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            # Fall back to direct if last leg fails
            full_path      = direct_path
            total_distance = direct_dist
            accepted       = []

        via_pois = [
            {
                'id':       wp['poi'].id,
                'name':     wp['poi'].name,
                'category': wp['poi'].category,
                'score':    wp['sp']['total_score'],
                'lat':      wp['poi'].geom.y,
                'lon':      wp['poi'].geom.x,
            }
            for wp in accepted
        ]
        names = ' → '.join(p['name'] for p in via_pois)
        print(f"[one-way] {len(accepted)} waypoint(s): {names} ({total_distance:.0f}m)")

    if not full_path or len(full_path) < 2:
        return None

    return {
        'type':       'walking',
        'route_type': 'one-way-via',
        'geometry':   {'type': 'LineString', 'coordinates': path_coords_lonlat(G, full_path)},
        'properties': {
            'total_length_m':   total_distance,
            'duration_s':       int((total_distance / pace) * 60),
            'is_one_way':       True,
            'via_pois':         via_pois,
            'via_poi_count':    len(via_pois),
            'destination': {
                'lat': G.nodes[dest_node]['y'],
                'lon': G.nodes[dest_node]['x'],
            },
        },
    }


def generate_one_way_discovery_routes(
    start_lat, start_lon,
    parsed_query,
    time_min=60,
    pace=80.0,
    k=3,
):
    """
    Orchestrate one-way route generation when parsed_query['destination'] is
    set (intent == 'one_way').

    Generates up to k route variants:
      Variant 0  — direct route, no waypoints (always a valid baseline)
      Variant 1  — route via the single highest-scoring corridor POI
      Variant 2  — route via the top-2 scoring corridor POIs
      Variant 3  — route via the 2nd and 3rd scoring POIs (different combo)

    Variants with the same total_length_m bucket (±50 m) are deduped so the
    user never sees identical routes labelled differently.  Final results are
    sorted by poi_score descending.

    Args:
        start_lat/lon:  user's GPS position (route origin)
        parsed_query:   full v2 parsed query dict
        time_min:       time budget in minutes
        pace:           walking pace in m/min
        k:              max number of routes to return

    Returns:
        List of route dicts (may be empty if destination is unreachable).
    """
    destination = parsed_query.get('destination')
    if not destination:
        return []

    dest_lat  = destination['lat']
    dest_lon  = destination['lon']
    dest_name = destination.get('name', 'destination')

    try:
        G          = get_simple_graph()
        start_node = nearest_node_fast(start_lat, start_lon)
        dest_node  = nearest_node_fast(dest_lat, dest_lon)
    except Exception:
        G_raw = load_graph()
        G     = as_simple_digraph(G_raw)
        try:
            start_node = nearest_node(G, start_lat, start_lon)
            dest_node  = nearest_node(G, dest_lat, dest_lon)
        except ValueError:
            return []

    print(f"[one-way] {start_lat:.4f},{start_lon:.4f} → {dest_name} ({dest_lat:.4f},{dest_lon:.4f})")

    # Buffer scales with straight-line distance: short trips get tighter
    # corridors, long trips allow wider deviation (capped at 600 m).
    straight_line     = haversine_m(start_lat, start_lon, dest_lat, dest_lon)
    corridor_buffer_m = max(200, min(600, straight_line * 0.25))

    corridor_pois = _find_pois_in_corridor(
        start_lat=start_lat,
        start_lon=start_lon,
        dest_lat=dest_lat,
        dest_lon=dest_lon,
        categories=parsed_query.get('categories', []),
        attributes=parsed_query.get('attributes', []),
        negated_categories=parsed_query.get('negated_categories', []),
        negated_attributes=parsed_query.get('negated_attributes', []),
        suggested_categories=parsed_query.get('suggested_categories', []),
        timing=parsed_query.get('timing'),
        corridor_buffer_m=corridor_buffer_m,
        limit=8,
    )
    print(f"[one-way] Found {len(corridor_pois)} corridor POIs (buffer {corridor_buffer_m:.0f}m)")

    poi_sets = [
        [],                   # Variant 0: direct
        corridor_pois[:1],    # Variant 1: single best POI
        corridor_pois[:2],    # Variant 2: top-2 POIs
        corridor_pois[1:3],   # Variant 3: 2nd+3rd POIs (different path)
    ]

    routes = []
    for poi_set in poi_sets[:k + 1]:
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
        via = route['properties'].get('via_pois', [])
        if via:
            matched = [sp for sp in corridor_pois if sp['poi_id'] in {p['id'] for p in via}]
            poi_score = sum(sp['total_score'] for sp in matched) / len(matched) if matched else 50
        else:
            poi_score = 50  # Direct route — neutral score

        route['properties']['poi_score']        = poi_score
        route['properties']['destination_name'] = dest_name
        routes.append(route)

        if len(routes) >= k:
            break

    # Deduplicate by distance bucket (±50 m → same route)
    seen_buckets = set()
    deduped      = []
    for r in routes:
        bucket = round(r['properties']['total_length_m'] / 50) * 50
        if bucket not in seen_buckets:
            seen_buckets.add(bucket)
            deduped.append(r)

    deduped.sort(key=lambda r: r['properties'].get('poi_score', 0), reverse=True)
    print(f"[one-way] Returning {len(deduped)} route(s) to {dest_name}")
    return deduped[:k]


# ============================================================
# NEW (Day 3): Feature-biased A* weight function
# ============================================================

# Discount multipliers applied to waterway-adjacent edges during A*.
# A value of 0.4 makes those edges appear 2.5× shorter to the pathfinder,
# strongly biasing routes to stay alongside the water feature.
# The multiplier is intentionally aggressive — real walking distance is
# unchanged; only the heuristic cost used by A* is discounted.
_FEATURE_DISCOUNT = {
    'canal':      0.15,  # ~7x cheaper — strong enough to overcome longer towpath routes
    'river':      0.20,  # slightly softer, river paths less uniformly tagged
    'waterfront': 0.20,
    'park_path':  0.55,  # park paths sparsely tagged — mild bias only
}


def _make_waterway_weight_fn(route_feature: str):
    """
    Return a weight callable suitable for nx.astar_path(..., weight=fn).

    The callable receives (u, v, edge_data) and returns an effective cost.
    Waterway-adjacent edges matching the requested feature get their cost
    discounted, making A* strongly prefer routes that stay alongside the
    water feature.

    For features with no specific waterway_type match (e.g. 'park_path'),
    the discount applies to all waterway_adjacent edges as a mild boost.

    Args:
        route_feature: 'canal' | 'river' | 'waterfront' | 'park_path'

    Returns:
        Callable (u, v, data) → float
    """
    discount    = _FEATURE_DISCOUNT.get(route_feature, 1.0)
    # waterway_type values that match this feature request
    target_type = route_feature if route_feature in ('canal', 'river') else None

    def weight_fn(u, v, data):
        length = data.get('length', 1.0)
        if not data.get('waterway_adjacent', False):
            return length
        # If the user asked for a specific type (canal/river), only discount
        # edges of that type.  For generic 'waterfront'/'park_path', discount
        # all waterway-adjacent edges.
        if target_type is None or data.get('waterway_type') == target_type:
            return length * discount
        return length

    return weight_fn


# ============================================================
# NEW (Day 3): Linear feature (canal/river) route generator
# ============================================================

def generate_linear_feature_routes(
    G,
    start_node,
    route_feature: str,
    time_min: int,
    pace: float = 80.0,
    k: int = 3,
):
    """
    Generate loop routes biased to follow a linear waterway feature
    (canal towpath, river path, etc.).

    Strategy
    --------
    A* normally minimises total path length.  Here we pass a custom weight
    function that discounts waterway-adjacent edges, so the pathfinder
    *prefers* them without being *forced* to use them — it will still route
    around gaps in the towpath network rather than failing entirely.

    We generate k candidate midpoints in different compass directions (same
    angular sector approach as generate_loop_routes), then run the biased
    A* in both directions.  Candidates that don't actually use any waterway
    edges are filtered out so the user doesn't get a generic loop labelled
    as a canal walk.

    Args:
        G:             Simplified DiGraph with waterway_adjacent tags
        start_node:    Graph node ID for the route origin
        route_feature: 'canal' | 'river' | 'waterfront' | 'park_path'
        time_min:      Time budget in minutes
        pace:          Walking pace in m/min
        k:             Number of routes to return

    Returns:
        List of route dicts with route_type='linear-feature', may be empty.
    """
    from api.utils.graph import calculate_bearing

    weight_fn       = _make_waterway_weight_fn(route_feature)
    target_distance = pace * time_min
    midpoint_target = target_distance / 2.0

    lo = midpoint_target * 0.40
    hi = midpoint_target * 1.80

    # ---- Find midpoint candidates from waterway-adjacent nodes only ----
    # Collect all nodes that sit on at least one waterway-adjacent edge
    # matching the requested feature type.  Using these as midpoints
    # guarantees the loop passes through the waterway rather than hoping
    # the biased A* stumbles onto it from a random midpoint.
    target_type = route_feature if route_feature in ('canal', 'river') else None

    waterway_nodes = set()
    for u, v, d in G.edges(data=True):
        if not d.get('waterway_adjacent', False):
            continue
        if target_type and d.get('waterway_type') != target_type:
            continue
        waterway_nodes.add(u)
        waterway_nodes.add(v)

    print(f"[linear] {len(waterway_nodes)} waterway nodes for '{route_feature}'")

    if not waterway_nodes:
        print(f"[linear] No waterway nodes found for {route_feature}")
        return []

    # Score each waterway node by distance to midpoint_target
    candidates = []
    for n in waterway_nodes:
        nd = G.nodes[n]
        y, x = nd.get('y'), nd.get('x')
        if y is None or x is None:
            continue
        h = astar_heuristic(start_node, n, G)
        if h < lo or h > hi:
            continue
        bearing = calculate_bearing(G, start_node, n)
        candidates.append((abs(h - midpoint_target), n, bearing))

    if not candidates:
        print(f"[linear] No waterway nodes in distance range [{lo:.0f}, {hi:.0f}]m")
        return []

    candidates.sort(key=lambda x: x[0])
    print(f"[linear] {len(candidates)} waterway candidates in range")

    # Angular sector selection — varied routes along different parts of waterway
    sector_size = 360.0 / max(k, 3)
    sectors     = {}
    for score, node, bearing in candidates:
        sector = int(bearing / sector_size)
        sectors.setdefault(sector, []).append((score, node, bearing))

    diverse_midpoints = []
    used_bearings     = []
    MIN_SEP           = 25.0

    for sector_id in sorted(sectors.keys()):
        for score, node, bearing in sectors[sector_id][:15]:
            min_sep = min(
                (abs(bearing - ub) if abs(bearing - ub) <= 180
                 else 360 - abs(bearing - ub))
                for ub in used_bearings
            ) if used_bearings else 999
            if min_sep >= MIN_SEP:
                diverse_midpoints.append((score, node, bearing))
                used_bearings.append(bearing)
                break

    # Fallback: if angular diversity gives too few, take closest candidates
    if len(diverse_midpoints) < k:
        existing_nodes = {n for _, n, _ in diverse_midpoints}
        for score, node, bearing in candidates:
            if node not in existing_nodes:
                diverse_midpoints.append((score, node, bearing))
                existing_nodes.add(node)
            if len(diverse_midpoints) >= k * 2:
                break

    print(f"[linear] {len(diverse_midpoints)} diverse midpoints selected")

    # ---- Generate biased loops ----
    accepted_routes = []
    loop_lo = target_distance * 0.55
    loop_hi = target_distance * 1.45

    for _score, midpoint, _bearing in diverse_midpoints:
        if len(accepted_routes) >= k:
            break

        # Both legs use biased A* — midpoint is on the waterway so both
        # the outbound and return paths are pulled toward waterway edges.
        try:
            outbound = nx.astar_path(
                G, start_node, midpoint,
                heuristic=lambda u, v: astar_heuristic(u, v, G),
                weight=weight_fn,
            )
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            continue

        try:
            return_path = nx.astar_path(
                G, midpoint, start_node,
                heuristic=lambda u, v: astar_heuristic(u, v, G),
                weight=weight_fn,
            )
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            continue

        full_path      = outbound + return_path[1:]
        total_distance = path_length_m(G, outbound) + path_length_m(G, return_path)

        if not (loop_lo <= total_distance <= loop_hi):
            continue

        # Count what fraction of edges are waterway-adjacent
        waterway_edge_count = sum(
            1 for u, v in zip(full_path[:-1], full_path[1:])
            if G[u][v].get('waterway_adjacent', False)
        )
        total_edges        = len(full_path) - 1
        waterway_fraction  = waterway_edge_count / total_edges if total_edges else 0

        # Require at least 5% waterway edges — the canal network is sparse
        # (~184 edges out of 117k) so even a good canal route will have a
        # low overall fraction.  This still filters out fully generic loops.
        if waterway_fraction < 0.05:
            print(f"[linear] Rejected loop — only {waterway_fraction:.0%} waterway edges")
            continue

        coords = path_coords_lonlat(G, full_path)
        accepted_routes.append({
            'type':       'walking',
            'route_type': 'linear-feature',
            'geometry':   {'type': 'LineString', 'coordinates': coords},
            'properties': {
                'total_length_m':    total_distance,
                'duration_s':        int((total_distance / pace) * 60),
                'route_feature':     route_feature,
                'waterway_fraction': round(waterway_fraction, 2),
                'poi_score':         60 + waterway_fraction * 40,  # score by feature coverage
            },
        })
        print(
            f"[linear] ✓ {route_feature} loop {total_distance:.0f}m "
            f"({waterway_fraction:.0%} waterway)"
        )

    return accepted_routes


def generate_discovery_routes(lat, lon, parsed_query, time_min=60, pace=80.0, k=3):
    """
    Top-level orchestrator. Dispatches to the correct strategy based on
    parsed_query['intent']:

      'one_way'        → generate_one_way_discovery_routes (Day 2)
                         Falls back to loop-based discovery if destination
                         is unreachable or generation fails.
      'discover'       → POI-targeted loops + multi-POI loops (original)
      'explore'        → Generic loop fallback (original)
      'linear_feature' → Generic loop fallback for now (Day 3 adds edge biasing)

    The parsed_query['reference_point'] key — set by views_discovery when an
    area_constraint is geocoded — is used instead of (lat, lon) for POI search
    so that "cafes in city centre" scores POIs relative to city centre, not the
    user's GPS position.
    """
    # ------------------------------------------------------------------
    # BRANCH A: One-way routing
    # ------------------------------------------------------------------
    if parsed_query.get('intent') == 'one_way' and parsed_query.get('destination'):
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

    # ------------------------------------------------------------------
    # BRANCH B: Linear feature routing (canal / river)
    # ------------------------------------------------------------------
    if parsed_query.get('intent') == 'linear_feature' and parsed_query.get('route_feature'):
        try:
            G          = get_simple_graph()
            start_node = nearest_node_fast(lat, lon)
        except Exception:
            G_raw = load_graph()
            G     = as_simple_digraph(G_raw)
            try:
                start_node = nearest_node(G, lat, lon)
            except ValueError:
                return []

        routes = generate_linear_feature_routes(
            G=G,
            start_node=start_node,
            route_feature=parsed_query['route_feature'],
            time_min=time_min,
            pace=pace,
            k=k,
        )
        if routes:
            return routes
        # No waterway edges found near the user (e.g. they're far from a canal)
        # — fall through to standard loop discovery as graceful degradation.
        print(f"[discovery] Linear feature routing failed for '{parsed_query['route_feature']}', falling back to loops")

    # ------------------------------------------------------------------
    # BRANCH C: Loop-based discovery (original logic)
    # ------------------------------------------------------------------
    try:
        G = get_simple_graph()
        start_node = nearest_node_fast(lat, lon)
    except Exception:
        G_raw = load_graph()
        G = as_simple_digraph(G_raw)
        try:
            start_node = nearest_node(G, lat, lon)
        except ValueError:
            return []

    routes = []

    # Use area-constrained reference point for POI scoring if available
    # (set by views_discovery._apply_area_constraint before this call)
    ref_point = parsed_query.get('reference_point', (lat, lon))

    # Compute distance bounds based on time budget.
    # The POI should act as the natural midpoint of the walk, so it should
    # be roughly at target_distance/2 from the start.
    # - min: flat 400m minimum — avoids POIs right outside the front door
    #        but doesn't exclude the whole city centre for short walks
    # - max: 130% of half-budget — keeps POIs reachable within time budget
    target_distance = pace * time_min
    half_budget = target_distance / 2.0
    # POI should be at roughly half the time budget away.
    # min = 50% of half_budget so trivially close POIs are excluded
    # max = 120% of half_budget so the round trip fits within budget
    poi_min_distance_m = max(300.0, half_budget * 0.50)
    poi_max_distance_m = half_budget * 1.20

    base_preferences = {
        'categories':           parsed_query.get('categories', []),
        'suggested_categories': parsed_query.get('suggested_categories', []),
        'attributes':           parsed_query.get('attributes', []),
        'negated_categories':   parsed_query.get('negated_categories', []),
        'negated_attributes':   parsed_query.get('negated_attributes', []),
        'reference_point':      ref_point,
        'timing':               parsed_query.get('timing'),
        'seen_poi_ids':         parsed_query.get('seen_poi_ids', []),
    }

    # First pass: budget-aware search with min/max distance.
    # ideal_distance_m tells the scorer to reward POIs near the walk midpoint.
    preferences = {
        **base_preferences,
        'max_distance_m':   poi_max_distance_m,
        'min_distance_m':   poi_min_distance_m,
        'ideal_distance_m': half_budget,
    }

    print(f"[discovery] POI search: min={poi_min_distance_m:.0f}m max={poi_max_distance_m:.0f}m "
          f"(budget={target_distance:.0f}m)")

    top_pois = find_and_rank_pois(preferences, limit=10)

    # Fallback: if nothing found with distance constraints, widen the search
    if not top_pois:
        print("[discovery] No POIs in budget range — widening search")
        preferences = {
            **base_preferences,
            'max_distance_m': max(poi_max_distance_m * 2, 3000),
            'min_distance_m': 0,
        }
        top_pois = find_and_rank_pois(preferences, limit=10)

    if not top_pois:
        print("[discovery] No POIs found matching criteria")
    else:
        print(f"[discovery] Found {len(top_pois)} POIs")

    # Single-POI routes
    for scored_poi in top_pois[:3]:
        poi = scored_poi['poi']
        route = generate_poi_targeted_route(G, start_node, poi, time_min, pace)
        if route:
            route['properties']['poi_score'] = scored_poi['total_score']
            route['properties']['poi_score_breakdown'] = scored_poi['breakdown']
            routes.append(route)
            print(f"[discovery] ✓ Route to {poi.name} (score: {scored_poi['total_score']:.1f})")

    # Multi-POI routes
    if len(top_pois) >= 2:
        for combo in [top_pois[:2], top_pois[1:3], top_pois[:3]]:
            poi_objects = [sp['poi'] for sp in combo]
            route = generate_multi_poi_route(G, start_node, poi_objects, time_min, pace)
            if route:
                route['properties']['poi_score'] = sum(sp['total_score'] for sp in combo) / len(combo)
                routes.append(route)
                print(f"[discovery] ✓ Multi-POI: {' → '.join(p.name for p in poi_objects)}")

    # Fallback to standard loops
    if not routes:
        print("[discovery] Falling back to standard loops")
        try:
            from api.views_suggest import generate_loop_routes
            fallback = generate_loop_routes(
                G, start_node, pace * time_min, k,
                near_kind=None, radius_m=400.0, t0=None,
            )
            routes.extend(fallback)
        except (ImportError, TypeError) as e:
            print(f"[discovery] Fallback failed ({e})")
            return []

    routes.sort(key=lambda r: r.get('properties', {}).get('poi_score', 0), reverse=True)

    # Diversity enhancement
    if len(routes) > k:
        try:
            from api.utils.discovery_integration import enhance_discovery_routes
            print(f"[discovery] Applying diversity enhancement to {len(routes)} routes")

            prepared = []
            for route in routes:
                coords = route['geometry']['coordinates']
                props = route.get('properties', {})
                pois_list = []
                for p in route.get('pois_along_route', []):
                    pois_list.append({'name': p.get('name', ''), 'kind': p.get('category', '')})
                if 'target_poi_name' in props:
                    pois_list.append({'name': props.get('target_poi_name', ''),
                                      'kind': props.get('target_poi_category', '')})
                prepared.append({
                    **route,
                    'coords':    [(c[1], c[0]) for c in coords],
                    'pois':      pois_list,
                    'distance':  props.get('total_length_m', 0),
                    'poi_score': props.get('poi_score', 70),
                })

            enhanced = enhance_discovery_routes(
                routes=prepared, max_routes=k, use_pareto=True, min_diversity=0.35,
            )
            for r in enhanced:
                r.setdefault('properties', {})['diversity_score'] = r.get('diversity_score', 0)
            return enhanced

        except Exception as e:
            import traceback
            print(f"[discovery] Diversity enhancement failed: {e}")
            traceback.print_exc()
            return routes[:k]

    return routes[:k]


def enrich_route_with_nearby_pois(route, categories=None, buffer_m=200, limit=5):
    """Attach nearby POIs to a route dict (adds 'pois_along_route' key)."""
    if 'geometry' not in route or 'coordinates' not in route['geometry']:
        return route

    pois = find_pois_along_route(
        route['geometry']['coordinates'],
        categories=categories,
        buffer_m=buffer_m,
        limit=limit,
    )
    route['pois_along_route'] = [
        {
            'id':       p['poi_id'],
            'name':     p['poi_name'],
            'category': p['poi_category'],
            'score':    p['total_score'],
            'lat':      p['poi'].geom.y,
            'lon':      p['poi'].geom.x,
        }
        for p in pois
    ]
    return route


# ============================================
# THEME-BASED ROUTE GENERATION
# ============================================

THEMES = {
    'food_tour':     {'categories': ['restaurant', 'cafe', 'bar'],
                      'description': 'Explore local dining spots'},
    'culture_walk':  {'categories': ['museum', 'gallery', 'entertainment'],
                      'description': 'Discover cultural venues'},
    'nature_escape': {'categories': ['park'], 'attributes': ['quiet'],
                      'description': 'Peaceful green spaces'},
    'coffee_crawl':  {'categories': ['cafe'],
                      'description': 'Best cafes in the area'},
    'pub_trail':     {'categories': ['bar'],
                      'description': 'Historic pubs and bars'},
}


def generate_theme_route(lat, lon, theme, time_min=60, pace=80.0):
    """Generate a route for a predefined theme. Returns route dict or None."""
    if theme not in THEMES:
        return None

    cfg = THEMES[theme]
    parsed_query = {
        'categories':           cfg.get('categories', []),
        'attributes':           cfg.get('attributes', []),
        'negated_categories':   [],
        'negated_attributes':   [],
        'suggested_categories': [],
        'max_distance_m':       1000,
    }

    routes = generate_discovery_routes(lat, lon, parsed_query, time_min, pace, k=1)
    if routes:
        routes[0]['properties']['theme'] = theme
        routes[0]['properties']['theme_description'] = cfg['description']
        return routes[0]
    return None