"""
Experiment 03 — Pareto Filtering Evaluation
===========================================

Purpose
-------
Implements Aim 3 from the evaluation plan:

1. Measure Pareto elimination rate across a corpus of generated route sets
2. Compare final selected sets under three ranking strategies:
   - Pareto dominance with production-style fill-back
   - POI-score-only ranking
   - diversity-score-only ranking

The experiment starts from the same pre-Pareto discovery candidate pools
used by the route generator, then evaluates how each strategy trades off:
  - POI relevance
  - geometric / experiential diversity
  - distance fidelity to the requested budget

Usage
-----
  docker compose -f docker-compose.dev.yml exec backend \
      python api/experiments/exp_03_pareto_filtering.py

Output
------
  api/experiments/results/exp_03_pareto_filtering.json
"""

from __future__ import annotations

import copy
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
from api.utils.discovery_integration import (
    apply_pareto_optimization,
    calculate_route_diversity_metrics,
    enhance_discovery_routes,
)
from api.utils.discovery_routes import (
    generate_multi_poi_route,
    generate_poi_targeted_route,
)
from api.utils.graph import (
    calculate_bearing,
    frechet_similarity,
)
from api.utils.graph_cache import (
    get_graph_for_region,
    nearest_node_fast,
    nearest_node_for_region,
)
from api.utils.poi_scorer import find_and_rank_pois
from api.utils.route_diversity import (
    composite_diversity_score,
    frechet_distance,
)

# ── Output paths ──────────────────────────────────────────────────────────────

RESULTS_DIR = Path(__file__).parent / "results"
RESULTS_DIR.mkdir(exist_ok=True)
RESULT_PATH = RESULTS_DIR / "exp_03_pareto_filtering.json"

# ── Shared configuration ──────────────────────────────────────────────────────

DEFAULT_PACE = 80.0
FRECHET_PREFILTER_M = 100.0
MIN_ANGULAR_SEPARATION = 30.0
POI_LIMIT = 15
MULTI_POI_COMBOS = [(0, 1), (1, 2), (0, 1, 2)]

SCENARIOS = [
    {
        "label": "mcr_food_30m",
        "lat": 53.4808,
        "lon": -2.2426,
        "region": "greater_manchester",
        "time_min": 30,
        "k": 3,
        "parsed_query": {
            "categories": ["cafe", "restaurant", "bar"],
            "suggested_categories": [],
            "attributes": [],
            "negated_categories": [],
            "negated_attributes": [],
            "include_multi_poi": True,
            "seen_poi_ids": [],
        },
    },
    {
        "label": "mcr_parks_45m",
        "lat": 53.4808,
        "lon": -2.2426,
        "region": "greater_manchester",
        "time_min": 45,
        "k": 3,
        "parsed_query": {
            "categories": ["park"],
            "suggested_categories": [],
            "attributes": [],
            "negated_categories": [],
            "negated_attributes": [],
            "include_multi_poi": False,
            "seen_poi_ids": [],
        },
    },
    {
        "label": "liverpool_food_30m",
        "lat": 53.4084,
        "lon": -2.9916,
        "region": "merseyside",
        "time_min": 30,
        "k": 3,
        "parsed_query": {
            "categories": ["cafe", "restaurant"],
            "suggested_categories": [],
            "attributes": [],
            "negated_categories": [],
            "negated_attributes": [],
            "include_multi_poi": True,
            "seen_poi_ids": [],
        },
    },
    {
        "label": "liverpool_bars_45m",
        "lat": 53.4084,
        "lon": -2.9916,
        "region": "merseyside",
        "time_min": 45,
        "k": 3,
        "parsed_query": {
            "categories": ["bar"],
            "suggested_categories": [],
            "attributes": [],
            "negated_categories": [],
            "negated_attributes": [],
            "include_multi_poi": False,
            "seen_poi_ids": [],
        },
    },
    {
        "label": "wavertree_food_30m",
        "lat": 53.4050,
        "lon": -2.9310,
        "region": "merseyside",
        "time_min": 30,
        "k": 3,
        "parsed_query": {
            "categories": ["cafe", "restaurant"],
            "suggested_categories": [],
            "attributes": [],
            "negated_categories": [],
            "negated_attributes": [],
            "include_multi_poi": True,
            "seen_poi_ids": [],
        },
    },
    {
        "label": "birkenhead_food_30m",
        "lat": 53.3930,
        "lon": -3.0140,
        "region": "merseyside",
        "time_min": 30,
        "k": 3,
        "parsed_query": {
            "categories": ["cafe", "restaurant", "bar"],
            "suggested_categories": [],
            "attributes": [],
            "negated_categories": [],
            "negated_attributes": [],
            "include_multi_poi": True,
            "seen_poi_ids": [],
        },
    },
    {
        "label": "chester_food_45m",
        "lat": 53.1905,
        "lon": -2.8910,
        "region": "cheshire",
        "time_min": 45,
        "k": 3,
        "parsed_query": {
            "categories": ["cafe", "restaurant"],
            "suggested_categories": [],
            "attributes": [],
            "negated_categories": [],
            "negated_attributes": [],
            "include_multi_poi": True,
            "seen_poi_ids": [],
        },
    },
    {
        "label": "chester_parks_60m",
        "lat": 53.1905,
        "lon": -2.8910,
        "region": "cheshire",
        "time_min": 60,
        "k": 3,
        "parsed_query": {
            "categories": ["park"],
            "suggested_categories": [],
            "attributes": [],
            "negated_categories": [],
            "negated_attributes": [],
            "include_multi_poi": False,
            "seen_poi_ids": [],
        },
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


def _distance_deviation(distance_m, budget_m):
    if not budget_m:
        return None
    return abs(distance_m - budget_m) / budget_m


def _summary(values):
    values = [v for v in values if v is not None]
    if not values:
        return {
            "count": 0,
            "mean": None,
            "median": None,
            "min": None,
            "max": None,
        }
    return {
        "count": len(values),
        "mean": _round_or_none(sum(values) / len(values)),
        "median": _round_or_none(statistics.median(values)),
        "min": _round_or_none(min(values)),
        "max": _round_or_none(max(values)),
    }


def _pairwise_metrics(routes):
    frechets = []
    composites = []
    for i in range(len(routes)):
        for j in range(i + 1, len(routes)):
            frechets.append(frechet_distance(routes[i]["coords"], routes[j]["coords"]))
            composites.append(composite_diversity_score(routes[i], routes[j]))
    return frechets, composites


def _normalise_score(avg_poi_score, max_candidate_poi):
    if not max_candidate_poi:
        return None
    return avg_poi_score / max_candidate_poi


def _distance_fidelity(avg_deviation):
    if avg_deviation is None:
        return None
    return max(0.0, 1.0 - avg_deviation)


# ── Candidate pool generation ─────────────────────────────────────────────────


def _build_preferences(lat, lon, parsed_query, target_distance):
    ref_point = parsed_query.get("reference_point", (lat, lon))
    half_budget = target_distance / 2.0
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

    preferred = {
        **base_preferences,
        "max_distance_m": poi_max_distance_m,
        "min_distance_m": poi_min_distance_m,
        "ideal_distance_m": half_budget,
    }
    widened = {
        **base_preferences,
        "max_distance_m": max(poi_max_distance_m * 2, 3000),
        "min_distance_m": 0,
    }
    return preferred, widened


def _select_diverse_pois(scored_pois, G, start_node, k):
    for sp in scored_pois:
        try:
            poi_node = nearest_node_fast(sp["poi"].geom.y, sp["poi"].geom.x)
            sp["_bearing"] = calculate_bearing(G, start_node, poi_node)
        except Exception:
            sp["_bearing"] = 0.0

    sector_size = 360.0 / max(k * 3, 8)
    sectors = {}
    for sp in scored_pois:
        sector = int(sp["_bearing"] / sector_size)
        sectors.setdefault(sector, []).append(sp)

    selected = []
    used_bearings = []

    for sector_id in sorted(sectors.keys()):
        best = sorted(sectors[sector_id], key=lambda x: x["total_score"], reverse=True)
        for sp in best:
            bearing = sp["_bearing"]
            if used_bearings:
                min_sep = min(
                    abs(bearing - ub) if abs(bearing - ub) <= 180 else 360 - abs(bearing - ub)
                    for ub in used_bearings
                )
                if min_sep < MIN_ANGULAR_SEPARATION:
                    continue
            selected.append(sp)
            used_bearings.append(bearing)
            break

    selected_ids = {sp["poi_id"] for sp in selected}
    for sp in scored_pois:
        if len(selected) >= k * 2:
            break
        if sp["poi_id"] not in selected_ids:
            selected.append(sp)
            selected_ids.add(sp["poi_id"])

    return selected


def _prepare_candidate_route(route):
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
    for poi in props.get("pois", []):
        pois_list.append({"name": poi.get("name", ""), "kind": poi.get("category", "")})

    return {
        **copy.deepcopy(route),
        "coords": [(latlon[1], latlon[0]) for latlon in coords],
        "pois": pois_list,
        "distance": props.get("total_length_m", 0),
        "poi_score": props.get("poi_score", 70),
    }


def build_candidate_pool_for_scenario(scenario):
    lat = scenario["lat"]
    lon = scenario["lon"]
    parsed_query = scenario["parsed_query"]
    k = scenario["k"]
    pace = scenario.get("pace", DEFAULT_PACE)
    time_min = scenario["time_min"]
    target_distance = pace * time_min

    G = get_graph_for_region(lat, lon)
    start_node = nearest_node_for_region(lat, lon)

    preferred_prefs, widened_prefs = _build_preferences(
        lat, lon, parsed_query, target_distance
    )
    scored_pois = find_and_rank_pois(preferred_prefs, limit=POI_LIMIT)
    used_widened_search = False

    if not scored_pois:
        used_widened_search = True
        scored_pois = find_and_rank_pois(widened_prefs, limit=POI_LIMIT)

    selected_pois = _select_diverse_pois(scored_pois, G, start_node, k)

    raw_routes = []
    accepted_routes = []
    rejections = []

    for scored_poi in selected_pois:
        if len(accepted_routes) >= k + 2:
            break
        poi = scored_poi["poi"]
        route = generate_poi_targeted_route(G, start_node, poi, time_min, pace)
        if route is None:
            rejections.append(
                {
                    "poi_id": scored_poi["poi_id"],
                    "poi_name": scored_poi["poi_name"],
                    "reason": "route_generation_failed",
                }
            )
            continue

        coords = route["geometry"]["coordinates"]
        too_similar = False
        for existing in accepted_routes:
            if frechet_similarity(
                coords,
                existing["geometry"]["coordinates"],
                FRECHET_PREFILTER_M,
            ):
                rejections.append(
                    {
                        "poi_id": scored_poi["poi_id"],
                        "poi_name": scored_poi["poi_name"],
                        "reason": "frechet_prefilter",
                    }
                )
                too_similar = True
                break
        if too_similar:
            continue

        route["properties"]["poi_score"] = scored_poi["total_score"]
        route["properties"]["poi_score_breakdown"] = scored_poi["breakdown"]
        accepted_routes.append(route)
        raw_routes.append(route)

    if parsed_query.get("include_multi_poi", False) and len(scored_pois) >= 2:
        for combo_indices in MULTI_POI_COMBOS:
            if max(combo_indices) >= len(scored_pois):
                continue
            combo = [scored_pois[idx] for idx in combo_indices]
            poi_objects = [sp["poi"] for sp in combo]
            route = generate_multi_poi_route(G, start_node, poi_objects, time_min, pace)
            if route:
                route["properties"]["poi_score"] = _mean_or_none(
                    [sp["total_score"] for sp in combo]
                )
                raw_routes.append(route)

    raw_routes.sort(
        key=lambda r: r.get("properties", {}).get("poi_score", 0),
        reverse=True,
    )

    prepared = [_prepare_candidate_route(route) for route in raw_routes]

    return {
        "prepared_candidates": prepared,
        "raw_route_count": len(raw_routes),
        "top_poi_count": len(scored_pois),
        "selected_poi_count": len(selected_pois),
        "used_widened_search": used_widened_search,
        "rejections": rejections,
        "target_distance_m": target_distance,
    }


# ── Strategy evaluation ───────────────────────────────────────────────────────


def _summarise_strategy(routes, budget_m, max_candidate_poi):
    poi_scores = [route.get("poi_score", 0) for route in routes]
    diversity_scores = [route.get("diversity_score") for route in routes]
    distance_deviations = [
        _distance_deviation(route.get("distance", 0), budget_m) for route in routes
    ]

    pairwise_frechet, pairwise_composite = _pairwise_metrics(routes)

    avg_poi = _mean_or_none(poi_scores)
    avg_div = _mean_or_none(diversity_scores)
    avg_dev = _mean_or_none(distance_deviations)

    poi_norm = _normalise_score(avg_poi, max_candidate_poi)
    distance_quality = _distance_fidelity(avg_dev)

    components = [c for c in [poi_norm, avg_div, distance_quality] if c is not None]
    balance_index = _mean_or_none(components)
    bottleneck_index = min(components) if components else None

    return {
        "route_count": len(routes),
        "poi_score": _summary(poi_scores),
        "diversity_score": _summary(diversity_scores),
        "distance_deviation": _summary(distance_deviations),
        "pairwise_frechet_m": _summary(pairwise_frechet),
        "pairwise_composite_diversity": _summary(pairwise_composite),
        "balance_components": {
            "poi_quality_normalized": _round_or_none(poi_norm),
            "avg_diversity_score": _round_or_none(avg_div),
            "distance_fidelity": _round_or_none(distance_quality),
        },
        "balance_index": _round_or_none(balance_index),
        "bottleneck_index": _round_or_none(bottleneck_index),
    }


def evaluate_scenario(scenario):
    build = build_candidate_pool_for_scenario(scenario)
    prepared = build["prepared_candidates"]
    budget_m = build["target_distance_m"]
    k = scenario["k"]

    if not prepared:
        return {
            "scenario": scenario["label"],
            "candidate_count": 0,
            "error": "No candidate routes generated",
            "generation_meta": build,
        }

    scored_candidates = calculate_route_diversity_metrics(copy.deepcopy(prepared))
    max_candidate_poi = max((route.get("poi_score", 0) for route in scored_candidates), default=1)

    pareto_front = apply_pareto_optimization(copy.deepcopy(scored_candidates), budget_m=budget_m)
    pareto_final = enhance_discovery_routes(
        routes=copy.deepcopy(prepared),
        max_routes=k,
        use_pareto=True,
        min_diversity=0.35,
        budget_m=budget_m,
    )

    poi_only_final = sorted(
        copy.deepcopy(scored_candidates),
        key=lambda route: route.get("poi_score", 0),
        reverse=True,
    )[:k]

    diversity_only_final = sorted(
        copy.deepcopy(scored_candidates),
        key=lambda route: (route.get("diversity_score", 0), route.get("poi_score", 0)),
        reverse=True,
    )[:k]

    strategies = {
        "pareto": _summarise_strategy(pareto_final, budget_m, max_candidate_poi),
        "poi_only": _summarise_strategy(poi_only_final, budget_m, max_candidate_poi),
        "diversity_only": _summarise_strategy(
            diversity_only_final, budget_m, max_candidate_poi
        ),
    }

    winner_balance = max(
        strategies.items(),
        key=lambda item: item[1].get("balance_index") or float("-inf"),
    )[0]
    winner_bottleneck = max(
        strategies.items(),
        key=lambda item: item[1].get("bottleneck_index") or float("-inf"),
    )[0]

    return {
        "scenario": scenario["label"],
        "region": scenario["region"],
        "time_min": scenario["time_min"],
        "k": k,
        "parsed_query": scenario["parsed_query"],
        "candidate_count": len(prepared),
        "pareto_front_size": len(pareto_front),
        "pareto_eliminated": len(prepared) - len(pareto_front),
        "pareto_elimination_rate": _round_or_none(
            _safe_ratio(len(prepared) - len(pareto_front), len(prepared))
        ),
        "generation_meta": {
            "top_poi_count": build["top_poi_count"],
            "selected_poi_count": build["selected_poi_count"],
            "used_widened_search": build["used_widened_search"],
            "frechet_prefilter_rejections": sum(
                1 for row in build["rejections"] if row["reason"] == "frechet_prefilter"
            ),
            "route_generation_failures": sum(
                1 for row in build["rejections"] if row["reason"] == "route_generation_failed"
            ),
        },
        "strategies": strategies,
        "winner_by_balance_index": winner_balance,
        "winner_by_bottleneck_index": winner_bottleneck,
    }


# ── Corpus summary ────────────────────────────────────────────────────────────


def summarise_corpus(rows):
    valid_rows = [row for row in rows if not row.get("error")]
    elimination_rates = [row["pareto_elimination_rate"] for row in valid_rows]

    winner_counts = {"pareto": 0, "poi_only": 0, "diversity_only": 0}
    bottleneck_winner_counts = {"pareto": 0, "poi_only": 0, "diversity_only": 0}

    for row in valid_rows:
        winner_counts[row["winner_by_balance_index"]] += 1
        bottleneck_winner_counts[row["winner_by_bottleneck_index"]] += 1

    strategies = ["pareto", "poi_only", "diversity_only"]
    strategy_summary = {}
    for strategy in strategies:
        strategy_rows = [row["strategies"][strategy] for row in valid_rows]
        strategy_summary[strategy] = {
            "scenario_count": len(strategy_rows),
            "mean_balance_index": _round_or_none(
                _mean_or_none([r["balance_index"] for r in strategy_rows])
            ),
            "mean_bottleneck_index": _round_or_none(
                _mean_or_none([r["bottleneck_index"] for r in strategy_rows])
            ),
            "mean_avg_poi_score": _round_or_none(
                _mean_or_none([r["poi_score"]["mean"] for r in strategy_rows])
            ),
            "mean_avg_diversity_score": _round_or_none(
                _mean_or_none([r["diversity_score"]["mean"] for r in strategy_rows])
            ),
            "mean_avg_distance_deviation": _round_or_none(
                _mean_or_none([r["distance_deviation"]["mean"] for r in strategy_rows])
            ),
            "mean_min_pairwise_frechet_m": _round_or_none(
                _mean_or_none([r["pairwise_frechet_m"]["min"] for r in strategy_rows])
            ),
        }

    pairwise_comparisons = {
        "pareto_vs_poi_only_balance_wins": sum(
            1
            for row in valid_rows
            if (row["strategies"]["pareto"]["balance_index"] or -1)
            > (row["strategies"]["poi_only"]["balance_index"] or -1)
        ),
        "pareto_vs_diversity_only_balance_wins": sum(
            1
            for row in valid_rows
            if (row["strategies"]["pareto"]["balance_index"] or -1)
            > (row["strategies"]["diversity_only"]["balance_index"] or -1)
        ),
        "pareto_vs_poi_only_bottleneck_wins": sum(
            1
            for row in valid_rows
            if (row["strategies"]["pareto"]["bottleneck_index"] or -1)
            > (row["strategies"]["poi_only"]["bottleneck_index"] or -1)
        ),
        "pareto_vs_diversity_only_bottleneck_wins": sum(
            1
            for row in valid_rows
            if (row["strategies"]["pareto"]["bottleneck_index"] or -1)
            > (row["strategies"]["diversity_only"]["bottleneck_index"] or -1)
        ),
    }

    return {
        "scenarios_total": len(rows),
        "scenarios_valid": len(valid_rows),
        "mean_candidate_count": _round_or_none(
            _mean_or_none([row["candidate_count"] for row in valid_rows])
        ),
        "mean_pareto_front_size": _round_or_none(
            _mean_or_none([row["pareto_front_size"] for row in valid_rows])
        ),
        "mean_pareto_elimination_rate": _round_or_none(_mean_or_none(elimination_rates)),
        "median_pareto_elimination_rate": _round_or_none(_median_or_none(elimination_rates)),
        "winner_counts_balance_index": winner_counts,
        "winner_counts_bottleneck_index": bottleneck_winner_counts,
        "strategy_summary": strategy_summary,
        "pairwise_comparisons": pairwise_comparisons,
    }


# ── Main entrypoint ───────────────────────────────────────────────────────────


def run():
    t0 = time.time()
    print("=" * 72)
    print("Experiment 03 — Pareto Filtering Evaluation")
    print("=" * 72)

    rows = []
    for idx, scenario in enumerate(SCENARIOS, start=1):
        print(f"\n[{idx}/{len(SCENARIOS)}] {scenario['label']}")
        try:
            row = evaluate_scenario(scenario)
        except Exception as exc:
            row = {
                "scenario": scenario["label"],
                "region": scenario["region"],
                "error": str(exc),
            }
        rows.append(row)
        if row.get("error"):
            print(f"  Failed: {row['error']}")
        else:
            print(
                f"  candidates={row['candidate_count']} "
                f"pareto_front={row['pareto_front_size']} "
                f"winner={row['winner_by_balance_index']}"
            )

    out = {
        "meta": {
            "generated_at_epoch_s": round(time.time(), 3),
            "duration_s": round(time.time() - t0, 2),
            "result_path": RESULT_PATH,
            "num_scenarios": len(SCENARIOS),
            "frechet_prefilter_m": FRECHET_PREFILTER_M,
        },
        "overall": summarise_corpus(rows),
        "by_scenario": rows,
    }

    RESULT_PATH.write_text(json.dumps(_json_safe(out), indent=2))
    print(f"\nSaved results to {RESULT_PATH}")


if __name__ == "__main__":
    run()
