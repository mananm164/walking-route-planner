"""
Graph Cache — per-region lazy loading with pickle acceleration.

Each region (greater_manchester, merseyside, cheshire) has its own:
  - Simplified DiGraph  (_SIMPLE_GRAPHS dict)
  - KDTree spatial index (_SPATIAL_INDEXES dict)
  - Node list for KDTree lookup (_NODE_LISTS dict)
"""

import gc
import os
import pickle
import threading
import time

import networkx as nx
import numpy as np

from api.utils.graph import load_graph, as_simple_digraph, nearest_node
from api.utils.regions import detect_region, REGIONS, GRAPH_FILES

try:
    from scipy.spatial import KDTree

    _SCIPY_AVAILABLE = True
except ImportError:
    KDTree = None
    _SCIPY_AVAILABLE = False
    print("[CACHE] scipy not available — falling back to O(n) nearest node.")


DEFAULT_REGION = "greater_manchester"

_CANONICAL = {
    "manchester_city_centre": "greater_manchester",
    "liverpool_city_centre": "merseyside",
    "north_west_england": "greater_manchester",
}


def _canonical(region: str) -> str:
    return _CANONICAL.get(region, region)


# ---------------------------------------------------------------------------
# Per-region in-memory caches
# ---------------------------------------------------------------------------
_SIMPLE_GRAPHS = {}  # region -> DiGraph
_SPATIAL_INDEXES = {}  # region -> KDTree
_NODE_LISTS = {}  # region -> list of node IDs

# One lock per region prevents duplicate builds under concurrent requests
_unique_regions = list({_canonical(r) for r in GRAPH_FILES})
_REGION_LOCKS = {r: threading.Lock() for r in _unique_regions}


# ---------------------------------------------------------------------------
# Internal: build or load one region
# ---------------------------------------------------------------------------


def _load_region(region: str) -> nx.DiGraph:
    """
    Load and cache the simplified DiGraph for a region.

    Load order:
      1. Return from memory if already loaded.
      2. Load from pickle if it exists and is newer than the GraphML.
      3. Build from GraphML, pickle the result, free the raw graph.

    Thread-safe: uses a per-region lock so concurrent requests for the
    same region only trigger one build.
    """
    canon = _canonical(region)

    if canon in _SIMPLE_GRAPHS:
        return _SIMPLE_GRAPHS[canon]

    with _REGION_LOCKS[canon]:
        # Re-check after acquiring lock — another thread may have built it
        if canon in _SIMPLE_GRAPHS:
            return _SIMPLE_GRAPHS[canon]

        config = GRAPH_FILES[canon]
        graphml_path = config["graphml"]
        pickle_path = config["pickle"]

        # --- Fast path: pickle exists and is newer than source GraphML ---
        if os.path.exists(pickle_path) and os.path.exists(graphml_path):
            graphml_mtime = os.path.getmtime(graphml_path)
            pickle_mtime = os.path.getmtime(pickle_path)

            if pickle_mtime > graphml_mtime:
                print(f"[CACHE] [{region}] Loading from pickle...")
                t = time.time()
                try:
                    with open(pickle_path, "rb") as f:
                        G = pickle.load(f)
                    print(
                        f"[CACHE] [{region}] Loaded from pickle: "
                        f"{len(G.nodes()):,} nodes ({time.time()-t:.1f}s)"
                    )
                    _SIMPLE_GRAPHS[canon] = G
                    return G
                except Exception as e:
                    print(f"[CACHE] [{region}] Pickle load failed ({e}) — rebuilding")
            else:
                print(f"[CACHE] [{region}] GraphML is newer than pickle — rebuilding")

        # --- Slow path: build from GraphML ---
        if not os.path.exists(graphml_path):
            raise FileNotFoundError(
                f"[CACHE] [{region}] GraphML not found at {graphml_path}. "
                f"Build the graph for this region first."
            )

        print(f"[CACHE] [{region}] Building simplified graph from GraphML...")
        t = time.time()

        G_raw = load_graph(region)
        G = as_simple_digraph(G_raw)

        print(
            f"[CACHE] [{region}] Simple graph ready: "
            f"{len(G.nodes()):,} nodes ({time.time()-t:.1f}s)"
        )

        # Pickle for next startup
        try:
            print(f"[CACHE] [{region}] Saving pickle to {pickle_path}...")
            t = time.time()
            with open(pickle_path, "wb") as f:
                pickle.dump(G, f, protocol=pickle.HIGHEST_PROTOCOL)
            print(f"[CACHE] [{region}] Pickle saved ({time.time()-t:.1f}s)")
        except Exception as e:
            print(f"[CACHE] [{region}] Warning: could not save pickle: {e}")

        # Free raw graph — saves ~1.5-2 GB per region
        print(f"[CACHE] [{region}] Freeing raw MultiDiGraph...")
        del G_raw
        gc.collect()
        print(f"[CACHE] [{region}] Raw graph freed.")

        _SIMPLE_GRAPHS[canon] = G
        return G


def _build_spatial_index(region: str):
    """Build and cache the KDTree for a region (requires scipy)."""
    if not _SCIPY_AVAILABLE:
        return

    canon = _canonical(region)
    if canon in _SPATIAL_INDEXES:
        return

    G = _load_region(canon)
    nodes = list(G.nodes())
    coords = np.array([[G.nodes[n]["y"], G.nodes[n]["x"]] for n in nodes])

    _SPATIAL_INDEXES[canon] = KDTree(coords)
    _NODE_LISTS[canon] = nodes
    print(f"[CACHE] [{canon}] Spatial index ready: {len(nodes):,} nodes")


# Public API — region-aware
def get_graph_for_region(lat: float, lon: float) -> nx.DiGraph:
    """
    Return the simplified DiGraph for the region containing (lat, lon).

    Args:
        lat: Latitude of the point of interest (user origin or destination)
        lon: Longitude

    Returns:
        Simplified DiGraph for the resolved region.
    """
    region = detect_region(lat, lon)
    return _load_region(region)


def nearest_node_for_region(lat: float, lon: float) -> int:
    """
    O(log n) nearest node lookup using the KDTree for the resolved region.
    Falls back to O(n) linear scan if scipy is unavailable.

    Args:
        lat: Latitude
        lon: Longitude

    Returns:
        Node ID of the nearest graph node.
    """
    region = detect_region(lat, lon)

    if _SCIPY_AVAILABLE:
        canon = _canonical(region)
        if canon not in _SPATIAL_INDEXES:
            _build_spatial_index(region)

        tree = _SPATIAL_INDEXES[canon]
        nodes = _NODE_LISTS[canon]
        _, idx = tree.query([lat, lon])
        return nodes[idx]
    else:
        G = _load_region(region)
        return nearest_node(G, lat, lon)


def nodes_in_radius(lat: float, lon: float, radius_m: float) -> list:
    """
    Return all graph node IDs within radius_m of (lat, lon).

    Uses the KDTree's query_ball_point for O(log n + k) performance
    instead of a full O(n) graph scan.  Falls back to brute force
    if scipy is unavailable.

    Args:
        lat:      Centre latitude
        lon:      Centre longitude
        radius_m: Search radius in metres

    Returns:
        List of (node_id, node_data_dict) tuples, matching the format
        of G.nodes(data=True) so callers can swap in directly.
    """
    region = detect_region(lat, lon)
    canon = _canonical(region)
    G = _load_region(canon)

    if _SCIPY_AVAILABLE:
        if canon not in _SPATIAL_INDEXES:
            _build_spatial_index(region)

        tree = _SPATIAL_INDEXES[canon]
        nodes = _NODE_LISTS[canon]

        # KDTree uses Euclidean distance on (lat, lon) coordinates.
        # Convert radius from metres to approximate degrees.
        radius_deg = radius_m / 111_320.0
        indices = tree.query_ball_point([lat, lon], radius_deg)
        return [(nodes[i], G.nodes[nodes[i]]) for i in indices]
    else:
        # Fallback: brute force
        from api.utils.graph import astar_heuristic

        results = []
        for n, d in G.nodes(data=True):
            y, x = d.get("y"), d.get("x")
            if y is None or x is None:
                continue
            h = astar_heuristic(n, nearest_node(G, lat, lon), G)
            if h <= radius_m:
                results.append((n, d))
        return results


def preload_region(region: str):
    """
    Explicitly load a region into memory and build its spatial index.
    Called at startup for DEFAULT_REGION so the first request is fast.
    """
    print(f"[CACHE] Preloading region: {region}")
    _load_region(region)
    _build_spatial_index(region)


def get_simple_graph() -> nx.DiGraph:
    return _load_region(DEFAULT_REGION)


def nearest_node_fast(lat: float, lon: float) -> int:
    return nearest_node_for_region(lat, lon)


def clear_cache(region: str = None):
    """
    Clear in-memory caches.

    Args:
        region: If given, clear only that region.
                If None, clear all regions.
    Does not delete pickle files.
    """
    global _SIMPLE_GRAPHS, _SPATIAL_INDEXES, _NODE_LISTS
    targets = [_canonical(region)] if region else list(_SIMPLE_GRAPHS.keys())
    for r in targets:
        _SIMPLE_GRAPHS.pop(r, None)
        _SPATIAL_INDEXES.pop(r, None)
        _NODE_LISTS.pop(r, None)
    gc.collect()
    print(f"[CACHE] Cleared: {targets}")


def invalidate_pickle(region: str):
    """
    Delete the pickle for a region so it is rebuilt from GraphML next start.
    """
    pickle_path = GRAPH_FILES[region]["pickle"]
    if os.path.exists(pickle_path):
        os.remove(pickle_path)
        print(f"[CACHE] Pickle invalidated: {pickle_path}")


def get_cache_stats() -> dict:
    """Return cache status for all regions — useful for monitoring."""
    stats = {}
    for region, config in GRAPH_FILES.items():
        canon = _canonical(region)
        if region != canon:
            continue
        stats[region] = {
            "loaded": canon in _SIMPLE_GRAPHS,
            "index_built": canon in _SPATIAL_INDEXES,
            "pickle_exists": os.path.exists(config["pickle"]),
            "graphml_exists": os.path.exists(config["graphml"]),
            "num_nodes": len(_SIMPLE_GRAPHS[canon].nodes())
            if canon in _SIMPLE_GRAPHS
            else 0,
            "num_edges": len(_SIMPLE_GRAPHS[canon].edges())
            if canon in _SIMPLE_GRAPHS
            else 0,
        }
    return stats
