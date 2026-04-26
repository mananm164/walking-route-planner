"""
Experiment 03 - Liverpool Strategy GeoJSON Export
=================================================

Reruns the `liverpool_food_30m` scenario from Experiment 03 and exports the
final route sets for:

  - Pareto
  - POI-only
  - Diversity-only

Each strategy is written as a separate GeoJSON FeatureCollection so the route
sets can be visualised directly on a map.

Usage
-----
  docker compose -f docker-compose.dev.yml exec backend \
      python api/experiments/exp_03_export_liverpool_geojson.py

Output
------
  api/experiments/results/exp_03_examples/liverpool_food_30m_pareto.geojson
  api/experiments/results/exp_03_examples/liverpool_food_30m_poi_only.geojson
  api/experiments/results/exp_03_examples/liverpool_food_30m_diversity_only.geojson
"""

from __future__ import annotations

import copy
import json
import os
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BASE_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings")

import django

django.setup()

from api.utils.discovery_integration import (
    apply_pareto_optimization,
    calculate_route_diversity_metrics,
    enhance_discovery_routes,
)

from api.experiments.exp_03_pareto_filtering import (
    RESULTS_DIR,
    SCENARIOS,
    _json_safe,
    _round_or_none,
    _summary,
    _pairwise_metrics,
    _distance_deviation,
    _mean_or_none,
    _normalise_score,
    _distance_fidelity,
    build_candidate_pool_for_scenario,
)


EXAMPLES_DIR = RESULTS_DIR / "exp_03_examples"
EXAMPLES_DIR.mkdir(parents=True, exist_ok=True)

SCENARIO_LABEL = "liverpool_food_30m"


def _serialise_route_feature(route: dict, rank: int, strategy: str, budget_m: float) -> dict:
    props = route.get("properties", {})
    poi_names = []
    if props.get("target_poi_name"):
        poi_names.append(props["target_poi_name"])
    for poi in props.get("pois", []):
        if poi.get("name"):
            poi_names.append(poi["name"])
    for poi in props.get("via_pois", []):
        if poi.get("name"):
            poi_names.append(poi["name"])

    distance_m = route.get("distance", props.get("total_length_m"))
    deviation = _distance_deviation(distance_m, budget_m) if distance_m is not None else None

    return {
        "type": "Feature",
        "geometry": copy.deepcopy(route.get("geometry")),
        "properties": _json_safe(
            {
                "scenario": SCENARIO_LABEL,
                "strategy": strategy,
                "rank": rank,
                "route_type": props.get("route_type"),
                "distance_m": _round_or_none(distance_m, 1) if distance_m is not None else None,
                "distance_deviation_ratio": _round_or_none(deviation, 4),
                "distance_deviation_pct": _round_or_none(deviation * 100.0, 2)
                if deviation is not None
                else None,
                "poi_score": props.get("poi_score", route.get("poi_score")),
                "diversity_score": props.get("diversity_score", route.get("diversity_score")),
                "target_poi_name": props.get("target_poi_name"),
                "target_poi_category": props.get("target_poi_category"),
                "poi_names": poi_names,
                "poi_count": len(poi_names),
                "is_loop": props.get("is_loop"),
                "is_one_way": props.get("is_one_way"),
            }
        ),
    }


def _strategy_metrics(routes: list[dict], budget_m: float, max_candidate_poi: float) -> dict:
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

    return {
        "route_count": len(routes),
        "poi_score": _summary(poi_scores),
        "diversity_score": _summary(diversity_scores),
        "distance_deviation": _summary(distance_deviations),
        "pairwise_frechet_m": _summary(pairwise_frechet),
        "pairwise_composite_diversity": _summary(pairwise_composite),
        "balance_index": _round_or_none(_mean_or_none(components)),
        "bottleneck_index": _round_or_none(min(components) if components else None),
    }


def _write_strategy_geojson(
    strategy: str,
    routes: list[dict],
    scenario: dict,
    budget_m: float,
    max_candidate_poi: float,
) -> Path:
    path = EXAMPLES_DIR / f"{SCENARIO_LABEL}_{strategy}.geojson"
    feature_collection = {
        "type": "FeatureCollection",
        "properties": _json_safe(
            {
                "scenario": SCENARIO_LABEL,
                "strategy": strategy,
                "region": scenario["region"],
                "time_min": scenario["time_min"],
                "budget_m": budget_m,
                "query_categories": scenario["parsed_query"]["categories"],
                "route_set_metrics": _strategy_metrics(
                    routes,
                    budget_m,
                    max_candidate_poi,
                ),
            }
        ),
        "features": [
            _serialise_route_feature(route, rank=idx, strategy=strategy, budget_m=budget_m)
            for idx, route in enumerate(routes, start=1)
        ],
    }
    path.write_text(json.dumps(_json_safe(feature_collection), indent=2))
    return path


def run() -> None:
    print("=" * 72)
    print("Experiment 03 - Liverpool Strategy GeoJSON Export")
    print("=" * 72)

    scenario = next((row for row in SCENARIOS if row["label"] == SCENARIO_LABEL), None)
    if scenario is None:
        raise RuntimeError(f"Scenario {SCENARIO_LABEL!r} not found")

    print(f"Rebuilding scenario: {SCENARIO_LABEL}")
    t0 = time.time()
    build = build_candidate_pool_for_scenario(scenario)
    prepared = build["prepared_candidates"]
    budget_m = build["target_distance_m"]
    k = scenario["k"]

    if not prepared:
        raise RuntimeError("No candidate routes generated for liverpool_food_30m")

    scored_candidates = calculate_route_diversity_metrics(copy.deepcopy(prepared))
    max_candidate_poi = max(
        (route.get("poi_score", 0) for route in scored_candidates),
        default=1,
    )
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

    outputs = {
        "pareto": _write_strategy_geojson(
            "pareto",
            pareto_final,
            scenario,
            budget_m,
            max_candidate_poi,
        ),
        "poi_only": _write_strategy_geojson(
            "poi_only",
            poi_only_final,
            scenario,
            budget_m,
            max_candidate_poi,
        ),
        "diversity_only": _write_strategy_geojson(
            "diversity_only",
            diversity_only_final,
            scenario,
            budget_m,
            max_candidate_poi,
        ),
    }

    print(
        f"Candidates={len(prepared)} pareto_front={len(pareto_front)} "
        f"elapsed={round(time.time() - t0, 2)}s"
    )
    for strategy, path in outputs.items():
        print(f"  {strategy:<14} -> {path}")


if __name__ == "__main__":
    run()
