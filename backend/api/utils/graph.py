"""
Graph utilities — OSMnx loading, simplification, pathfinding helpers.
"""

import os
import math
import osmnx as ox
import networkx as nx
from api.utils.regions import GRAPH_FILES

# Legacy single-file path — used as fallback when region is not specified
GRAPH_PATH = "/app/data/walk.graphml"

# Module-level raw-graph cache (keyed by region name or 'default')
_G_CACHE = {}

# Module-level simple-graph cache — kept for as_simple_digraph's global cache
_G_SIMPLE = None


def load_graph(region: str = None):
    """
    Load and return the raw OSMnx MultiDiGraph for a region.

    Args:
        region: Region name string (key in region_resolver.REGIONS).
                If None, falls back to the legacy single GRAPH_PATH.

    Returns:
        OSMnx MultiDiGraph.

    Raises:
        FileNotFoundError if the GraphML file does not exist.
    """
    global _G_CACHE

    cache_key = region or "default"

    if cache_key in _G_CACHE:
        return _G_CACHE[cache_key]

    # Resolve the file path
    if region is not None:
        try:
            path = GRAPH_FILES[region]["graphml"]
        except KeyError:
            raise KeyError(f"Unknown region '{region}'")
    else:
        path = GRAPH_PATH

    if not os.path.exists(path):
        raise FileNotFoundError(
            f"GraphML not found at {path}. "
            f"Build the walk graph for region '{region or 'default'}' first."
        )

    G = ox.load_graphml(path)
    _G_CACHE[cache_key] = G
    return G


def as_simple_digraph(G):
    """
    Convert an OSMnx MultiDiGraph to a simplified DiGraph suitable for A*.
    """
    global _G_SIMPLE

    H = nx.DiGraph()

    # Copy nodes with coordinates
    for n, d in G.nodes(data=True):
        H.add_node(n, x=d.get("x"), y=d.get("y"))

    # Collapse parallel edges — keep shortest, preserve metadata
    for u, v, data in G.edges(data=True):
        length = float(data.get("length", float("inf")))
        if H.has_edge(u, v):
            if length < H[u][v]["length"]:
                H[u][v]["length"] = length
                H[u][v]["name"] = data.get("name")
                H[u][v]["highway"] = data.get("highway")
        else:
            H.add_edge(
                u,
                v,
                length=length,
                name=data.get("name"),
                highway=data.get("highway"),
            )

    _CANAL_NAMES = {
        # Greater Manchester
        "bridgewater way",
        "bridgewater canal",
        "great bridgewater street",
        "rochdale canal",
        "rochdale canal tow path",
        "ashton canal",
        "peak forest canal",
        "macclesfield canal",
        "manchester ship canal",
        "leigh branch",
        "hulme lock",
        "cornbrook way",
        # Merseyside
        "leeds and liverpool canal",
        "sankey canal",
        "sankey valley",
        "st helens canal",
        # Cheshire
        "shropshire union canal",
        "trent and mersey canal",
        "llangollen canal",
        "middlewich branch",
    }
    _RIVER_NAMES = {
        # Greater Manchester
        "river irwell",
        "irwell river park",
        "irwell place",
        "irwell street",
        "river medlock",
        "medlock street",
        "upper medlock street",
        "river irk",
        "river mersey",
        "river tame",
        "river goyt",
        "river etherow",
        "river bollin",
        "river roch",
        "riverside walk",
        "riverside",
        # Merseyside
        "river alt",
        "river dee",
        "river weaver",
        # Cheshire
        "river dane",
        "river gowy",
        "river wheelock",
    }
    _WATERWAY_HIGHWAY = {"cycleway"}

    _CANAL_KEYWORDS = {
        "canal",
        "towpath",
        "tow path",
        "canalside",
        "canal side",
        "lock",
        "basin",
        "wharf",
        "wharfside",
        "waterside",
        "narrowboat",
    }
    _RIVER_KEYWORDS = {
        "river",
        "riverside",
        "riverbank",
        "river bank",
    }

    _FALSE_POSITIVE_NAMES = {
        "canal street",
        "canal road",
        "lock street",
        "locke street",
        "river street",
        "river road",
    }

    for u, v, d in H.edges(data=True):
        raw_name = d.get("name") or ""
        raw_highway = d.get("highway") or ""

        if isinstance(raw_name, list):
            name = " ".join(str(x) for x in raw_name).lower()
        else:
            name = str(raw_name).lower()

        if isinstance(raw_highway, list):
            highway = " ".join(str(x) for x in raw_highway).lower()
        else:
            highway = str(raw_highway).lower()

        # Skip known false positives
        is_false_positive = name in _FALSE_POSITIVE_NAMES

        # Specific named canals/rivers (high confidence)
        is_named_canal = any(c in name for c in _CANAL_NAMES)
        is_named_river = any(r in name for r in _RIVER_NAMES)

        # Generic keyword match (medium confidence — exclude false positives)
        is_generic_canal = not is_false_positive and any(
            kw in name for kw in _CANAL_KEYWORDS
        )
        is_generic_river = not is_false_positive and any(
            kw in name for kw in _RIVER_KEYWORDS
        )

        # Highway-type match (cycleway/path near water features)
        is_waterway_hw = highway in {"cycleway", "path", "footway"} and (
            "canal" in name
            or "river" in name
            or "towpath" in name
            or "tow path" in name
            or "waterside" in name
        )

        is_canal = is_named_canal or is_generic_canal
        is_river = is_named_river or is_generic_river

        H[u][v]["waterway_adjacent"] = is_canal or is_river or is_waterway_hw
        H[u][v]["waterway_type"] = (
            "canal"
            if is_canal
            else "river"
            if is_river
            else "waterway"
            if is_waterway_hw
            else None
        )

    _G_SIMPLE = H
    return H


def haversine_m(lat1, lon1, lat2, lon2):
    R = 6371000.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(dlon / 2) ** 2
    )
    return 2 * R * math.asin(math.sqrt(a))


def nearest_node(G, lat, lon):
    """
    O(n) nearest node scan.
    Prefer nearest_node_fast() / nearest_node_for_region() from graph_cache
    for hot paths.  Still used for POI snapping and explicit-graph calls.
    """
    best = None
    best_d = float("inf")
    for nid, d in G.nodes(data=True):
        y, x = d.get("y"), d.get("x")
        if y is None or x is None:
            continue
        dist = haversine_m(lat, lon, y, x)
        if dist < best_d:
            best_d = dist
            best = nid
    if best is None:
        raise ValueError("No nodes with coordinates found in graph.")
    return best


def path_length_m(G, path):
    dist = 0.0
    for u, v in zip(path[:-1], path[1:]):
        data = G.get_edge_data(u, v)
        if isinstance(G, nx.DiGraph):
            dist += float(data["length"])
        else:
            lengths = [
                float(d["length"])
                for _, d in data.items()
                if isinstance(d, dict) and "length" in d
            ]
            if lengths:
                dist += min(lengths)
    return float(dist)


def path_coords_lonlat(G, path):
    return [[G.nodes[n]["x"], G.nodes[n]["y"]] for n in path]


def astar_heuristic(u, v, G):
    yu, xu = G.nodes[u]["y"], G.nodes[u]["x"]
    yv, xv = G.nodes[v]["y"], G.nodes[v]["x"]
    return haversine_m(yu, xu, yv, xv)


def calculate_bearing(G, start_node, end_node):
    """Compass bearing from start to end node in degrees (0-360)."""
    lat1 = math.radians(G.nodes[start_node]["y"])
    lat2 = math.radians(G.nodes[end_node]["y"])
    dlon = math.radians(G.nodes[end_node]["x"] - G.nodes[start_node]["x"])

    x = math.sin(dlon) * math.cos(lat2)
    y = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(
        dlon
    )

    bearing_deg = math.degrees(math.atan2(x, y))
    return (bearing_deg + 360) % 360


def path_to_edges(path):
    if len(path) < 2:
        return set()
    return set(zip(path[:-1], path[1:]))


def calculate_jaccard_similarity(path1, path2):
    if not path1 or not path2:
        return 0.0
    edges1 = path_to_edges(path1)
    edges2 = path_to_edges(path2)
    if not edges1 or not edges2:
        return 0.0
    intersection = edges1.intersection(edges2)
    union = edges1.union(edges2)
    return len(intersection) / len(union) if union else 0.0


def _discrete_frechet(P, Q):
    if not P or not Q:
        return float("inf")
    m, n = len(P), len(Q)

    def dist(a, b):
        return haversine_m(a[1], a[0], b[1], b[0])

    ca = [[0.0] * n for _ in range(m)]
    ca[0][0] = dist(P[0], Q[0])
    for i in range(1, m):
        ca[i][0] = max(ca[i - 1][0], dist(P[i], Q[0]))
    for j in range(1, n):
        ca[0][j] = max(ca[0][j - 1], dist(P[0], Q[j]))
    for i in range(1, m):
        for j in range(1, n):
            ca[i][j] = max(
                min(ca[i - 1][j], ca[i - 1][j - 1], ca[i][j - 1]), dist(P[i], Q[j])
            )
    return ca[m - 1][n - 1]


def frechet_similarity(path1_coords, path2_coords, max_distance_m=150):
    MAX_POINTS = 50

    def downsample(coords, n):
        if len(coords) <= n:
            return coords
        step = len(coords) / n
        return [coords[int(i * step)] for i in range(n)]

    P = downsample(path1_coords, MAX_POINTS)
    Q = downsample(path2_coords, MAX_POINTS)
    fd = _discrete_frechet(P, Q)
    return fd < max_distance_m


def penalize_edges(G, edges_to_penalize, multiplier=3.0):
    G_penalized = G.copy()
    for u, v in edges_to_penalize:
        if G_penalized.has_edge(u, v):
            G_penalized[u][v]["length"] *= multiplier
    return G_penalized


def bidirectional_astar_path(G, source, target, heuristic=None, weight="length"):
    """
    Bidirectional A* pathfinding between source and target.

    Args:
        G:          NetworkX DiGraph (simplified walking graph)
        source:     Start node ID
        target:     Goal node ID
        heuristic:  Function h(u, v) -> estimated cost from u to v.
                    Defaults to haversine distance using node coordinates.
        weight:     Edge attribute to use as cost (default: 'length')

    Returns:
        List of node IDs forming the shortest path from source to target.

    Raises:
        nx.NetworkXNoPath:   if no path exists between source and target
        nx.NodeNotFound:     if source or target are not in G
    """
    if source not in G:
        raise nx.NodeNotFound(f"Source node {source} not in graph")
    if target not in G:
        raise nx.NodeNotFound(f"Target node {target} not in graph")
    if source == target:
        return [source]

    # Default heuristic: haversine distance between node coordinates
    if heuristic is None:

        def heuristic(u, v):
            return astar_heuristic(u, v, G)

    # Forward search data structures (source -> target)
    # open_fwd: min-heap of (f_score, counter, node)
    # counter breaks ties deterministically
    import heapq

    counter = 0

    # g_fwd[n] = best known cost from source to n
    g_fwd = {source: 0.0}
    # parent_fwd[n] = predecessor of n on best forward path
    parent_fwd = {source: None}
    # closed_fwd = nodes whose optimal forward cost is finalised
    closed_fwd = set()

    h_fwd_source = heuristic(source, target)
    open_fwd = [(h_fwd_source, counter, source)]
    # Track minimum f in forward open set for termination
    f_min_fwd = h_fwd_source

    # Backward search data structures (target -> source)
    # Backward search uses the reversed graph so edge costs are correct.
    # reverse the heuristic direction too (h(v, u) instead of h(u, v)).
    g_bwd = {target: 0.0}
    parent_bwd = {target: None}
    closed_bwd = set()

    counter += 1
    h_bwd_target = heuristic(target, source)
    open_bwd = [(h_bwd_target, counter, target)]
    f_min_bwd = h_bwd_target

    # Best complete path tracking
    best_cost = float("inf")
    best_meeting_node = None

    def _reconstruct(meeting_node):
        """Build full path from source to target via meeting_node."""
        # Forward segment: source -> meeting_node
        fwd = []
        node = meeting_node
        while node is not None:
            fwd.append(node)
            node = parent_fwd[node]
        fwd.reverse()

        # Backward segment: meeting_node -> target
        bwd = []
        node = parent_bwd[meeting_node]
        while node is not None:
            bwd.append(node)
            node = parent_bwd[node]

        return fwd + bwd

    def _edge_cost(u, v):
        """Get edge cost, returning inf if edge doesn't exist."""
        if G.has_edge(u, v):
            return float(G[u][v].get(weight, float("inf")))
        return float("inf")

    # --- Main loop ---
    while open_fwd or open_bwd:
        # Termination: best complete path cannot be improved further.
        # Pohl's criterion: stop when best_cost <= f_min_fwd + f_min_bwd.
        # f_min values are the minimum possible cost of any path through
        # the respective open sets, so any undiscovered path must cost more.
        if best_meeting_node is not None:
            f_min_fwd = open_fwd[0][0] if open_fwd else float("inf")
            f_min_bwd = open_bwd[0][0] if open_bwd else float("inf")
            if best_cost <= f_min_fwd + f_min_bwd:
                return _reconstruct(best_meeting_node)

        # Choose which frontier to expand: the one with smaller f_score.
        # This keeps both searches advancing at roughly the same rate.
        expand_forward = open_fwd and (not open_bwd or open_fwd[0][0] <= open_bwd[0][0])

        if expand_forward:
            f, _, u = heapq.heappop(open_fwd)
            if u in closed_fwd:
                continue
            closed_fwd.add(u)

            for v in G.successors(u):
                if v in closed_fwd:
                    continue
                edge_w = _edge_cost(u, v)
                if edge_w == float("inf"):
                    continue
                tentative_g = g_fwd[u] + edge_w
                if tentative_g < g_fwd.get(v, float("inf")):
                    g_fwd[v] = tentative_g
                    parent_fwd[v] = u
                    h = heuristic(v, target)
                    counter += 1
                    heapq.heappush(open_fwd, (tentative_g + h, counter, v))

                    # Check if this node is also reachable from the backward search
                    if v in g_bwd:
                        path_cost = tentative_g + g_bwd[v]
                        if path_cost < best_cost:
                            best_cost = path_cost
                            best_meeting_node = v

        else:
            f, _, u = heapq.heappop(open_bwd)
            if u in closed_bwd:
                continue
            closed_bwd.add(u)

            # Backward search traverses predecessors (reversed edges)
            for v in G.predecessors(u):
                if v in closed_bwd:
                    continue
                edge_w = _edge_cost(v, u)  # cost of edge v->u in original graph
                if edge_w == float("inf"):
                    continue
                tentative_g = g_bwd[u] + edge_w
                if tentative_g < g_bwd.get(v, float("inf")):
                    g_bwd[v] = tentative_g
                    parent_bwd[v] = u
                    h = heuristic(v, source)
                    counter += 1
                    heapq.heappush(open_bwd, (tentative_g + h, counter, v))

                    # Check if this node is also reachable from the forward search
                    if v in g_fwd:
                        path_cost = g_fwd[v] + tentative_g
                        if path_cost < best_cost:
                            best_cost = path_cost
                            best_meeting_node = v

    # Both open sets exhausted without meeting — no path exists
    if best_meeting_node is not None:
        return _reconstruct(best_meeting_node)

    raise nx.NetworkXNoPath(f"No path between {source} and {target}")
