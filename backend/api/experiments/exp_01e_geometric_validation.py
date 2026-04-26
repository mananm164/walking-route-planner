"""
Experiment 01e — Geometric Validation Suite
============================================

Purpose
-------
This experiment consolidates three follow-up studies aimed at justifying
Fréchet distance as a necessary geometric safeguard beyond Jaccard overlap:

1. Buffer-overlap validation
   Uses buffered route geometry overlap as an independent spatial ground truth
   for "same corridor" behaviour, then evaluates whether Jaccard and Fréchet
   detect those pairs.

2. Threshold calibration
   Sweeps Fréchet thresholds and measures how well each threshold predicts
   same-corridor pairs, plus how each threshold affects greedy route
   selection in corridor-constrained scenarios.

3. Progressive depletion
   Simulates repeated discovery sessions where seen_poi_ids accumulate and
   candidate POIs become directionally depleted. This tests whether Fréchet
   becomes more important once angular diversity has been exhausted.

Research question
-----------------
When geometric diversity is evaluated against a spatial overlap ground truth,
does Fréchet identify same-corridor routes that Jaccard misses, and does its
importance increase in later-round discovery scenarios where POI depletion
forces candidates into fewer directions?

Usage
-----
  docker compose -f docker-compose.dev.yml exec backend \
      python api/experiments/exp_01e_geometric_validation.py

Output
------
  api/experiments/results/exp_01e_geometric_validation.json
  api/experiments/results/exp_01e_examples/
"""

import copy
import itertools
import json
import math
import os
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
from shapely.geometry import LineString

from api.utils.graph import (
    astar_heuristic,
    bidirectional_astar_path,
    calculate_bearing,
    calculate_jaccard_similarity,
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
from api.utils.poi_scorer import find_and_rank_pois
from api.utils.route_diversity import frechet_distance

# ── Output paths ──────────────────────────────────────────────────────────────

RESULTS_DIR = Path(__file__).parent / "results"
EXAMPLES_DIR = RESULTS_DIR / "exp_01e_examples"
RESULTS_DIR.mkdir(exist_ok=True)
EXAMPLES_DIR.mkdir(exist_ok=True)

# ── Shared constants ──────────────────────────────────────────────────────────

JACCARD_THRESHOLD = 0.50
DEFAULT_FRECHET_THRESHOLD_M = 150.0
FRECHET_THRESHOLDS_M = [75, 100, 125, 150, 175, 200, 250, 300, 400, 500]

DISTANCE_MIN_FACTOR = 0.85
DISTANCE_MAX_FACTOR = 1.15

MAX_CANDIDATES_SCAN = 500
RAW_POOL_SIZE = 35
CORRIDOR_POOL_SIZE = 30
CORRIDOR_HALF_WIDTH_DEG = 20.0

BUFFER_DISTANCE_M = 75.0
SAME_CORRIDOR_OVERLAP_THRESHOLD = 0.60

DEPLETION_ROUNDS = 5
DEPLETION_BATCH_SIZE = 6
DEPLETION_POI_LIMIT = 18
DEPLETION_K = 5
DEPLETION_MIN_CANDIDATES = 3
PACE_M_PER_MIN = 80.0

# ── Study configurations ──────────────────────────────────────────────────────

PAIR_SCENARIOS = [
    {
        "label": "wavertree_suburban_2400m",
        "mode": "radial",
        "lat": 53.4050,
        "lon": -2.9310,
        "region": "merseyside",
        "target_m": 2400,
        "rationale": "General suburban case where Fréchet already showed a small in-pipeline gain.",
    },
    {
        "label": "liverpool_centre_2400m",
        "mode": "radial",
        "lat": 53.4084,
        "lon": -2.9916,
        "region": "merseyside",
        "target_m": 2400,
        "rationale": "Dense grid with many low-overlap alternatives near one another.",
    },
    {
        "label": "birkenhead_peninsula_3200m",
        "mode": "radial",
        "lat": 53.3930,
        "lon": -3.0140,
        "region": "merseyside",
        "target_m": 3200,
        "rationale": "Peninsula constraint where routes can occupy the same band despite low edge overlap.",
    },
    {
        "label": "chester_centre_4800m",
        "mode": "radial",
        "lat": 53.1905,
        "lon": -2.8910,
        "region": "cheshire",
        "target_m": 4800,
        "rationale": "Constrained historic core with limited entry and exit corridors.",
    },
    {
        "label": "mcr_w_salford_corridor",
        "mode": "corridor",
        "lat": 53.4808,
        "lon": -2.2426,
        "region": "greater_manchester",
        "target_m": 2400,
        "bearing": 270,
        "rationale": "Known corridor case where Jaccard-only accepted a 103.4m Fréchet pair.",
    },
    {
        "label": "liv_n_everton_corridor",
        "mode": "corridor",
        "lat": 53.4084,
        "lon": -2.9916,
        "region": "merseyside",
        "target_m": 2400,
        "bearing": 5,
        "rationale": "Known corridor case where the combined filter strongly improved the final set.",
    },
]

DEPLETION_SCENARIOS = [
    {
        "label": "manchester_food_repeat",
        "lat": 53.4808,
        "lon": -2.2426,
        "region": "greater_manchester",
        "time_min": 30,
        "categories": ["cafe", "restaurant", "bar"],
        "rationale": "Dense city-centre food/drink search with many early-round POIs and likely late-round clustering.",
    },
    {
        "label": "liverpool_food_repeat",
        "lat": 53.4084,
        "lon": -2.9916,
        "region": "merseyside",
        "time_min": 30,
        "categories": ["cafe", "restaurant", "bar"],
        "rationale": "Dense Merseyside centre where repeated sessions should exhaust broad directional choice.",
    },
    {
        "label": "chester_food_repeat",
        "lat": 53.1905,
        "lon": -2.8910,
        "region": "cheshire",
        "time_min": 30,
        "categories": ["cafe", "restaurant", "bar"],
        "rationale": "Smaller constrained centre where depletion should force later rounds into the same corridors.",
    },
]


# ── Utility helpers ───────────────────────────────────────────────────────────

def _mean_or_none(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def _std_or_none(values):
    values = [v for v in values if v is not None]
    if len(values) < 2:
        return None
    return statistics.pstdev(values)


def _round_or_none(value, digits=1):
    return round(value, digits) if value is not None else None


def _safe_ratio(num, den):
    return num / den if den else 0.0


def _f1(precision, recall):
    return 2 * precision * recall / (precision + recall) if precision and recall else 0.0


def _coords_to_latlon_tuples(coords):
    return [(lat, lon) for lon, lat in coords]


def _bearing_diff(a, b):
    diff = abs(a - b)
    return diff if diff <= 180 else 360 - diff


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


def bearing_in_corridor(bearing, target_bearing, half_width):
    return _bearing_diff(bearing, target_bearing) <= half_width


def _project_pair_coords_to_m(coords_a, coords_b):
    all_coords = list(coords_a) + list(coords_b)
    ref_lat = sum(lat for _, lat in all_coords) / len(all_coords)
    ref_lon = sum(lon for lon, _ in all_coords) / len(all_coords)
    metres_per_deg_lat = 111_320.0
    metres_per_deg_lon = 111_320.0 * math.cos(math.radians(ref_lat))

    def _project(coords):
        return [
            ((lon - ref_lon) * metres_per_deg_lon, (lat - ref_lat) * metres_per_deg_lat)
            for lon, lat in coords
        ]

    return _project(coords_a), _project(coords_b)


def buffered_overlap_metrics(coords_a, coords_b, buffer_m=BUFFER_DISTANCE_M):
    if len(coords_a) < 2 or len(coords_b) < 2:
        return {
            "buffer_iou": 0.0,
            "buffer_overlap_coeff": 0.0,
        }

    proj_a, proj_b = _project_pair_coords_to_m(coords_a, coords_b)
    line_a = LineString(proj_a)
    line_b = LineString(proj_b)

    buf_a = line_a.buffer(buffer_m)
    buf_b = line_b.buffer(buffer_m)

    if buf_a.is_empty or buf_b.is_empty:
        return {
            "buffer_iou": 0.0,
            "buffer_overlap_coeff": 0.0,
        }

    inter_area = buf_a.intersection(buf_b).area
    union_area = buf_a.union(buf_b).area
    min_area = min(buf_a.area, buf_b.area)

    return {
        "buffer_iou": _safe_ratio(inter_area, union_area),
        "buffer_overlap_coeff": _safe_ratio(inter_area, min_area),
    }


def classify_pair_metrics(jaccard, frechet_m, overlap_coeff):
    same_corridor = overlap_coeff >= SAME_CORRIDOR_OVERLAP_THRESHOLD
    return {
        "same_corridor": same_corridor,
        "jaccard_rejects": jaccard > JACCARD_THRESHOLD,
        "frechet_rejects_150m": frechet_m < DEFAULT_FRECHET_THRESHOLD_M,
        "blindspot_production": same_corridor and jaccard <= JACCARD_THRESHOLD,
        "extreme_blindspot": same_corridor and jaccard <= 0.10,
    }


def classification_metrics(rows, predictor):
    tp = fp = tn = fn = 0
    for row in rows:
        truth = row["same_corridor"]
        pred = predictor(row)
        if pred and truth:
            tp += 1
        elif pred and not truth:
            fp += 1
        elif not pred and not truth:
            tn += 1
        else:
            fn += 1

    precision = _safe_ratio(tp, tp + fp)
    recall = _safe_ratio(tp, tp + fn)
    return {
        "support": len(rows),
        "same_corridor_support": tp + fn,
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(_f1(precision, recall), 4),
        "accuracy": round(_safe_ratio(tp + tn, len(rows)), 4),
    }


def _scenario_label_map():
    return {cfg["label"]: cfg for cfg in PAIR_SCENARIOS}


def save_geojson_pair(route_a, route_b, out_name, extra_properties):
    features = []
    for idx, route in enumerate((route_a, route_b), start=1):
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "LineString", "coordinates": route["coords"]},
                "properties": {
                    "label": f"Route {idx}",
                    "color": "#e74c3c" if idx == 1 else "#3498db",
                    "length_m": route.get("length_m"),
                    "bearing_deg": route.get("bearing_deg"),
                    **extra_properties,
                },
            }
        )
    fc = {"type": "FeatureCollection", "features": features}
    out_path = EXAMPLES_DIR / out_name
    out_path.write_text(json.dumps(_json_safe(fc), indent=2))
    return str(out_path)


# ── Pool generation ───────────────────────────────────────────────────────────

def generate_general_pool(G, start, target_distance, pool_size=RAW_POOL_SIZE):
    lo = target_distance * DISTANCE_MIN_FACTOR
    hi = target_distance * DISTANCE_MAX_FACTOR

    start_lat = G.nodes[start]["y"]
    start_lon = G.nodes[start]["x"]

    outer = nodes_in_radius(start_lat, start_lon, hi * 1.5)
    candidates = []
    for n, d in outer:
        if n == start:
            continue
        y, x = d.get("y"), d.get("x")
        if y is None or x is None:
            continue
        h = astar_heuristic(start, n, G)
        if h < lo * 0.5 or h > hi * 1.5:
            continue
        bearing = calculate_bearing(G, start, n)
        score = abs(h - target_distance) / target_distance
        candidates.append((score, n, bearing))

    candidates.sort(key=lambda x: x[0])

    pool = []
    for score, end, bearing in candidates[:MAX_CANDIDATES_SCAN]:
        if len(pool) >= pool_size:
            break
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
        if not (lo <= length_m <= hi):
            continue

        pool.append(
            {
                "path": path,
                "coords": path_coords_lonlat(G, path),
                "length_m": round(length_m, 1),
                "bearing_deg": round(bearing, 1),
                "score": round(score, 4),
            }
        )

    return pool


def generate_corridor_pool(
    G,
    start,
    target_distance,
    target_bearing,
    pool_size=CORRIDOR_POOL_SIZE,
):
    lo = target_distance * DISTANCE_MIN_FACTOR
    hi = target_distance * DISTANCE_MAX_FACTOR

    start_lat = G.nodes[start]["y"]
    start_lon = G.nodes[start]["x"]

    outer = nodes_in_radius(start_lat, start_lon, hi * 1.5)
    candidates = []
    for n, d in outer:
        if n == start:
            continue
        y, x = d.get("y"), d.get("x")
        if y is None or x is None:
            continue
        h = astar_heuristic(start, n, G)
        if h < lo * 0.5 or h > hi * 1.5:
            continue
        bearing = calculate_bearing(G, start, n)
        if not bearing_in_corridor(bearing, target_bearing, CORRIDOR_HALF_WIDTH_DEG):
            continue
        candidates.append((abs(h - target_distance), n, bearing))

    candidates.sort(key=lambda x: x[0])

    pool = []
    for score, end, bearing in candidates[:MAX_CANDIDATES_SCAN]:
        if len(pool) >= pool_size:
            break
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
        if not (lo <= length_m <= hi):
            continue

        pool.append(
            {
                "path": path,
                "coords": path_coords_lonlat(G, path),
                "length_m": round(length_m, 1),
                "bearing_deg": round(bearing, 1),
                "score": round(abs(score), 1),
            }
        )

    return pool


# ── Pair analysis and route-set summaries ────────────────────────────────────

def analyse_pair(route_a, route_b):
    jaccard = calculate_jaccard_similarity(route_a["path"], route_b["path"])
    frechet_m = frechet_distance(
        _coords_to_latlon_tuples(route_a["coords"]),
        _coords_to_latlon_tuples(route_b["coords"]),
    )
    overlap = buffered_overlap_metrics(route_a["coords"], route_b["coords"])
    labels = classify_pair_metrics(
        jaccard=jaccard,
        frechet_m=frechet_m,
        overlap_coeff=overlap["buffer_overlap_coeff"],
    )
    return {
        "jaccard": round(jaccard, 4),
        "frechet_m": round(frechet_m, 1),
        "buffer_iou": round(overlap["buffer_iou"], 4),
        "buffer_overlap_coeff": round(overlap["buffer_overlap_coeff"], 4),
        **labels,
    }


def summarise_route_set(routes):
    pair_rows = []
    for i, j in itertools.combinations(range(len(routes)), 2):
        pair = analyse_pair(routes[i], routes[j])
        pair["i"] = i
        pair["j"] = j
        pair_rows.append(pair)

    return {
        "n_routes": len(routes),
        "pair_count": len(pair_rows),
        "mean_frechet_m": _round_or_none(_mean_or_none([p["frechet_m"] for p in pair_rows]), 1),
        "min_frechet_m": _round_or_none(min([p["frechet_m"] for p in pair_rows], default=None), 1),
        "mean_jaccard": _round_or_none(_mean_or_none([p["jaccard"] for p in pair_rows]), 4),
        "mean_buffer_overlap_coeff": _round_or_none(
            _mean_or_none([p["buffer_overlap_coeff"] for p in pair_rows]), 4
        ),
        "max_buffer_overlap_coeff": _round_or_none(
            max([p["buffer_overlap_coeff"] for p in pair_rows], default=None), 4
        ),
        "same_corridor_pairs": sum(1 for p in pair_rows if p["same_corridor"]),
        "blindspot_pairs": sum(1 for p in pair_rows if p["blindspot_production"]),
        "worst_pair": min(pair_rows, key=lambda p: p["frechet_m"]) if pair_rows else None,
        "highest_overlap_pair": max(
            pair_rows, key=lambda p: p["buffer_overlap_coeff"]
        )
        if pair_rows
        else None,
    }


def greedy_select(pool, use_jaccard, use_frechet, frechet_threshold_m, max_routes=5):
    accepted = []
    for route in pool:
        reject = False
        for existing in accepted:
            if use_jaccard:
                jac = calculate_jaccard_similarity(route["path"], existing["path"])
                if jac > JACCARD_THRESHOLD:
                    reject = True
                    break
            if use_frechet:
                fd = frechet_distance(
                    _coords_to_latlon_tuples(route["coords"]),
                    _coords_to_latlon_tuples(existing["coords"]),
                )
                if fd < frechet_threshold_m:
                    reject = True
                    break
        if not reject:
            accepted.append(route)
            if len(accepted) >= max_routes:
                break
    return accepted


# ── Study 1: Buffer-overlap validation ───────────────────────────────────────

def build_pair_datasets():
    scenario_results = []
    all_pair_rows = []
    pools_by_label = {}

    for cfg in PAIR_SCENARIOS:
        label = cfg["label"]
        lat = cfg["lat"]
        lon = cfg["lon"]
        target_m = cfg["target_m"]

        G = get_graph_for_region(lat, lon)
        start = nearest_node_for_region(lat, lon)

        if cfg["mode"] == "corridor":
            pool = generate_corridor_pool(G, start, target_m, cfg["bearing"])
        else:
            pool = generate_general_pool(G, start, target_m)

        pools_by_label[label] = {
            "scenario": cfg,
            "pool": pool,
        }

        if len(pool) < 2:
            scenario_results.append(
                {
                    "label": label,
                    "mode": cfg["mode"],
                    "region": cfg["region"],
                    "target_m": target_m,
                    "pool_size": len(pool),
                    "skipped": True,
                    "rationale": cfg["rationale"],
                }
            )
            continue

        pair_rows = []
        for i, j in itertools.combinations(range(len(pool)), 2):
            row = analyse_pair(pool[i], pool[j])
            row["scenario"] = label
            row["i"] = i
            row["j"] = j
            row["mode"] = cfg["mode"]
            pair_rows.append(row)
            all_pair_rows.append(
                {
                    "scenario": label,
                    "mode": cfg["mode"],
                    "i": i,
                    "j": j,
                    "jaccard": row["jaccard"],
                    "frechet_m": row["frechet_m"],
                    "buffer_iou": row["buffer_iou"],
                    "buffer_overlap_coeff": row["buffer_overlap_coeff"],
                    "same_corridor": row["same_corridor"],
                    "blindspot_production": row["blindspot_production"],
                    "extreme_blindspot": row["extreme_blindspot"],
                }
            )

        blindspots = [
            row
            for row in pair_rows
            if row["blindspot_production"] and row["frechet_m"] < DEFAULT_FRECHET_THRESHOLD_M
        ]
        blindspots.sort(
            key=lambda r: (-r["buffer_overlap_coeff"], r["frechet_m"], r["jaccard"])
        )

        saved_examples = []
        for rank, row in enumerate(blindspots[:2], start=1):
            path = save_geojson_pair(
                pool[row["i"]],
                pool[row["j"]],
                f"{label}_blindspot_rank{rank}.geojson",
                {
                    "scenario": label,
                    "jaccard": row["jaccard"],
                    "frechet_m": row["frechet_m"],
                    "buffer_iou": row["buffer_iou"],
                    "buffer_overlap_coeff": row["buffer_overlap_coeff"],
                    "same_corridor": row["same_corridor"],
                    "blindspot_production": row["blindspot_production"],
                },
            )
            saved_examples.append(path)

        low_jaccard_rows = [row for row in pair_rows if row["jaccard"] <= JACCARD_THRESHOLD]
        extreme_low_jaccard_rows = [row for row in pair_rows if row["jaccard"] <= 0.10]

        scenario_results.append(
            {
                "label": label,
                "mode": cfg["mode"],
                "region": cfg["region"],
                "target_m": target_m,
                "pool_size": len(pool),
                "pair_count": len(pair_rows),
                "same_corridor_pairs": sum(1 for row in pair_rows if row["same_corridor"]),
                "blindspot_pairs_production": sum(
                    1 for row in pair_rows if row["blindspot_production"]
                ),
                "blindspot_pairs_extreme": sum(
                    1 for row in pair_rows if row["extreme_blindspot"]
                ),
                "jaccard_metrics": classification_metrics(
                    pair_rows, predictor=lambda r: r["jaccard_rejects"]
                ),
                "frechet_150m_metrics": classification_metrics(
                    pair_rows, predictor=lambda r: r["frechet_rejects_150m"]
                ),
                "frechet_150m_low_jaccard_metrics": classification_metrics(
                    low_jaccard_rows, predictor=lambda r: r["frechet_rejects_150m"]
                ),
                "frechet_150m_extreme_low_jaccard_metrics": classification_metrics(
                    extreme_low_jaccard_rows,
                    predictor=lambda r: r["frechet_rejects_150m"],
                ),
                "saved_examples": saved_examples,
                "rationale": cfg["rationale"],
            }
        )

    return scenario_results, all_pair_rows, pools_by_label


def run_buffer_overlap_validation(all_pair_rows, scenario_results):
    low_jaccard_rows = [row for row in all_pair_rows if row["jaccard"] <= JACCARD_THRESHOLD]
    extreme_low_jaccard_rows = [row for row in all_pair_rows if row["jaccard"] <= 0.10]

    example_paths = []
    for scenario in scenario_results:
        example_paths.extend(scenario.get("saved_examples", []))

    return {
        "ground_truth": {
            "buffer_distance_m": BUFFER_DISTANCE_M,
            "same_corridor_overlap_threshold": SAME_CORRIDOR_OVERLAP_THRESHOLD,
            "definition": (
                "A pair is treated as same-corridor when the intersection area of "
                "75 m route buffers is at least 60% of the smaller buffer area."
            ),
        },
        "global_summary": {
            "pair_count": len(all_pair_rows),
            "same_corridor_pairs": sum(1 for row in all_pair_rows if row["same_corridor"]),
            "blindspot_pairs_production": sum(
                1 for row in all_pair_rows if row["blindspot_production"]
            ),
            "blindspot_pairs_extreme": sum(
                1 for row in all_pair_rows if row["extreme_blindspot"]
            ),
            "jaccard_metrics": classification_metrics(
                all_pair_rows, predictor=lambda r: r["jaccard"] > JACCARD_THRESHOLD
            ),
            "frechet_150m_metrics": classification_metrics(
                all_pair_rows, predictor=lambda r: r["frechet_m"] < DEFAULT_FRECHET_THRESHOLD_M
            ),
            "frechet_150m_low_jaccard_metrics": classification_metrics(
                low_jaccard_rows, predictor=lambda r: r["frechet_m"] < DEFAULT_FRECHET_THRESHOLD_M
            ),
            "frechet_150m_extreme_low_jaccard_metrics": classification_metrics(
                extreme_low_jaccard_rows,
                predictor=lambda r: r["frechet_m"] < DEFAULT_FRECHET_THRESHOLD_M,
            ),
        },
        "scenarios": scenario_results,
        "saved_examples": example_paths,
    }


# ── Study 2: Threshold calibration ───────────────────────────────────────────

def summarise_selection_across_pools(pools_by_label, use_jaccard, use_frechet, threshold_m):
    per_scenario = []
    for label, payload in pools_by_label.items():
        cfg = payload["scenario"]
        if cfg["mode"] != "corridor":
            continue
        pool = payload["pool"]
        if len(pool) < 2:
            continue

        selected = greedy_select(
            pool,
            use_jaccard=use_jaccard,
            use_frechet=use_frechet,
            frechet_threshold_m=threshold_m,
            max_routes=5,
        )
        summary = summarise_route_set(selected)
        per_scenario.append(
            {
                "scenario": label,
                "n_routes": summary["n_routes"],
                "pair_count": summary["pair_count"],
                "min_frechet_m": summary["min_frechet_m"],
                "max_buffer_overlap_coeff": summary["max_buffer_overlap_coeff"],
                "same_corridor_pairs": summary["same_corridor_pairs"],
                "blindspot_pairs": summary["blindspot_pairs"],
            }
        )

    return {
        "per_scenario": per_scenario,
        "avg_n_routes": _round_or_none(_mean_or_none([r["n_routes"] for r in per_scenario]), 2),
        "avg_min_frechet_m": _round_or_none(
            _mean_or_none([r["min_frechet_m"] for r in per_scenario]), 1
        ),
        "avg_max_buffer_overlap_coeff": _round_or_none(
            _mean_or_none([r["max_buffer_overlap_coeff"] for r in per_scenario]), 4
        ),
        "total_same_corridor_pairs": sum(r["same_corridor_pairs"] for r in per_scenario),
        "total_blindspot_pairs": sum(r["blindspot_pairs"] for r in per_scenario),
        "scenario_count": len(per_scenario),
    }


def run_threshold_calibration(all_pair_rows, pools_by_label):
    low_jaccard_rows = [row for row in all_pair_rows if row["jaccard"] <= JACCARD_THRESHOLD]
    calibration_rows = []

    for threshold in FRECHET_THRESHOLDS_M:
        overall = classification_metrics(
            all_pair_rows,
            predictor=lambda r, t=threshold: r["frechet_m"] < t,
        )
        low_jaccard = classification_metrics(
            low_jaccard_rows,
            predictor=lambda r, t=threshold: r["frechet_m"] < t,
        )
        tradeoff = summarise_selection_across_pools(
            pools_by_label=pools_by_label,
            use_jaccard=True,
            use_frechet=True,
            threshold_m=threshold,
        )
        calibration_rows.append(
            {
                "threshold_m": threshold,
                "overall_metrics": overall,
                "low_jaccard_metrics": low_jaccard,
                "corridor_selection_tradeoff": tradeoff,
            }
        )

    if not calibration_rows:
        return {
            "jaccard_only_corridor_baseline": summarise_selection_across_pools(
                pools_by_label=pools_by_label,
                use_jaccard=True,
                use_frechet=False,
                threshold_m=DEFAULT_FRECHET_THRESHOLD_M,
            ),
            "threshold_rows": [],
            "best_thresholds": {
                "best_overall_f1_m": None,
                "best_low_jaccard_f1_m": None,
                "first_threshold_zero_corridor_blindspots_m": None,
            },
        }

    best_overall = max(calibration_rows, key=lambda row: row["overall_metrics"]["f1"])
    best_low_jaccard = max(
        calibration_rows, key=lambda row: row["low_jaccard_metrics"]["f1"]
    )
    first_zero_blindspot = next(
        (
            row["threshold_m"]
            for row in calibration_rows
            if row["corridor_selection_tradeoff"]["total_blindspot_pairs"] == 0
            and (row["corridor_selection_tradeoff"]["avg_n_routes"] or 0) >= 2.0
        ),
        None,
    )

    return {
        "jaccard_only_corridor_baseline": summarise_selection_across_pools(
            pools_by_label=pools_by_label,
            use_jaccard=True,
            use_frechet=False,
            threshold_m=DEFAULT_FRECHET_THRESHOLD_M,
        ),
        "threshold_rows": calibration_rows,
        "best_thresholds": {
            "best_overall_f1_m": best_overall["threshold_m"],
            "best_low_jaccard_f1_m": best_low_jaccard["threshold_m"],
            "first_threshold_zero_corridor_blindspots_m": first_zero_blindspot,
        },
    }


# ── Study 3: Progressive depletion ───────────────────────────────────────────

def rank_pois_with_fallback(preferences, limit):
    fallbacks_used = []
    ranked = find_and_rank_pois(preferences, limit=limit)

    if len(ranked) < DEPLETION_MIN_CANDIDATES and preferences.get("categories"):
        relaxed = copy.deepcopy(preferences)
        relaxed["categories"] = []
        ranked = find_and_rank_pois(relaxed, limit=limit)
        fallbacks_used.append("dropped_category_filter")
        preferences = relaxed

    if len(ranked) < DEPLETION_MIN_CANDIDATES:
        widened = copy.deepcopy(preferences)
        widened["max_distance_m"] = max(
            preferences.get("max_distance_m", 2000) * 1.5,
            3000,
        )
        widened["min_distance_m"] = 0
        ranked = find_and_rank_pois(widened, limit=limit)
        fallbacks_used.append("widened_distance_window")

    return ranked, fallbacks_used


def build_poi_targeted_candidate_route(G, start_node, target_poi, time_min, pace=PACE_M_PER_MIN):
    target_distance = pace * time_min

    try:
        poi_node = nearest_node(G, target_poi.geom.y, target_poi.geom.x)
    except ValueError:
        return None

    if poi_node == start_node:
        return None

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

    outbound_edges = set(zip(outbound_path[:-1], outbound_path[1:]))

    original_weights = {}
    for u, v in outbound_edges:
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
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        return_path = None
    finally:
        for (u, v), weight in original_weights.items():
            if G.has_edge(u, v):
                G[u][v]["length"] = weight

    if return_path is None:
        try:
            return_path = nx.astar_path(
                G,
                poi_node,
                start_node,
                heuristic=lambda u, v: astar_heuristic(u, v, G),
                weight="length",
            )
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return None

    return_dist = path_length_m(G, return_path)
    total_distance = dist_to_poi + return_dist
    if total_distance < target_distance * 0.50:
        return None

    full_path = outbound_path + return_path[1:]
    coords = path_coords_lonlat(G, full_path)

    return {
        "path": full_path,
        "coords": coords,
        "length_m": round(total_distance, 1),
        "outbound_m": round(dist_to_poi, 1),
        "return_m": round(return_dist, 1),
        "poi_id": target_poi.id,
        "poi_name": target_poi.name,
        "poi_category": target_poi.category,
    }


def select_discovery_pois_for_routing(G, start_node, scored_pois, k):
    enriched = []
    for sp in scored_pois:
        try:
            poi_node = nearest_node(G, sp["poi"].geom.y, sp["poi"].geom.x)
            bearing = calculate_bearing(G, start_node, poi_node)
        except Exception:
            bearing = 0.0
            poi_node = None
        enriched.append({**sp, "_bearing": bearing, "_poi_node": poi_node})

    sector_size = 360.0 / max(k * 3, 8)
    sectors = {}
    for sp in enriched:
        sector = int(sp["_bearing"] / sector_size)
        sectors.setdefault(sector, []).append(sp)

    selected = []
    used_bearings = []
    for sector_id in sorted(sectors.keys()):
        best = sorted(sectors[sector_id], key=lambda x: x["total_score"], reverse=True)
        for sp in best:
            if used_bearings:
                min_sep = min(_bearing_diff(sp["_bearing"], ub) for ub in used_bearings)
                if min_sep < 30.0:
                    continue
            selected.append(sp)
            used_bearings.append(sp["_bearing"])
            break

    selected_ids = {sp["poi_id"] for sp in selected}
    for sp in enriched:
        if len(selected) >= k * 2:
            break
        if sp["poi_id"] not in selected_ids:
            selected.append(sp)
            selected_ids.add(sp["poi_id"])

    return selected


def build_discovery_candidate_pool(G, start_node, scored_pois, time_min, k):
    selected_pois = select_discovery_pois_for_routing(G, start_node, scored_pois, k)
    routes = []
    for sp in selected_pois:
        route = build_poi_targeted_candidate_route(G, start_node, sp["poi"], time_min)
        if route is None:
            continue
        route["bearing_deg"] = round(sp["_bearing"], 1)
        route["poi_score"] = sp["total_score"]
        routes.append(route)
    return routes


def run_progressive_depletion():
    scenario_results = []

    rounds_with_jaccard_blindspots = 0
    rounds_fixed_by_both = 0
    late_rounds_fixed_by_both = 0
    total_rounds = 0

    for cfg in DEPLETION_SCENARIOS:
        label = cfg["label"]
        lat = cfg["lat"]
        lon = cfg["lon"]
        time_min = cfg["time_min"]

        G = get_graph_for_region(lat, lon)
        start_node = nearest_node_for_region(lat, lon)

        target_distance = PACE_M_PER_MIN * time_min
        half_budget = target_distance / 2.0
        base_preferences = {
            "categories": cfg["categories"],
            "attributes": [],
            "negated_categories": [],
            "negated_attributes": [],
            "reference_point": (lat, lon),
            "max_distance_m": half_budget * 1.20,
            "min_distance_m": max(300.0, half_budget * 0.50),
            "ideal_distance_m": half_budget,
        }

        seen_poi_ids = []
        rounds = []
        for round_no in range(1, DEPLETION_ROUNDS + 1):
            prefs = {
                **base_preferences,
                "seen_poi_ids": seen_poi_ids,
            }
            ranked_pois, fallbacks_used = rank_pois_with_fallback(
                preferences=prefs,
                limit=DEPLETION_POI_LIMIT,
            )

            if len(ranked_pois) < DEPLETION_MIN_CANDIDATES:
                rounds.append(
                    {
                        "round": round_no,
                        "seen_poi_count": len(seen_poi_ids),
                        "top_poi_count": len(ranked_pois),
                        "candidate_route_count": 0,
                        "skipped": True,
                        "fallbacks_used": fallbacks_used,
                    }
                )
                break

            candidate_routes = build_discovery_candidate_pool(
                G=G,
                start_node=start_node,
                scored_pois=ranked_pois,
                time_min=time_min,
                k=DEPLETION_K,
            )

            if len(candidate_routes) < 2:
                rounds.append(
                    {
                        "round": round_no,
                        "seen_poi_count": len(seen_poi_ids),
                        "top_poi_count": len(ranked_pois),
                        "candidate_route_count": len(candidate_routes),
                        "skipped": True,
                        "fallbacks_used": fallbacks_used,
                    }
                )
                break

            jaccard_only = greedy_select(
                candidate_routes,
                use_jaccard=True,
                use_frechet=False,
                frechet_threshold_m=DEFAULT_FRECHET_THRESHOLD_M,
                max_routes=DEPLETION_K,
            )
            both = greedy_select(
                candidate_routes,
                use_jaccard=True,
                use_frechet=True,
                frechet_threshold_m=DEFAULT_FRECHET_THRESHOLD_M,
                max_routes=DEPLETION_K,
            )

            j_summary = summarise_route_set(jaccard_only)
            b_summary = summarise_route_set(both)

            total_rounds += 1
            if j_summary["blindspot_pairs"] > 0:
                rounds_with_jaccard_blindspots += 1
                if b_summary["blindspot_pairs"] == 0:
                    rounds_fixed_by_both += 1
                    if round_no >= 3:
                        late_rounds_fixed_by_both += 1

            rounds.append(
                {
                    "round": round_no,
                    "seen_poi_count": len(seen_poi_ids),
                    "top_poi_count": len(ranked_pois),
                    "candidate_route_count": len(candidate_routes),
                    "candidate_bearing_std_deg": _round_or_none(
                        _std_or_none([r.get("bearing_deg") for r in candidate_routes]), 1
                    ),
                    "fallbacks_used": fallbacks_used,
                    "jaccard_only": j_summary,
                    "both": b_summary,
                    "delta_min_frechet_m": _round_or_none(
                        (
                            (b_summary["min_frechet_m"] or 0)
                            - (j_summary["min_frechet_m"] or 0)
                        ),
                        1,
                    ),
                    "delta_max_buffer_overlap_coeff": _round_or_none(
                        (
                            (b_summary["max_buffer_overlap_coeff"] or 0)
                            - (j_summary["max_buffer_overlap_coeff"] or 0)
                        ),
                        4,
                    ),
                    "blindspots_fixed": max(
                        0, j_summary["blindspot_pairs"] - b_summary["blindspot_pairs"]
                    ),
                }
            )

            newly_seen = []
            for sp in ranked_pois[:DEPLETION_BATCH_SIZE]:
                if sp["poi_id"] not in seen_poi_ids:
                    newly_seen.append(sp["poi_id"])
            seen_poi_ids.extend(newly_seen)

        scenario_results.append(
            {
                "label": label,
                "region": cfg["region"],
                "categories": cfg["categories"],
                "time_min": time_min,
                "rounds": rounds,
                "rationale": cfg["rationale"],
            }
        )

    return {
        "summary": {
            "total_rounds": total_rounds,
            "rounds_with_jaccard_blindspots": rounds_with_jaccard_blindspots,
            "rounds_fixed_by_both": rounds_fixed_by_both,
            "late_rounds_fixed_by_both": late_rounds_fixed_by_both,
        },
        "scenarios": scenario_results,
    }


# ── Main runner ───────────────────────────────────────────────────────────────

def run():
    print("=" * 72)
    print("Experiment 01e — Geometric Validation Suite")
    print("=" * 72)

    # Pre-load only the regions needed by this experiment.
    needed_regions = sorted(
        {
            cfg["region"]
            for cfg in itertools.chain(PAIR_SCENARIOS, DEPLETION_SCENARIOS)
        }
    )
    for region in needed_regions:
        print(f"Loading graph: {region}")
        G = _load_region(region)
        _build_spatial_index(region)
        print(f"  {len(G.nodes):,} nodes, {len(G.edges):,} edges")

    print("\n[1/3] Building pair datasets for buffer-overlap validation")
    t0 = time.perf_counter()
    scenario_results, all_pair_rows, pools_by_label = build_pair_datasets()
    print(
        f"  Built {len(all_pair_rows):,} pair comparisons "
        f"across {sum(1 for s in scenario_results if not s.get('skipped'))} scenarios "
        f"in {time.perf_counter() - t0:.2f}s"
    )

    print("\n[2/3] Running threshold calibration")
    t1 = time.perf_counter()
    buffer_overlap_validation = run_buffer_overlap_validation(all_pair_rows, scenario_results)
    threshold_calibration = run_threshold_calibration(all_pair_rows, pools_by_label)
    print(f"  Threshold sweep complete in {time.perf_counter() - t1:.2f}s")

    print("\n[3/3] Running progressive depletion simulation")
    t2 = time.perf_counter()
    progressive_depletion = run_progressive_depletion()
    print(f"  Progressive depletion complete in {time.perf_counter() - t2:.2f}s")

    out = {
        "experiment": "exp_01e_geometric_validation",
        "description": (
            "Combined follow-up study validating Fréchet distance against buffered "
            "geometry overlap, calibrating thresholds, and simulating progressive "
            "POI depletion to test whether Fréchet becomes necessary once angular "
            "diversity is exhausted."
        ),
        "parameters": {
            "jaccard_threshold": JACCARD_THRESHOLD,
            "default_frechet_threshold_m": DEFAULT_FRECHET_THRESHOLD_M,
            "frechet_thresholds_m": FRECHET_THRESHOLDS_M,
            "buffer_distance_m": BUFFER_DISTANCE_M,
            "same_corridor_overlap_threshold": SAME_CORRIDOR_OVERLAP_THRESHOLD,
            "corridor_half_width_deg": CORRIDOR_HALF_WIDTH_DEG,
            "depletion_rounds": DEPLETION_ROUNDS,
            "depletion_batch_size": DEPLETION_BATCH_SIZE,
            "depletion_poi_limit": DEPLETION_POI_LIMIT,
        },
        "buffer_overlap_validation": buffer_overlap_validation,
        "threshold_calibration": threshold_calibration,
        "progressive_depletion": progressive_depletion,
    }

    out_path = RESULTS_DIR / "exp_01e_geometric_validation.json"
    out_path.write_text(json.dumps(_json_safe(out), indent=2))

    print(f"\nSaved: {out_path}")
    print(f"Examples: {EXAMPLES_DIR}")


if __name__ == "__main__":
    run()
