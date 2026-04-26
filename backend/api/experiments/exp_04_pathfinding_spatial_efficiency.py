"""
Experiment 04 — Pathfinding and Spatial Efficiency
==================================================

Purpose
-------
Implements the Aim 4 evaluation suite for:

1. Bidirectional A* vs unidirectional A* benchmarking
2. KD-tree nearest-node lookup vs full linear scan
3. Indexed spatial query vs weaker / effectively unindexed baselines
4. End-to-end route generation latency by origin morphology
5. Cold vs Redis-cached response timings for spatial endpoints

Design notes
------------
- This file only adds experiments and does not modify production code.
- Benchmarks call the real application codepaths wherever possible.
- For node-expansion counts, local instrumented copies of the A* routines
  are used so we can report settled-node counts without patching app code.
- Redis-cache timing benchmarks monkey-patch the Overpass warm-up helper to
  a no-op so timings reflect local DB/query/cache behaviour rather than
  external provider latency.

Usage
-----
  docker compose -f docker-compose.dev.yml exec backend \
      python api/experiments/exp_04_pathfinding_spatial_efficiency.py

Output
------
  api/experiments/results/exp_04_pathfinding_spatial_efficiency.json
"""

from __future__ import annotations

import heapq
import json
import math
import os
import random
import statistics
import sys
import time
from contextlib import contextmanager
from pathlib import Path

# ── Django bootstrap ──────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BASE_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings")

import django

django.setup()

# ── Project imports ───────────────────────────────────────────────────────────
import networkx as nx
from django.contrib.gis.geos import LineString
from django.core.cache import cache
from django.db import connection, transaction
from django.test.client import RequestFactory

from api.utils.graph import (
    astar_heuristic,
    bidirectional_astar_path,
    haversine_m,
    nearest_node,
    path_coords_lonlat,
    path_length_m,
)
from api.utils.graph_cache import (
    _build_spatial_index,
    _load_region,
    get_graph_for_region,
    nearest_node_for_region,
    nodes_in_radius,
)
from api.views_suggest import generate_non_loop_routes
from pois.cache import (
    generate_corridor_key,
    generate_viewport_key,
)
from pois.models import tiles_for_radius
from pois import views as poi_views

# ── Output paths ──────────────────────────────────────────────────────────────

RESULTS_DIR = Path(__file__).parent / "results"
RESULTS_DIR.mkdir(exist_ok=True)
RESULT_PATH = RESULTS_DIR / "exp_04_pathfinding_spatial_efficiency.json"

# ── Shared configuration ──────────────────────────────────────────────────────

RNG = random.Random(42)

PATH_SAMPLES_PER_SCENARIO = 8
PATH_CANDIDATE_RADIUS_FACTOR = 1.35
PATH_MIN_FACTOR = 0.60
PATH_MAX_FACTOR = 1.40

NEAREST_POINTS_PER_SCENARIO = 5
NEAREST_JITTER_DEG = 0.0006  # ~40-70m

SPATIAL_QUERY_REPEATS = 5
SPATIAL_QUERY_BUFFER_M = 150.0
SPATIAL_QUERY_CATEGORIES = ["cafe", "restaurant", "bar"]

ROUTE_LATENCY_REPEATS = 3
ROUTE_LATENCY_K = 3

CACHE_BENCHMARK_RADIUS_M = 800.0
CACHE_BENCHMARK_CATEGORIES = ["cafe", "bar"]

PATH_SCENARIOS = [
    {
        "label": "mcr_city_centre",
        "class": "dense_city_centre",
        "lat": 53.4808,
        "lon": -2.2426,
        "region": "greater_manchester",
        "target_m": 2400,
    },
    {
        "label": "liverpool_city_centre",
        "class": "dense_city_centre",
        "lat": 53.4084,
        "lon": -2.9916,
        "region": "merseyside",
        "target_m": 2400,
    },
    {
        "label": "wavertree_suburban",
        "class": "suburban",
        "lat": 53.4050,
        "lon": -2.9310,
        "region": "merseyside",
        "target_m": 2400,
    },
    {
        "label": "didsbury_suburban",
        "class": "suburban",
        "lat": 53.4165,
        "lon": -2.2311,
        "region": "greater_manchester",
        "target_m": 2600,
    },
    {
        "label": "chester_centre",
        "class": "small_centre",
        "lat": 53.1905,
        "lon": -2.8910,
        "region": "cheshire",
        "target_m": 4200,
    },
]

ORIGIN_CLASS_SCENARIOS = [
    {
        "label": "dense_mcr_centre",
        "class": "dense_city_centre",
        "candidates": [
            {
                "name": "mcr_city_centre",
                "lat": 53.4808,
                "lon": -2.2426,
                "region": "greater_manchester",
                "target_m": 2400,
            },
            {
                "name": "liverpool_city_centre",
                "lat": 53.4084,
                "lon": -2.9916,
                "region": "merseyside",
                "target_m": 2400,
            },
        ],
    },
    {
        "label": "suburban_wavertree",
        "class": "suburban",
        "candidates": [
            {
                "name": "wavertree",
                "lat": 53.4050,
                "lon": -2.9310,
                "region": "merseyside",
                "target_m": 2400,
            },
            {
                "name": "didsbury",
                "lat": 53.4165,
                "lon": -2.2311,
                "region": "greater_manchester",
                "target_m": 2600,
            },
        ],
    },
    {
        "label": "sparse_semi_rural_cheshire",
        "class": "sparse_semi_rural",
        "candidates": [
            {
                "name": "delamere_forest",
                "lat": 53.2285,
                "lon": -2.6663,
                "region": "cheshire",
                "target_m": 3600,
                "min_local_nodes_500m": 5,
            },
            {
                "name": "northwich_edge",
                "lat": 53.2594,
                "lon": -2.5232,
                "region": "cheshire",
                "target_m": 3600,
                "min_local_nodes_500m": 5,
            },
            {
                "name": "chester_outer",
                "lat": 53.1770,
                "lon": -2.8110,
                "region": "cheshire",
                "target_m": 3200,
                "min_local_nodes_500m": 5,
            },
        ],
    },
]

# ── Generic helpers ───────────────────────────────────────────────────────────


def _json_safe(value):
    if value is None or isinstance(value, (str, int, float, bool)):
        return value

    if isinstance(value, Path):
        return str(value)

    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}

    if isinstance(value, (list, tuple, set)):
        return [_json_safe(v) for v in value]

    if hasattr(value, "item"):
        try:
            return _json_safe(value.item())
        except Exception:
            pass

    return str(value)


def _round_or_none(value, digits=2):
    return round(value, digits) if value is not None else None


def _mean_or_none(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def _median_or_none(values):
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


def _safe_ratio(num, den):
    return num / den if den else None


def _percent_change(old, new):
    if not old:
        return None
    return (new - old) / old


def _summarise_numeric(values):
    values = [v for v in values if v is not None]
    if not values:
        return {
            "count": 0,
            "mean": None,
            "median": None,
            "min": None,
            "max": None,
            "stdev": None,
        }
    return {
        "count": len(values),
        "mean": _round_or_none(sum(values) / len(values), 3),
        "median": _round_or_none(statistics.median(values), 3),
        "min": _round_or_none(min(values), 3),
        "max": _round_or_none(max(values), 3),
        "stdev": _round_or_none(statistics.pstdev(values), 3)
        if len(values) > 1
        else 0.0,
    }


def _extract_plan_summary(plan_node):
    node_types = []

    def walk(node):
        node_types.append(node.get("Node Type"))
        for child in node.get("Plans", []):
            walk(child)

    walk(plan_node)

    return {
        "top_node": plan_node.get("Node Type"),
        "node_types": node_types,
        "actual_rows": plan_node.get("Actual Rows"),
        "plan_rows": plan_node.get("Plan Rows"),
    }


def _run_explain(sql, params, disable_indexes=False):
    with transaction.atomic():
        with connection.cursor() as cur:
            if disable_indexes:
                cur.execute("SET LOCAL enable_indexscan = off")
                cur.execute("SET LOCAL enable_bitmapscan = off")
                cur.execute("SET LOCAL enable_indexonlyscan = off")
            cur.execute(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {sql}", params)
            explain = cur.fetchone()[0][0]
    return {
        "planning_time_ms": explain.get("Planning Time"),
        "execution_time_ms": explain.get("Execution Time"),
        "plan": _extract_plan_summary(explain.get("Plan", {})),
    }


@contextmanager
def _disable_poi_warmup():
    original = poi_views._ensure_bbox_cached
    poi_views._ensure_bbox_cached = lambda *args, **kwargs: None
    try:
        yield
    finally:
        poi_views._ensure_bbox_cached = original


# ── Graph loading / sampling helpers ──────────────────────────────────────────


def _load_all_graphs():
    graphs = {}
    for region in ["cheshire", "greater_manchester", "merseyside"]:
        print(f"Loading graph: {region}")
        G = _load_region(region)
        _build_spatial_index(region)
        graphs[region] = G
        print(f"  {len(G.nodes()):,} nodes, {len(G.edges()):,} edges")
    return graphs


def _sample_destination_nodes(G, lat, lon, start_node, target_m, sample_size):
    raw_candidates = nodes_in_radius(lat, lon, target_m * PATH_CANDIDATE_RADIUS_FACTOR)
    filtered = []
    for node_id, _data in raw_candidates:
        if node_id == start_node:
            continue
        h = astar_heuristic(start_node, node_id, G)
        if h < target_m * PATH_MIN_FACTOR or h > target_m * PATH_MAX_FACTOR:
            continue
        filtered.append((abs(h - target_m), h, node_id))

    filtered.sort(key=lambda item: item[0])
    if not filtered:
        return []

    head = [node for _, _, node in filtered[: sample_size * 3]]
    if len(head) <= sample_size:
        return head

    chosen = []
    pool = list(head)
    while pool and len(chosen) < sample_size:
        idx = RNG.randrange(len(pool))
        chosen.append(pool.pop(idx))
    return chosen


def _resolve_origin_scenario(scenario):
    for candidate in scenario["candidates"]:
        try:
            start_node = nearest_node_for_region(candidate["lat"], candidate["lon"])
            local_nodes = nodes_in_radius(candidate["lat"], candidate["lon"], 500)
            if len(local_nodes) < candidate.get("min_local_nodes_500m", 25):
                continue
            return {
                **candidate,
                "start_node": start_node,
                "local_nodes_500m": len(local_nodes),
            }
        except Exception:
            continue
    return None


# ── Instrumented pathfinding copies (for expansion counts only) ──────────────


def _edge_cost(G, u, v, weight):
    if G.has_edge(u, v):
        return float(G[u][v].get(weight, float("inf")))
    return float("inf")


def _reconstruct_path(parent, node):
    out = []
    while node is not None:
        out.append(node)
        node = parent[node]
    out.reverse()
    return out


def _unidirectional_astar_with_stats(G, source, target, heuristic=None, weight="length"):
    if source not in G or target not in G:
        raise nx.NodeNotFound
    if source == target:
        return {
            "path": [source],
            "expansions": 0,
            "pushes": 1,
            "closed_size": 0,
        }

    if heuristic is None:
        heuristic = lambda u, v: astar_heuristic(u, v, G)

    g_score = {source: 0.0}
    parent = {source: None}
    closed = set()
    pushes = 1
    expansions = 0
    counter = 0
    heap = [(heuristic(source, target), counter, source)]

    while heap:
        _f, _counter, node = heapq.heappop(heap)
        if node in closed:
            continue
        if node == target:
            return {
                "path": _reconstruct_path(parent, node),
                "expansions": expansions,
                "pushes": pushes,
                "closed_size": len(closed),
            }
        closed.add(node)
        expansions += 1

        for nbr in G.successors(node):
            if nbr in closed:
                continue
            edge_w = _edge_cost(G, node, nbr, weight)
            if edge_w == float("inf"):
                continue
            tentative_g = g_score[node] + edge_w
            if tentative_g < g_score.get(nbr, float("inf")):
                g_score[nbr] = tentative_g
                parent[nbr] = node
                counter += 1
                pushes += 1
                heapq.heappush(
                    heap,
                    (tentative_g + heuristic(nbr, target), counter, nbr),
                )

    raise nx.NetworkXNoPath(f"No path between {source} and {target}")


def _bidirectional_astar_with_stats(
    G, source, target, heuristic=None, weight="length"
):
    if source not in G or target not in G:
        raise nx.NodeNotFound
    if source == target:
        return {
            "path": [source],
            "expansions_total": 0,
            "expansions_forward": 0,
            "expansions_backward": 0,
            "pushes_total": 2,
            "closed_total": 0,
        }

    if heuristic is None:
        heuristic = lambda u, v: astar_heuristic(u, v, G)

    counter = 0
    g_fwd = {source: 0.0}
    parent_fwd = {source: None}
    closed_fwd = set()
    open_fwd = [(heuristic(source, target), counter, source)]

    counter += 1
    g_bwd = {target: 0.0}
    parent_bwd = {target: None}
    closed_bwd = set()
    open_bwd = [(heuristic(target, source), counter, target)]

    best_cost = float("inf")
    best_meeting = None
    pushes = 2
    exp_fwd = 0
    exp_bwd = 0

    def reconstruct(meeting_node):
        fwd = []
        node = meeting_node
        while node is not None:
            fwd.append(node)
            node = parent_fwd[node]
        fwd.reverse()

        bwd = []
        node = parent_bwd[meeting_node]
        while node is not None:
            bwd.append(node)
            node = parent_bwd[node]
        return fwd + bwd

    while open_fwd or open_bwd:
        if best_meeting is not None:
            f_min_fwd = open_fwd[0][0] if open_fwd else float("inf")
            f_min_bwd = open_bwd[0][0] if open_bwd else float("inf")
            if best_cost <= f_min_fwd + f_min_bwd:
                return {
                    "path": reconstruct(best_meeting),
                    "expansions_total": exp_fwd + exp_bwd,
                    "expansions_forward": exp_fwd,
                    "expansions_backward": exp_bwd,
                    "pushes_total": pushes,
                    "closed_total": len(closed_fwd) + len(closed_bwd),
                }

        expand_forward = open_fwd and (not open_bwd or open_fwd[0][0] <= open_bwd[0][0])

        if expand_forward:
            _f, _counter, node = heapq.heappop(open_fwd)
            if node in closed_fwd:
                continue
            closed_fwd.add(node)
            exp_fwd += 1

            for nbr in G.successors(node):
                if nbr in closed_fwd:
                    continue
                edge_w = _edge_cost(G, node, nbr, weight)
                if edge_w == float("inf"):
                    continue
                tentative_g = g_fwd[node] + edge_w
                if tentative_g < g_fwd.get(nbr, float("inf")):
                    g_fwd[nbr] = tentative_g
                    parent_fwd[nbr] = node
                    counter += 1
                    pushes += 1
                    heapq.heappush(
                        open_fwd,
                        (tentative_g + heuristic(nbr, target), counter, nbr),
                    )
                    if nbr in g_bwd:
                        cost = tentative_g + g_bwd[nbr]
                        if cost < best_cost:
                            best_cost = cost
                            best_meeting = nbr

        else:
            _f, _counter, node = heapq.heappop(open_bwd)
            if node in closed_bwd:
                continue
            closed_bwd.add(node)
            exp_bwd += 1

            for nbr in G.predecessors(node):
                if nbr in closed_bwd:
                    continue
                edge_w = _edge_cost(G, nbr, node, weight)
                if edge_w == float("inf"):
                    continue
                tentative_g = g_bwd[node] + edge_w
                if tentative_g < g_bwd.get(nbr, float("inf")):
                    g_bwd[nbr] = tentative_g
                    parent_bwd[nbr] = node
                    counter += 1
                    pushes += 1
                    heapq.heappush(
                        open_bwd,
                        (tentative_g + heuristic(nbr, source), counter, nbr),
                    )
                    if nbr in g_fwd:
                        cost = tentative_g + g_fwd[nbr]
                        if cost < best_cost:
                            best_cost = cost
                            best_meeting = nbr

    if best_meeting is not None:
        return {
            "path": reconstruct(best_meeting),
            "expansions_total": exp_fwd + exp_bwd,
            "expansions_forward": exp_fwd,
            "expansions_backward": exp_bwd,
            "pushes_total": pushes,
            "closed_total": len(closed_fwd) + len(closed_bwd),
        }

    raise nx.NetworkXNoPath(f"No path between {source} and {target}")


# ── Experiment 1: bidirectional vs unidirectional A* ─────────────────────────


def run_pathfinding_benchmark():
    print("\n[1/5] Benchmarking bidirectional A* vs unidirectional A*")
    pair_rows = []
    scenario_rows = []

    for scenario in PATH_SCENARIOS:
        lat = scenario["lat"]
        lon = scenario["lon"]
        target_m = scenario["target_m"]
        G = get_graph_for_region(lat, lon)
        start = nearest_node_for_region(lat, lon)

        destination_nodes = _sample_destination_nodes(
            G, lat, lon, start, target_m, PATH_SAMPLES_PER_SCENARIO
        )
        if not destination_nodes:
            scenario_rows.append(
                {
                    **scenario,
                    "sampled_pairs": 0,
                    "error": "No candidate destination nodes found",
                }
            )
            continue

        scenario_pair_rows = []
        for idx, end in enumerate(destination_nodes, start=1):
            record = {
                "scenario": scenario["label"],
                "pair_index": idx,
                "source": start,
                "target": end,
            }

            try:
                t0 = time.perf_counter()
                uni_path = nx.astar_path(
                    G,
                    start,
                    end,
                    heuristic=lambda u, v: astar_heuristic(u, v, G),
                    weight="length",
                )
                uni_ms = (time.perf_counter() - t0) * 1000.0

                t0 = time.perf_counter()
                bi_path = bidirectional_astar_path(
                    G,
                    start,
                    end,
                    heuristic=lambda u, v: astar_heuristic(u, v, G),
                    weight="length",
                )
                bi_ms = (time.perf_counter() - t0) * 1000.0

                uni_stats = _unidirectional_astar_with_stats(
                    G,
                    start,
                    end,
                    heuristic=lambda u, v: astar_heuristic(u, v, G),
                    weight="length",
                )
                bi_stats = _bidirectional_astar_with_stats(
                    G,
                    start,
                    end,
                    heuristic=lambda u, v: astar_heuristic(u, v, G),
                    weight="length",
                )

                uni_len = path_length_m(G, uni_path)
                bi_len = path_length_m(G, bi_path)
                straight_line_m = astar_heuristic(start, end, G)

                record.update(
                    {
                        "straight_line_m": _round_or_none(straight_line_m, 1),
                        "path_length_m": _round_or_none(uni_len, 1),
                        "length_match_m": _round_or_none(abs(uni_len - bi_len), 6),
                        "unidirectional_ms": _round_or_none(uni_ms, 3),
                        "bidirectional_ms": _round_or_none(bi_ms, 3),
                        "time_speedup_ratio": _round_or_none(_safe_ratio(uni_ms, bi_ms), 3),
                        "unidirectional_expansions": uni_stats["expansions"],
                        "bidirectional_expansions": bi_stats["expansions_total"],
                        "expansion_reduction_ratio": _round_or_none(
                            _safe_ratio(
                                uni_stats["expansions"] - bi_stats["expansions_total"],
                                uni_stats["expansions"],
                            ),
                            4,
                        ),
                        "path_match": uni_path == bi_path,
                    }
                )
            except Exception as exc:
                record["error"] = str(exc)

            pair_rows.append(record)
            scenario_pair_rows.append(record)

        valid = [r for r in scenario_pair_rows if "error" not in r]
        scenario_rows.append(
            {
                **scenario,
                "sampled_pairs": len(scenario_pair_rows),
                "successful_pairs": len(valid),
                "median_unidirectional_ms": _round_or_none(
                    _median_or_none([r["unidirectional_ms"] for r in valid]), 3
                ),
                "median_bidirectional_ms": _round_or_none(
                    _median_or_none([r["bidirectional_ms"] for r in valid]), 3
                ),
                "median_time_speedup_ratio": _round_or_none(
                    _median_or_none([r["time_speedup_ratio"] for r in valid]), 3
                ),
                "median_unidirectional_expansions": _round_or_none(
                    _median_or_none([r["unidirectional_expansions"] for r in valid]), 1
                ),
                "median_bidirectional_expansions": _round_or_none(
                    _median_or_none([r["bidirectional_expansions"] for r in valid]), 1
                ),
                "median_expansion_reduction_ratio": _round_or_none(
                    _median_or_none([r["expansion_reduction_ratio"] for r in valid]),
                    4,
                ),
                "path_length_median_m": _round_or_none(
                    _median_or_none([r["path_length_m"] for r in valid]), 1
                ),
            }
        )

    valid_all = [r for r in pair_rows if "error" not in r]
    overall = {
        "pairs_attempted": len(pair_rows),
        "pairs_successful": len(valid_all),
        "median_unidirectional_ms": _round_or_none(
            _median_or_none([r["unidirectional_ms"] for r in valid_all]), 3
        ),
        "median_bidirectional_ms": _round_or_none(
            _median_or_none([r["bidirectional_ms"] for r in valid_all]), 3
        ),
        "median_time_speedup_ratio": _round_or_none(
            _median_or_none([r["time_speedup_ratio"] for r in valid_all]), 3
        ),
        "mean_time_speedup_ratio": _round_or_none(
            _mean_or_none([r["time_speedup_ratio"] for r in valid_all]), 3
        ),
        "median_unidirectional_expansions": _round_or_none(
            _median_or_none([r["unidirectional_expansions"] for r in valid_all]), 1
        ),
        "median_bidirectional_expansions": _round_or_none(
            _median_or_none([r["bidirectional_expansions"] for r in valid_all]), 1
        ),
        "median_expansion_reduction_ratio": _round_or_none(
            _median_or_none([r["expansion_reduction_ratio"] for r in valid_all]), 4
        ),
        "length_mismatch_pairs": sum(
            1 for r in valid_all if (r.get("length_match_m") or 0.0) > 0.001
        ),
    }

    print(
        f"  Completed {overall['pairs_successful']}/{overall['pairs_attempted']} "
        f"path pairs"
    )

    return {
        "overall": overall,
        "by_scenario": scenario_rows,
        "pairs": pair_rows,
    }


# ── Experiment 2: KD-tree vs linear nearest-node lookup ──────────────────────


def _make_lookup_points(scenario):
    G = get_graph_for_region(scenario["lat"], scenario["lon"])
    nearby = nodes_in_radius(scenario["lat"], scenario["lon"], 900)
    nearby_ids = [node_id for node_id, _data in nearby]
    if not nearby_ids:
        return []

    if len(nearby_ids) <= NEAREST_POINTS_PER_SCENARIO:
        chosen = nearby_ids
    else:
        chosen = RNG.sample(nearby_ids, NEAREST_POINTS_PER_SCENARIO)

    points = []
    for node_id in chosen:
        y = G.nodes[node_id]["y"]
        x = G.nodes[node_id]["x"]
        points.append(
            {
                "source_node": node_id,
                "lat": y + RNG.uniform(-NEAREST_JITTER_DEG, NEAREST_JITTER_DEG),
                "lon": x + RNG.uniform(-NEAREST_JITTER_DEG, NEAREST_JITTER_DEG),
            }
        )
    return points


def run_nearest_node_benchmark():
    print("\n[2/5] Benchmarking KD-tree vs linear nearest-node lookup")
    rows = []
    scenario_rows = []

    for scenario in PATH_SCENARIOS:
        lookup_points = _make_lookup_points(scenario)
        local_rows = []

        for idx, point in enumerate(lookup_points, start=1):
            lat = point["lat"]
            lon = point["lon"]
            G = get_graph_for_region(lat, lon)

            t0 = time.perf_counter()
            linear_node = nearest_node(G, lat, lon)
            linear_ms = (time.perf_counter() - t0) * 1000.0

            t0 = time.perf_counter()
            kd_node = nearest_node_for_region(lat, lon)
            kd_ms = (time.perf_counter() - t0) * 1000.0

            linear_dist = haversine_m(lat, lon, G.nodes[linear_node]["y"], G.nodes[linear_node]["x"])
            kd_dist = haversine_m(lat, lon, G.nodes[kd_node]["y"], G.nodes[kd_node]["x"])

            record = {
                "scenario": scenario["label"],
                "point_index": idx,
                "query_lat": _round_or_none(lat, 6),
                "query_lon": _round_or_none(lon, 6),
                "linear_ms": _round_or_none(linear_ms, 3),
                "kd_tree_ms": _round_or_none(kd_ms, 3),
                "speedup_ratio": _round_or_none(_safe_ratio(linear_ms, kd_ms), 3),
                "same_node": linear_node == kd_node,
                "linear_distance_m": _round_or_none(linear_dist, 3),
                "kd_distance_m": _round_or_none(kd_dist, 3),
                "distance_gap_m": _round_or_none(abs(linear_dist - kd_dist), 6),
            }
            rows.append(record)
            local_rows.append(record)

        scenario_rows.append(
            {
                "scenario": scenario["label"],
                "class": scenario["class"],
                "points": len(local_rows),
                "median_linear_ms": _round_or_none(
                    _median_or_none([r["linear_ms"] for r in local_rows]), 3
                ),
                "median_kd_tree_ms": _round_or_none(
                    _median_or_none([r["kd_tree_ms"] for r in local_rows]), 3
                ),
                "median_speedup_ratio": _round_or_none(
                    _median_or_none([r["speedup_ratio"] for r in local_rows]), 3
                ),
                "same_node_rate": _round_or_none(
                    _safe_ratio(sum(1 for r in local_rows if r["same_node"]), len(local_rows)),
                    4,
                ),
                "max_distance_gap_m": _round_or_none(
                    max((r["distance_gap_m"] for r in local_rows), default=0.0),
                    6,
                ),
            }
        )

    overall = {
        "points": len(rows),
        "median_linear_ms": _round_or_none(
            _median_or_none([r["linear_ms"] for r in rows]), 3
        ),
        "median_kd_tree_ms": _round_or_none(
            _median_or_none([r["kd_tree_ms"] for r in rows]), 3
        ),
        "median_speedup_ratio": _round_or_none(
            _median_or_none([r["speedup_ratio"] for r in rows]), 3
        ),
        "same_node_rate": _round_or_none(
            _safe_ratio(sum(1 for r in rows if r["same_node"]), len(rows)), 4
        ),
        "max_distance_gap_m": _round_or_none(
            max((r["distance_gap_m"] for r in rows), default=0.0), 6
        ),
    }

    print(f"  Completed {overall['points']} nearest-node comparisons")

    return {
        "overall": overall,
        "by_scenario": scenario_rows,
        "points": rows,
    }


# ── Experiment 3: spatial query efficiency ───────────────────────────────────


SPATIAL_SQL_INDEXED = """
SELECT id,
       ST_Distance(geom::geography, ST_GeogFromText(%s)) AS dist_m,
       ST_LineLocatePoint(ST_GeomFromText(%s, 4326), geom::geometry) AS frac
FROM pois_poi
WHERE tile_id = ANY(%s)
  AND category = ANY(%s)
  AND fresh_until >= NOW()
  AND ST_DWithin(geom::geography, ST_GeogFromText(%s), %s)
ORDER BY dist_m ASC
LIMIT 500
"""

SPATIAL_SQL_NO_TILE = """
SELECT id,
       ST_Distance(geom::geography, ST_GeogFromText(%s)) AS dist_m,
       ST_LineLocatePoint(ST_GeomFromText(%s, 4326), geom::geometry) AS frac
FROM pois_poi
WHERE category = ANY(%s)
  AND fresh_until >= NOW()
  AND ST_DWithin(geom::geography, ST_GeogFromText(%s), %s)
ORDER BY dist_m ASC
LIMIT 500
"""


def _make_query_route(scenario):
    G = get_graph_for_region(scenario["lat"], scenario["lon"])
    start = nearest_node_for_region(scenario["lat"], scenario["lon"])
    candidates = _sample_destination_nodes(
        G, scenario["lat"], scenario["lon"], start, scenario["target_m"], 1
    )
    if not candidates:
        return None

    path = bidirectional_astar_path(
        G,
        start,
        candidates[0],
        heuristic=lambda u, v: astar_heuristic(u, v, G),
        weight="length",
    )
    coords = path_coords_lonlat(G, path)
    if len(coords) < 2:
        return None
    return {
        "line": LineString(coords, srid=4326),
        "path_length_m": path_length_m(G, path),
        "coordinates": coords,
    }


def _query_tiles_for_line(ls, buffer_m):
    minx, miny, maxx, maxy = ls.extent
    mid_lat = (miny + maxy) / 2.0
    centre_lon = (minx + maxx) / 2.0
    radius_m = (
        max(
            (maxy - miny) * 111_320.0 / 2.0,
            (maxx - minx) * 111_320.0 * math.cos(math.radians(mid_lat)) / 2.0,
        )
        + buffer_m
    )
    return tiles_for_radius(mid_lat, centre_lon, radius_m)


def _timed_sql_fetch(sql, params, disable_indexes=False):
    elapsed_ms = []
    row_counts = []
    for _ in range(SPATIAL_QUERY_REPEATS):
        with transaction.atomic():
            with connection.cursor() as cur:
                if disable_indexes:
                    cur.execute("SET LOCAL enable_indexscan = off")
                    cur.execute("SET LOCAL enable_bitmapscan = off")
                    cur.execute("SET LOCAL enable_indexonlyscan = off")
                t0 = time.perf_counter()
                cur.execute(sql, params)
                rows = cur.fetchall()
                elapsed_ms.append((time.perf_counter() - t0) * 1000.0)
                row_counts.append(len(rows))
    return {
        "timings_ms": [_round_or_none(v, 3) for v in elapsed_ms],
        "median_ms": _round_or_none(_median_or_none(elapsed_ms), 3),
        "mean_ms": _round_or_none(_mean_or_none(elapsed_ms), 3),
        "rows_returned": int(_median_or_none(row_counts) or 0),
    }


def run_spatial_query_benchmark():
    print("\n[3/5] Benchmarking indexed spatial queries")
    scenario_rows = []

    for scenario in PATH_SCENARIOS[:4]:
        route = _make_query_route(scenario)
        if route is None:
            scenario_rows.append(
                {
                    "scenario": scenario["label"],
                    "error": "Could not build benchmark route",
                }
            )
            continue

        ls = route["line"]
        wkt = ls.wkt
        tiles = _query_tiles_for_line(ls, SPATIAL_QUERY_BUFFER_M)

        indexed_params = [wkt, wkt, tiles, SPATIAL_QUERY_CATEGORIES, wkt, SPATIAL_QUERY_BUFFER_M]
        no_tile_params = [wkt, wkt, SPATIAL_QUERY_CATEGORIES, wkt, SPATIAL_QUERY_BUFFER_M]

        indexed = _timed_sql_fetch(SPATIAL_SQL_INDEXED, indexed_params, disable_indexes=False)
        no_tile = _timed_sql_fetch(SPATIAL_SQL_NO_TILE, no_tile_params, disable_indexes=False)
        forced_seq = _timed_sql_fetch(SPATIAL_SQL_NO_TILE, no_tile_params, disable_indexes=True)

        indexed_explain = _run_explain(SPATIAL_SQL_INDEXED, indexed_params, disable_indexes=False)
        no_tile_explain = _run_explain(SPATIAL_SQL_NO_TILE, no_tile_params, disable_indexes=False)
        forced_seq_explain = _run_explain(SPATIAL_SQL_NO_TILE, no_tile_params, disable_indexes=True)

        scenario_rows.append(
            {
                "scenario": scenario["label"],
                "class": scenario["class"],
                "route_length_m": _round_or_none(route["path_length_m"], 1),
                "buffer_m": SPATIAL_QUERY_BUFFER_M,
                "tile_count": len(tiles),
                "indexed_hot_path": {
                    **indexed,
                    "speedup_vs_no_tile": _round_or_none(
                        _safe_ratio(no_tile["median_ms"], indexed["median_ms"]), 3
                    ),
                    "speedup_vs_forced_seqscan": _round_or_none(
                        _safe_ratio(forced_seq["median_ms"], indexed["median_ms"]), 3
                    ),
                    "explain": indexed_explain,
                },
                "spatial_only_baseline": {
                    **no_tile,
                    "slowdown_vs_indexed": _round_or_none(
                        _safe_ratio(no_tile["median_ms"], indexed["median_ms"]), 3
                    ),
                    "explain": no_tile_explain,
                },
                "forced_seqscan_baseline": {
                    **forced_seq,
                    "slowdown_vs_indexed": _round_or_none(
                        _safe_ratio(forced_seq["median_ms"], indexed["median_ms"]), 3
                    ),
                    "explain": forced_seq_explain,
                },
            }
        )

    indexed_medians = [
        row["indexed_hot_path"]["median_ms"]
        for row in scenario_rows
        if "indexed_hot_path" in row
    ]
    no_tile_medians = [
        row["spatial_only_baseline"]["median_ms"]
        for row in scenario_rows
        if "spatial_only_baseline" in row
    ]
    forced_seq_medians = [
        row["forced_seqscan_baseline"]["median_ms"]
        for row in scenario_rows
        if "forced_seqscan_baseline" in row
    ]

    overall = {
        "scenarios": len(scenario_rows),
        "median_indexed_hot_path_ms": _round_or_none(_median_or_none(indexed_medians), 3),
        "median_spatial_only_ms": _round_or_none(_median_or_none(no_tile_medians), 3),
        "median_forced_seqscan_ms": _round_or_none(
            _median_or_none(forced_seq_medians), 3
        ),
        "median_speedup_indexed_vs_spatial_only": _round_or_none(
            _median_or_none(
                [
                    _safe_ratio(no_tile, indexed)
                    for indexed, no_tile in zip(indexed_medians, no_tile_medians)
                    if indexed and no_tile
                ]
            ),
            3,
        ),
        "median_speedup_indexed_vs_forced_seqscan": _round_or_none(
            _median_or_none(
                [
                    _safe_ratio(seq, indexed)
                    for indexed, seq in zip(indexed_medians, forced_seq_medians)
                    if indexed and seq
                ]
            ),
            3,
        ),
    }

    print(f"  Spatial query benchmark complete across {overall['scenarios']} scenarios")

    return {
        "overall": overall,
        "by_scenario": scenario_rows,
    }


# ── Experiment 4: latency by origin morphology ────────────────────────────────


def _route_detour_factor(route_feature):
    coords = route_feature["geometry"]["coordinates"]
    if len(coords) < 2:
        return None
    start_lon, start_lat = coords[0]
    end_lon, end_lat = coords[-1]
    straight_line = haversine_m(start_lat, start_lon, end_lat, end_lon)
    total_length = route_feature["properties"].get("total_length_m")
    if not straight_line or not total_length:
        return None
    return total_length / straight_line


def run_origin_latency_benchmark():
    print("\n[4/5] Benchmarking route-generation latency by origin class")
    origin_rows = []
    grouped = {}

    for scenario in ORIGIN_CLASS_SCENARIOS:
        resolved = _resolve_origin_scenario(scenario)
        if resolved is None:
            origin_rows.append(
                {
                    "scenario": scenario["label"],
                    "class": scenario["class"],
                    "error": "No viable origin candidate resolved",
                }
            )
            continue

        lat = resolved["lat"]
        lon = resolved["lon"]
        G = get_graph_for_region(lat, lon)
        start = resolved["start_node"]
        target_m = resolved["target_m"]

        timing_ms = []
        returned_counts = []
        detour_factors = []

        for _ in range(ROUTE_LATENCY_REPEATS):
            t0_wall = time.perf_counter()
            routes = generate_non_loop_routes(
                G,
                start,
                target_m,
                ROUTE_LATENCY_K,
                near_kind=None,
                radius_m=400.0,
                t0=time.time(),
                seen_poi_ids=None,
            )
            timing_ms.append((time.perf_counter() - t0_wall) * 1000.0)
            returned_counts.append(len(routes))
            detour_factors.extend(
                df for df in (_route_detour_factor(route) for route in routes) if df is not None
            )

        row = {
            "scenario": scenario["label"],
            "class": scenario["class"],
            "resolved_origin": resolved["name"],
            "region": resolved["region"],
            "target_m": target_m,
            "local_nodes_500m": resolved["local_nodes_500m"],
            "route_generation_ms": _summarise_numeric(timing_ms),
            "returned_routes": _summarise_numeric(returned_counts),
            "detour_factor": _summarise_numeric(detour_factors),
        }
        origin_rows.append(row)
        grouped.setdefault(scenario["class"], []).append(row)

    class_summary = []
    for cls, rows in grouped.items():
        class_summary.append(
            {
                "class": cls,
                "scenarios": len(rows),
                "median_route_generation_ms": _round_or_none(
                    _median_or_none(
                        [r["route_generation_ms"]["median"] for r in rows]
                    ),
                    3,
                ),
                "median_local_nodes_500m": _round_or_none(
                    _median_or_none([r["local_nodes_500m"] for r in rows]),
                    1,
                ),
                "median_returned_routes": _round_or_none(
                    _median_or_none([r["returned_routes"]["median"] for r in rows]),
                    2,
                ),
                "median_detour_factor": _round_or_none(
                    _median_or_none([r["detour_factor"]["median"] for r in rows]),
                    3,
                ),
            }
        )

    print(f"  Origin-latency benchmark complete across {len(origin_rows)} classes/scenarios")

    return {
        "by_scenario": origin_rows,
        "by_class": class_summary,
    }


# ── Experiment 5: cold vs Redis-cached timings ───────────────────────────────


def _json_response_payload(response):
    return json.loads(response.content.decode("utf-8"))


def _build_cache_route_payload():
    base = PATH_SCENARIOS[0]
    route = _make_query_route(base)
    if route is None:
        return None
    return {
        "line": {"type": "LineString", "coordinates": route["coordinates"]},
        "buffer_m": SPATIAL_QUERY_BUFFER_M,
        "cats": SPATIAL_QUERY_CATEGORIES,
        "max_per_km": 30,
    }


def run_cache_benchmark():
    print("\n[5/5] Benchmarking cold vs Redis-cached spatial responses")
    rf = RequestFactory()
    rows = []

    with _disable_poi_warmup():
        for scenario in PATH_SCENARIOS[:3]:
            lat = scenario["lat"]
            lon = scenario["lon"]
            viewport_key = generate_viewport_key(
                lat, lon, CACHE_BENCHMARK_RADIUS_M, CACHE_BENCHMARK_CATEGORIES
            )
            cache.delete(viewport_key)

            t0 = time.perf_counter()
            cold_response = poi_views.near(
                rf.get(
                    "/pois/near",
                    {
                        "lat": lat,
                        "lon": lon,
                        "radius_m": CACHE_BENCHMARK_RADIUS_M,
                        "cats": ",".join(CACHE_BENCHMARK_CATEGORIES),
                        "limit": 30,
                    },
                )
            )
            cold_ms = (time.perf_counter() - t0) * 1000.0

            t0 = time.perf_counter()
            warm_response = poi_views.near(
                rf.get(
                    "/pois/near",
                    {
                        "lat": lat,
                        "lon": lon,
                        "radius_m": CACHE_BENCHMARK_RADIUS_M,
                        "cats": ",".join(CACHE_BENCHMARK_CATEGORIES),
                        "limit": 30,
                    },
                )
            )
            warm_ms = (time.perf_counter() - t0) * 1000.0

            cold_payload = _json_response_payload(cold_response)
            warm_payload = _json_response_payload(warm_response)

            rows.append(
                {
                    "endpoint": "pois.near",
                    "scenario": scenario["label"],
                    "class": scenario["class"],
                    "cold_ms": _round_or_none(cold_ms, 3),
                    "warm_ms": _round_or_none(warm_ms, 3),
                    "speedup_ratio": _round_or_none(_safe_ratio(cold_ms, warm_ms), 3),
                    "features_returned": len(cold_payload.get("features", [])),
                    "cached_payload_equal": cold_payload == warm_payload,
                }
            )

        corridor_payload = _build_cache_route_payload()
        if corridor_payload is not None:
            corridor_key = generate_corridor_key(
                corridor_payload["line"]["coordinates"],
                corridor_payload["buffer_m"],
                corridor_payload["cats"],
            )
            cache.delete(corridor_key)

            t0 = time.perf_counter()
            cold_response = poi_views.along_route(
                rf.post(
                    "/pois/along-route",
                    data=json.dumps(corridor_payload),
                    content_type="application/json",
                )
            )
            cold_ms = (time.perf_counter() - t0) * 1000.0

            t0 = time.perf_counter()
            warm_response = poi_views.along_route(
                rf.post(
                    "/pois/along-route",
                    data=json.dumps(corridor_payload),
                    content_type="application/json",
                )
            )
            warm_ms = (time.perf_counter() - t0) * 1000.0

            cold_payload = _json_response_payload(cold_response)
            warm_payload = _json_response_payload(warm_response)

            rows.append(
                {
                    "endpoint": "pois.along_route",
                    "scenario": "mcr_city_centre_generated_line",
                    "class": "corridor_query",
                    "cold_ms": _round_or_none(cold_ms, 3),
                    "warm_ms": _round_or_none(warm_ms, 3),
                    "speedup_ratio": _round_or_none(_safe_ratio(cold_ms, warm_ms), 3),
                    "features_returned": len(cold_payload.get("features", [])),
                    "cached_payload_equal": cold_payload == warm_payload,
                }
            )

    endpoint_summary = {}
    for endpoint in sorted({row["endpoint"] for row in rows}):
        subset = [row for row in rows if row["endpoint"] == endpoint]
        endpoint_summary[endpoint] = {
            "runs": len(subset),
            "median_cold_ms": _round_or_none(
                _median_or_none([row["cold_ms"] for row in subset]), 3
            ),
            "median_warm_ms": _round_or_none(
                _median_or_none([row["warm_ms"] for row in subset]), 3
            ),
            "median_speedup_ratio": _round_or_none(
                _median_or_none([row["speedup_ratio"] for row in subset]), 3
            ),
        }

    print(f"  Cache benchmark complete across {len(rows)} request pairs")

    return {
        "by_run": rows,
        "by_endpoint": endpoint_summary,
    }


# ── Main entrypoint ───────────────────────────────────────────────────────────


def run():
    t0 = time.time()
    print("=" * 72)
    print("Experiment 04 — Pathfinding and Spatial Efficiency")
    print("=" * 72)

    graphs = _load_all_graphs()

    out = {
        "meta": {
            "generated_at_epoch_s": round(time.time(), 3),
            "duration_s": None,
            "result_path": RESULT_PATH,
            "graph_stats": {
                region: {
                    "nodes": len(G.nodes()),
                    "edges": len(G.edges()),
                }
                for region, G in graphs.items()
            },
            "config": {
                "path_samples_per_scenario": PATH_SAMPLES_PER_SCENARIO,
                "nearest_points_per_scenario": NEAREST_POINTS_PER_SCENARIO,
                "spatial_query_repeats": SPATIAL_QUERY_REPEATS,
                "route_latency_repeats": ROUTE_LATENCY_REPEATS,
            },
        }
    }

    out["pathfinding_benchmark"] = run_pathfinding_benchmark()
    out["nearest_node_benchmark"] = run_nearest_node_benchmark()
    out["spatial_query_benchmark"] = run_spatial_query_benchmark()
    out["origin_latency_benchmark"] = run_origin_latency_benchmark()
    out["cache_benchmark"] = run_cache_benchmark()

    out["meta"]["duration_s"] = round(time.time() - t0, 2)

    RESULT_PATH.write_text(json.dumps(_json_safe(out), indent=2))
    print(f"\nSaved results to {RESULT_PATH}")


if __name__ == "__main__":
    run()
