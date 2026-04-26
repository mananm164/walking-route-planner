"""
Experiment 04b — Detour Factor Validation
=========================================

Purpose
-------
Adds a targeted Aim 4 sub-experiment that measures network detour factor
correctly on direct origin-destination shortest-path queries rather than on
end-to-end discovery-route objects.

For each sampled OD pair, the experiment records:
  - straight-line (haversine) distance
  - shortest-path network distance
  - detour factor = network / straight-line
  - unidirectional A* expansions and runtime
  - bidirectional A* expansions and runtime

It then reports the relationship between detour factor and search effort
overall, by morphology class, and within matched distance bins.

Usage
-----
  docker compose -f docker-compose.dev.yml exec backend \
      python api/experiments/exp_04b_detour_factor_validation.py

Output
------
  api/experiments/results/exp_04b_detour_factor_validation.json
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
from pathlib import Path

# ── Django bootstrap ──────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BASE_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings")

import django

django.setup()

# ── Project imports ───────────────────────────────────────────────────────────
import networkx as nx

from api.utils.graph import (
    astar_heuristic,
    haversine_m,
    path_length_m,
)
from api.utils.graph_cache import (
    _build_spatial_index,
    _load_region,
    get_graph_for_region,
    nearest_node_for_region,
    nodes_in_radius,
)

# ── Output paths ──────────────────────────────────────────────────────────────

RESULTS_DIR = Path(__file__).parent / "results"
RESULTS_DIR.mkdir(exist_ok=True)
RESULT_PATH = RESULTS_DIR / "exp_04b_detour_factor_validation.json"

# ── Configuration ─────────────────────────────────────────────────────────────

RNG = random.Random(42)

SAMPLES_PER_BIN = 5
MAX_ATTEMPTS_PER_BIN = 200

DISTANCE_BINS_M = [
    (500, 1000),
    (1000, 2000),
    (2000, 4000),
    (4000, 8000),
]

ORIGINS = [
    {
        "label": "mcr_city_centre",
        "class": "dense_city_centre",
        "lat": 53.4808,
        "lon": -2.2426,
        "region": "greater_manchester",
    },
    {
        "label": "liverpool_city_centre",
        "class": "dense_city_centre",
        "lat": 53.4084,
        "lon": -2.9916,
        "region": "merseyside",
    },
    {
        "label": "wavertree_suburban",
        "class": "suburban",
        "lat": 53.4050,
        "lon": -2.9310,
        "region": "merseyside",
    },
    {
        "label": "didsbury_suburban",
        "class": "suburban",
        "lat": 53.4165,
        "lon": -2.2311,
        "region": "greater_manchester",
    },
    {
        "label": "delamere_forest",
        "class": "sparse_semi_rural",
        "lat": 53.2285,
        "lon": -2.6663,
        "region": "cheshire",
    },
    {
        "label": "northwich_edge",
        "class": "sparse_semi_rural",
        "lat": 53.2594,
        "lon": -2.5232,
        "region": "cheshire",
    },
    {
        "label": "chester_outer",
        "class": "sparse_semi_rural",
        "lat": 53.1770,
        "lon": -2.8110,
        "region": "cheshire",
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


def _round_or_none(value, digits=3):
    return round(value, digits) if value is not None else None


def _mean_or_none(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def _median_or_none(values):
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


def _safe_ratio(num, den):
    return num / den if den else None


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
        "mean": _round_or_none(sum(values) / len(values)),
        "median": _round_or_none(statistics.median(values)),
        "min": _round_or_none(min(values)),
        "max": _round_or_none(max(values)),
        "stdev": _round_or_none(statistics.pstdev(values)) if len(values) > 1 else 0.0,
    }


def _rankdata(values):
    pairs = sorted((value, idx) for idx, value in enumerate(values))
    ranks = [0.0] * len(values)
    i = 0
    while i < len(pairs):
        j = i
        while j + 1 < len(pairs) and pairs[j + 1][0] == pairs[i][0]:
            j += 1
        avg_rank = (i + j + 2) / 2.0
        for k in range(i, j + 1):
            ranks[pairs[k][1]] = avg_rank
        i = j + 1
    return ranks


def _pearson(xs, ys):
    if len(xs) < 2 or len(ys) < 2:
        return None
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    num = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    den_x = math.sqrt(sum((x - mean_x) ** 2 for x in xs))
    den_y = math.sqrt(sum((y - mean_y) ** 2 for y in ys))
    den = den_x * den_y
    if den == 0:
        return None
    return num / den


def _spearman(xs, ys):
    if len(xs) < 2 or len(ys) < 2:
        return None
    return _pearson(_rankdata(xs), _rankdata(ys))


# ── Graph loading ─────────────────────────────────────────────────────────────


def _load_all_graphs():
    graphs = {}
    for region in ["cheshire", "greater_manchester", "merseyside"]:
        print(f"Loading graph: {region}")
        G = _load_region(region)
        _build_spatial_index(region)
        graphs[region] = G
        print(f"  {len(G.nodes()):,} nodes, {len(G.edges()):,} edges")
    return graphs


# ── Instrumented A* implementations ───────────────────────────────────────────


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
        return {"path": [source], "expansions": 0, "pushes": 1}

    if heuristic is None:
        heuristic = lambda u, v: astar_heuristic(u, v, G)

    g_score = {source: 0.0}
    parent = {source: None}
    closed = set()
    counter = 0
    pushes = 1
    expansions = 0
    heap = [(heuristic(source, target), counter, source)]

    while heap:
        _f, _c, node = heapq.heappop(heap)
        if node in closed:
            continue
        if node == target:
            return {
                "path": _reconstruct_path(parent, node),
                "expansions": expansions,
                "pushes": pushes,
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
                heapq.heappush(heap, (tentative_g + heuristic(nbr, target), counter, nbr))

    raise nx.NetworkXNoPath(f"No path between {source} and {target}")


def _bidirectional_astar_with_stats(G, source, target, heuristic=None, weight="length"):
    if source not in G or target not in G:
        raise nx.NodeNotFound
    if source == target:
        return {
            "path": [source],
            "expansions_total": 0,
            "expansions_forward": 0,
            "expansions_backward": 0,
            "pushes_total": 2,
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
                }

        expand_forward = open_fwd and (not open_bwd or open_fwd[0][0] <= open_bwd[0][0])

        if expand_forward:
            _f, _c, node = heapq.heappop(open_fwd)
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
            _f, _c, node = heapq.heappop(open_bwd)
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
        }

    raise nx.NetworkXNoPath(f"No path between {source} and {target}")


# ── Sampling and evaluation ───────────────────────────────────────────────────


def _sample_candidates_for_bin(origin, lower_m, upper_m):
    G = get_graph_for_region(origin["lat"], origin["lon"])
    start_node = nearest_node_for_region(origin["lat"], origin["lon"])
    nearby = nodes_in_radius(origin["lat"], origin["lon"], upper_m)

    filtered = []
    for node_id, _data in nearby:
        if node_id == start_node:
            continue
        straight_line = astar_heuristic(start_node, node_id, G)
        if lower_m <= straight_line < upper_m:
            filtered.append((node_id, straight_line))

    RNG.shuffle(filtered)
    if len(filtered) > MAX_ATTEMPTS_PER_BIN:
        filtered = filtered[:MAX_ATTEMPTS_PER_BIN]
    return G, start_node, filtered


def _evaluate_pair(G, source, target, origin):
    straight_line_m = astar_heuristic(source, target, G)
    if not straight_line_m:
        return None

    t0 = time.perf_counter()
    uni = _unidirectional_astar_with_stats(
        G,
        source,
        target,
        heuristic=lambda u, v: astar_heuristic(u, v, G),
        weight="length",
    )
    uni_ms = (time.perf_counter() - t0) * 1000.0

    t0 = time.perf_counter()
    bi = _bidirectional_astar_with_stats(
        G,
        source,
        target,
        heuristic=lambda u, v: astar_heuristic(u, v, G),
        weight="length",
    )
    bi_ms = (time.perf_counter() - t0) * 1000.0

    uni_path_length_m = path_length_m(G, uni["path"])
    bi_path_length_m = path_length_m(G, bi["path"])

    return {
        "origin_label": origin["label"],
        "origin_class": origin["class"],
        "region": origin["region"],
        "source_node": source,
        "target_node": target,
        "straight_line_m": _round_or_none(straight_line_m, 1),
        "network_distance_m": _round_or_none(uni_path_length_m, 1),
        "bidirectional_network_distance_m": _round_or_none(bi_path_length_m, 1),
        "distance_match_m": _round_or_none(abs(uni_path_length_m - bi_path_length_m), 6),
        "detour_factor": _round_or_none(_safe_ratio(uni_path_length_m, straight_line_m), 4),
        "unidirectional_expansions": uni["expansions"],
        "bidirectional_expansions": bi["expansions_total"],
        "expansion_reduction_ratio": _round_or_none(
            _safe_ratio(uni["expansions"] - bi["expansions_total"], uni["expansions"]),
            4,
        ),
        "unidirectional_ms": _round_or_none(uni_ms, 3),
        "bidirectional_ms": _round_or_none(bi_ms, 3),
        "time_speedup_ratio": _round_or_none(_safe_ratio(uni_ms, bi_ms), 3),
    }


def _correlation_block(rows):
    rows = [row for row in rows if row.get("detour_factor") is not None]
    detours = [row["detour_factor"] for row in rows]
    return {
        "count": len(rows),
        "spearman_detour_vs_unidirectional_expansions": _round_or_none(
            _spearman(detours, [row["unidirectional_expansions"] for row in rows]), 4
        ),
        "spearman_detour_vs_bidirectional_expansions": _round_or_none(
            _spearman(detours, [row["bidirectional_expansions"] for row in rows]), 4
        ),
        "spearman_detour_vs_unidirectional_ms": _round_or_none(
            _spearman(detours, [row["unidirectional_ms"] for row in rows]), 4
        ),
        "spearman_detour_vs_bidirectional_ms": _round_or_none(
            _spearman(detours, [row["bidirectional_ms"] for row in rows]), 4
        ),
        "spearman_detour_vs_time_speedup_ratio": _round_or_none(
            _spearman(detours, [row["time_speedup_ratio"] for row in rows]), 4
        ),
        "spearman_detour_vs_expansion_reduction_ratio": _round_or_none(
            _spearman(detours, [row["expansion_reduction_ratio"] for row in rows]), 4
        ),
    }


def _summary_block(rows):
    return {
        "pair_count": len(rows),
        "detour_factor": _summarise_numeric([row["detour_factor"] for row in rows]),
        "straight_line_m": _summarise_numeric([row["straight_line_m"] for row in rows]),
        "network_distance_m": _summarise_numeric(
            [row["network_distance_m"] for row in rows]
        ),
        "unidirectional_expansions": _summarise_numeric(
            [row["unidirectional_expansions"] for row in rows]
        ),
        "bidirectional_expansions": _summarise_numeric(
            [row["bidirectional_expansions"] for row in rows]
        ),
        "unidirectional_ms": _summarise_numeric([row["unidirectional_ms"] for row in rows]),
        "bidirectional_ms": _summarise_numeric([row["bidirectional_ms"] for row in rows]),
        "time_speedup_ratio": _summarise_numeric([row["time_speedup_ratio"] for row in rows]),
        "expansion_reduction_ratio": _summarise_numeric(
            [row["expansion_reduction_ratio"] for row in rows]
        ),
    }


def run_detour_factor_validation():
    print("\n[1/1] Running detour-factor validation")
    pair_rows = []
    by_origin = []
    by_bin = []

    for origin in ORIGINS:
        print(f"  Sampling origin: {origin['label']}")
        origin_rows = []
        start_node = nearest_node_for_region(origin["lat"], origin["lon"])
        local_nodes_500m = len(nodes_in_radius(origin["lat"], origin["lon"], 500))

        for lower_m, upper_m in DISTANCE_BINS_M:
            G, source, candidates = _sample_candidates_for_bin(origin, lower_m, upper_m)
            sampled_rows = []

            for node_id, _straight in candidates:
                if len(sampled_rows) >= SAMPLES_PER_BIN:
                    break
                try:
                    row = _evaluate_pair(G, source, node_id, origin)
                except Exception:
                    continue
                if row is None:
                    continue
                row["distance_bin_m"] = [lower_m, upper_m]
                pair_rows.append(row)
                origin_rows.append(row)
                sampled_rows.append(row)

            by_bin.append(
                {
                    "origin_label": origin["label"],
                    "origin_class": origin["class"],
                    "distance_bin_m": [lower_m, upper_m],
                    "candidate_count_examined": len(candidates),
                    "sample_count": len(sampled_rows),
                    "summary": _summary_block(sampled_rows),
                    "correlations": _correlation_block(sampled_rows),
                }
            )

        by_origin.append(
            {
                **origin,
                "start_node": start_node,
                "local_nodes_500m": local_nodes_500m,
                "summary": _summary_block(origin_rows),
                "correlations": _correlation_block(origin_rows),
            }
        )

    class_rows = []
    for cls in sorted({origin["class"] for origin in ORIGINS}):
        rows = [row for row in pair_rows if row["origin_class"] == cls]
        class_rows.append(
            {
                "origin_class": cls,
                "summary": _summary_block(rows),
                "correlations": _correlation_block(rows),
            }
        )

    bin_summary = []
    for lower_m, upper_m in DISTANCE_BINS_M:
        rows = [
            row
            for row in pair_rows
            if row.get("distance_bin_m") == [lower_m, upper_m]
        ]
        bin_summary.append(
            {
                "distance_bin_m": [lower_m, upper_m],
                "summary": _summary_block(rows),
                "correlations": _correlation_block(rows),
            }
        )

    overall = {
        "pairs_total": len(pair_rows),
        "samples_per_bin_target": SAMPLES_PER_BIN,
        "summary": _summary_block(pair_rows),
        "correlations": _correlation_block(pair_rows),
    }

    return {
        "overall": overall,
        "by_origin": by_origin,
        "by_class": class_rows,
        "by_distance_bin": bin_summary,
        "origin_distance_bins": by_bin,
        "pairs": pair_rows,
    }


# ── Main entrypoint ───────────────────────────────────────────────────────────


def run():
    t0 = time.time()
    print("=" * 72)
    print("Experiment 04b — Detour Factor Validation")
    print("=" * 72)

    graphs = _load_all_graphs()
    out = {
        "meta": {
            "generated_at_epoch_s": round(time.time(), 3),
            "duration_s": None,
            "result_path": RESULT_PATH,
            "distance_bins_m": DISTANCE_BINS_M,
            "samples_per_bin": SAMPLES_PER_BIN,
            "graph_stats": {
                region: {"nodes": len(G.nodes()), "edges": len(G.edges())}
                for region, G in graphs.items()
            },
            "definition": {
                "straight_line_distance": "Haversine distance between origin and destination nodes",
                "network_distance": "Shortest-path distance on the walking graph",
                "detour_factor": "network_distance / straight_line_distance",
            },
        }
    }

    out["detour_factor_validation"] = run_detour_factor_validation()
    out["meta"]["duration_s"] = round(time.time() - t0, 2)

    RESULT_PATH.write_text(json.dumps(_json_safe(out), indent=2))
    print(f"\nSaved results to {RESULT_PATH}")


if __name__ == "__main__":
    run()
