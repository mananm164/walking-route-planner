"""
Experiment 02 - Constraint Satisfaction Evaluation
==================================================

Purpose
-------
Implements the Aim 2 evaluation suite:

2a. Discovery Route Fidelity Surface
    Generates destination-based one-way discovery routes and category-based
    loop discovery routes across nine origins and six time budgets, reporting
    budget compliance, distance deviation, and route yield.

2b. POI Availability by Category Density
    Measures how often category-constrained POI search succeeds in the
    preferred budget window, when widened search is needed, and what distance
    fidelity trade-off occurs.

2c. Loop Closure Accuracy
    Measures how close generated loop routes finish to their requested origin
    and breaks closure quality down by loop return strategy.

Design notes
------------
- This file only adds experiments and does not modify production code.
- Route generation uses the production discovery pipeline for both tested
  intents: explicit-destination one-way discovery and category-based loop
  discovery.
- 2b mirrors the discovery POI budget-window logic, but records fallback
  state explicitly so it can be reported.

Usage
-----
  docker compose -f docker-compose.dev.yml exec backend \
      python api/experiments/exp_02_constraint_satisfaction.py

Output
------
  api/experiments/results/exp_02_constraint_satisfaction.json
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import statistics
import sys
import time
from pathlib import Path

# -- Django bootstrap ---------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BASE_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings")

import django

django.setup()

# -- Project imports ----------------------------------------------------------
import networkx as nx

from api.utils.discovery_routes import (
    generate_discovery_routes,
    generate_poi_targeted_route,
)
from api.utils.graph_cache import get_graph_for_region, nearest_node_for_region
from api.utils.poi_scorer import find_and_rank_pois


# -- Output paths -------------------------------------------------------------

RESULTS_DIR = Path(__file__).parent / "results"
RESULTS_DIR.mkdir(exist_ok=True)
RESULT_PATH = RESULTS_DIR / "exp_02_constraint_satisfaction.json"


# -- Configuration ------------------------------------------------------------

PACE_M_PER_MIN = 80.0
K_ROUTES = 3
TIME_BUDGETS_MIN = [15, 30, 45, 60, 90, 120]
POI_TIME_BUDGET_MIN = 45
POI_LIMIT = 15
POI_ROUTE_ATTEMPTS = 5
QUIET_GENERATORS = True
DISCOVERY_TEST_CATEGORIES = ["cafe", "restaurant", "park"]
DISCOVERY_LOOP_QUERY_TEXT = "cafes and parks near me"
DISCOVERY_ONE_WAY_QUERY_TEMPLATE = "cafes and parks from here to {destination}"

ORIGINS = [
    {
        "label": "mcr_city_centre",
        "region": "greater_manchester",
        "density_class": "dense",
        "lat": 53.4808,
        "lon": -2.2426,
    },
    {
        "label": "mcr_didsbury_suburban",
        "region": "greater_manchester",
        "density_class": "suburban",
        "lat": 53.4165,
        "lon": -2.2311,
    },
    {
        "label": "mcr_worsley_sparse",
        "region": "greater_manchester",
        "density_class": "sparse",
        "lat": 53.5029,
        "lon": -2.3884,
    },
    {
        "label": "liverpool_city_centre",
        "region": "merseyside",
        "density_class": "dense",
        "lat": 53.4084,
        "lon": -2.9916,
    },
    {
        "label": "wavertree_suburban",
        "region": "merseyside",
        "density_class": "suburban",
        "lat": 53.4050,
        "lon": -2.9310,
    },
    {
        "label": "crosby_sparse",
        "region": "merseyside",
        "density_class": "sparse",
        "lat": 53.4770,
        "lon": -3.0330,
    },
    {
        "label": "chester_centre",
        "region": "cheshire",
        "density_class": "dense",
        "lat": 53.1905,
        "lon": -2.8910,
    },
    {
        "label": "wilmslow_suburban",
        "region": "cheshire",
        "density_class": "suburban",
        "lat": 53.3290,
        "lon": -2.2310,
    },
    {
        "label": "tarporley_sparse",
        "region": "cheshire",
        "density_class": "sparse",
        "lat": 53.1680,
        "lon": -2.6600,
    },
]

CATEGORY_GROUPS = {
    # DB-aligned groups from the live POI distribution. `drinking_place`
    # intentionally merges bar + pub because the parser treats pub-language
    # as the same user intent, while the database stores them separately.
    "common": [
        {
            "label": "restaurant",
            "db_categories": ["restaurant"],
            "fresh_db_count": 5465,
        },
        {
            "label": "drinking_place",
            "db_categories": ["bar", "pub"],
            "fresh_db_count": 3308,
        },
        {
            "label": "park",
            "db_categories": ["park"],
            "fresh_db_count": 2401,
        },
    ],
    "medium": [
        {
            "label": "cafe",
            "db_categories": ["cafe"],
            "fresh_db_count": 2029,
        },
        {
            "label": "supermarket",
            "db_categories": ["supermarket"],
            "fresh_db_count": 1490,
        },
        {
            "label": "gym",
            "db_categories": ["gym"],
            "fresh_db_count": 313,
        },
    ],
    "rare": [
        {
            "label": "library",
            "db_categories": ["library"],
            "fresh_db_count": 238,
        },
        {
            "label": "viewpoint",
            "db_categories": ["viewpoint"],
            "fresh_db_count": 124,
        },
        {
            "label": "cinema",
            "db_categories": ["cinema"],
            "fresh_db_count": 48,
        },
    ],
}


# -- Shared helpers -----------------------------------------------------------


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


def _haversine_m(lat1, lon1, lat2, lon2):
    radius = 6_371_000.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(dlon / 2) ** 2
    )
    return 2 * radius * math.asin(math.sqrt(a))


@contextlib.contextmanager
def _maybe_silence_generators():
    if not QUIET_GENERATORS:
        yield
        return

    with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink):
        yield


def _route_props(route):
    return route.get("properties", {}) if isinstance(route, dict) else {}


def _route_length_m(route):
    props = _route_props(route)
    for key in ("length_m", "total_length_m", "distance", "path_distance_m"):
        value = props.get(key, route.get(key) if isinstance(route, dict) else None)
        if value is not None:
            try:
                return float(value)
            except (TypeError, ValueError):
                pass
    return None


def _distance_deviation_pct(actual_m, target_m):
    if actual_m is None or target_m <= 0:
        return None
    return abs(actual_m - target_m) / target_m * 100.0


def _last_route_coord(route):
    coords = route.get("geometry", {}).get("coordinates", [])
    if not coords:
        return None
    coord = coords[-1]
    if len(coord) < 2:
        return None
    return coord[1], coord[0]


def _poi_distance_m(origin, scored_poi):
    poi = scored_poi.get("poi")
    if not poi:
        return None
    return _haversine_m(origin["lat"], origin["lon"], poi.geom.y, poi.geom.x)


def _summarise_deviations(rows, value_key="deviation_pct"):
    values = [row.get(value_key) for row in rows if row.get(value_key) is not None]
    if not values:
        return {
            "count": 0,
            "mean_pct": None,
            "median_pct": None,
            "max_pct": None,
        }
    return {
        "count": len(values),
        "mean_pct": _round_or_none(_mean_or_none(values), 2),
        "median_pct": _round_or_none(_median_or_none(values), 2),
        "max_pct": _round_or_none(max(values), 2),
    }


def _category_specs_for_group(category_group):
    return CATEGORY_GROUPS[category_group]


def _all_category_specs():
    for category_group, specs in CATEGORY_GROUPS.items():
        for spec in specs:
            yield category_group, spec


def _build_poi_preferences(origin, db_categories, target_distance_m):
    half_budget = target_distance_m / 2.0
    poi_min_distance_m = max(300.0, half_budget * 0.50)
    poi_max_distance_m = half_budget * 1.20

    base = {
        "categories": list(db_categories),
        "suggested_categories": [],
        "attributes": [],
        "negated_categories": [],
        "negated_attributes": [],
        "reference_point": (origin["lat"], origin["lon"]),
        "timing": None,
        "seen_poi_ids": [],
    }

    preferred = {
        **base,
        "max_distance_m": poi_max_distance_m,
        "min_distance_m": poi_min_distance_m,
        "ideal_distance_m": half_budget,
    }
    widened = {
        **base,
        "max_distance_m": max(poi_max_distance_m * 2, 3000),
        "min_distance_m": 0,
    }
    return preferred, widened


def _build_discovery_parsed_query(
    origin,
    categories=None,
    query_text=None,
    intent="discover",
    destination=None,
):
    return {
        "categories": list(categories or []),
        "suggested_categories": [],
        "attributes": [],
        "negated_categories": [],
        "negated_attributes": [],
        "activities": [],
        "timing": None,
        "max_distance_m": None,
        "query_text": query_text or DISCOVERY_LOOP_QUERY_TEXT,
        "intent": intent,
        "confidence": 1.0,
        "matched_terms": [],
        "fuzzy_corrections": [],
        "route_feature": None,
        "area_constraint": None,
        "destination": destination,
        "compound_matches": [],
        "include_multi_poi": False,
        "reference_point": (origin["lat"], origin["lon"]),
        "seen_poi_ids": [],
    }


def _load_origin_graph(origin):
    graph = get_graph_for_region(origin["lat"], origin["lon"])
    start_node = nearest_node_for_region(origin["lat"], origin["lon"])
    return graph, start_node


def _select_controlled_destination(graph, start_node, origin, target_distance_m):
    """Pick a reachable graph node so one-way discovery tests budget handling."""
    desired_m = target_distance_m * 0.75
    cutoff_m = target_distance_m * 0.95
    lower_m = target_distance_m * 0.45

    lengths = nx.single_source_dijkstra_path_length(
        graph,
        start_node,
        cutoff=cutoff_m,
        weight="length",
    )
    candidates = [
        (node, dist)
        for node, dist in lengths.items()
        if node != start_node and dist >= lower_m
    ]
    if not candidates:
        candidates = [
            (node, dist)
            for node, dist in lengths.items()
            if node != start_node and dist > 0
        ]
    if not candidates:
        return None

    node, network_distance_m = min(
        candidates,
        key=lambda item: (
            abs(item[1] - desired_m),
            -_haversine_m(
                origin["lat"],
                origin["lon"],
                graph.nodes[item[0]]["y"],
                graph.nodes[item[0]]["x"],
            ),
        ),
    )
    node_data = graph.nodes[node]
    destination_name = f"controlled {origin['label']} {int(target_distance_m)}m destination"
    return {
        "name": destination_name,
        "lat": node_data["y"],
        "lon": node_data["x"],
        "node": node,
        "network_distance_m": network_distance_m,
        "straight_line_m": _haversine_m(
            origin["lat"],
            origin["lon"],
            node_data["y"],
            node_data["x"],
        ),
        "selection_method": "nearest_graph_node_to_75pct_budget",
    }


def _snap_distance_m(graph, node, origin):
    node_data = graph.nodes[node]
    return _haversine_m(
        origin["lat"],
        origin["lon"],
        node_data["y"],
        node_data["x"],
    )


def _signed_deviation_pct(actual_m, target_m):
    if actual_m is None or target_m <= 0:
        return None
    return (actual_m - target_m) / target_m * 100.0


def _summarise_signed_errors(rows):
    signed = [row["signed_deviation_pct"] for row in rows if row.get("signed_deviation_pct") is not None]
    if not signed:
        return {
            "routes": 0,
            "mean_signed_pct": None,
            "median_signed_pct": None,
            "mean_abs_pct": None,
            "min_signed_pct": None,
            "max_signed_pct": None,
            "under_target": 0,
            "over_target": 0,
        }
    return {
        "routes": len(signed),
        "mean_signed_pct": _round_or_none(_mean_or_none(signed), 2),
        "median_signed_pct": _round_or_none(_median_or_none(signed), 2),
        "mean_abs_pct": _round_or_none(_mean_or_none([abs(value) for value in signed]), 2),
        "min_signed_pct": _round_or_none(min(signed), 2),
        "max_signed_pct": _round_or_none(max(signed), 2),
        "under_target": sum(1 for value in signed if value < 0),
        "over_target": sum(1 for value in signed if value > 0),
    }


def _route_error_rows(cases, route_type=None, density=None, budget=None, origin_label=None):
    rows = []
    for case in cases:
        if "error" in case:
            continue
        if route_type and case["route_type"] != route_type:
            continue
        if density and case["origin"]["density_class"] != density:
            continue
        if budget and case["time_budget_min"] != budget:
            continue
        if origin_label and case["origin"]["label"] != origin_label:
            continue

        target_m = case["target_distance_m"]
        for route in case.get("routes", []):
            actual_m = route.get("actual_length_m")
            signed = _signed_deviation_pct(actual_m, target_m)
            rows.append(
                {
                    **route,
                    "origin_label": case["origin"]["label"],
                    "density_class": case["origin"]["density_class"],
                    "time_budget_min": case["time_budget_min"],
                    "route_type": case["route_type"],
                    "target_distance_m": target_m,
                    "signed_deviation_pct": _round_or_none(signed, 2),
                }
            )
    return rows


def _build_2a_diagnostics(cases):
    valid_cases = [case for case in cases if "error" not in case]
    route_types = ["one_way", "loop"]
    densities = sorted({case["origin"]["density_class"] for case in valid_cases})
    budgets = sorted({case["time_budget_min"] for case in valid_cases})
    origins = sorted({case["origin"]["label"] for case in valid_cases})

    by_density = {}
    for route_type in route_types:
        for density in densities:
            case_rows = [
                case for case in valid_cases
                if case["route_type"] == route_type
                and case["origin"]["density_class"] == density
            ]
            requested = sum(case["requested_k"] for case in case_rows)
            returned = sum(case["returned"] for case in case_rows)
            by_density[f"{density}_{route_type}"] = {
                **_summarise_signed_errors(
                    _route_error_rows(cases, route_type=route_type, density=density)
                ),
                "cases": len(case_rows),
                "requested": requested,
                "returned": returned,
                "yield_rate": _round_or_none(returned / requested if requested else None, 3),
                "zero_return_cases": sum(1 for case in case_rows if case["returned"] == 0),
            }

    by_budget = {}
    for route_type in route_types:
        for budget in budgets:
            case_rows = [
                case for case in valid_cases
                if case["route_type"] == route_type
                and case["time_budget_min"] == budget
            ]
            requested = sum(case["requested_k"] for case in case_rows)
            returned = sum(case["returned"] for case in case_rows)
            by_budget[f"{route_type}_{budget}min"] = {
                **_summarise_signed_errors(
                    _route_error_rows(cases, route_type=route_type, budget=budget)
                ),
                "cases": len(case_rows),
                "requested": requested,
                "returned": returned,
                "yield_rate": _round_or_none(returned / requested if requested else None, 3),
                "zero_return_cases": sum(1 for case in case_rows if case["returned"] == 0),
            }

    by_origin = {}
    for route_type in route_types:
        for origin_label in origins:
            case_rows = [
                case for case in valid_cases
                if case["route_type"] == route_type
                and case["origin"]["label"] == origin_label
            ]
            requested = sum(case["requested_k"] for case in case_rows)
            returned = sum(case["returned"] for case in case_rows)
            by_origin[f"{origin_label}_{route_type}"] = {
                **_summarise_signed_errors(
                    _route_error_rows(cases, route_type=route_type, origin_label=origin_label)
                ),
                "requested": requested,
                "returned": returned,
                "yield_rate": _round_or_none(returned / requested if requested else None, 3),
                "zero_return_cases": sum(1 for case in case_rows if case["returned"] == 0),
                "max_snap_distance_m": _round_or_none(
                    max([case.get("start_snap_distance_m", 0) for case in case_rows], default=0),
                    1,
                ),
            }

    loop_by_strategy = {}
    for row in _route_error_rows(cases, route_type="loop"):
        strategy = row.get("strategy_used") or "unknown"
        loop_by_strategy.setdefault(strategy, []).append(row)
    loop_by_strategy = {
        strategy: {
            **_summarise_signed_errors(rows),
            "mean_closure_gap_m": _round_or_none(
                _mean_or_none([row.get("closure_gap_m") for row in rows]), 1
            ),
            "max_closure_gap_m": _round_or_none(
                max([row.get("closure_gap_m") for row in rows if row.get("closure_gap_m") is not None], default=None),
                1,
            ),
        }
        for strategy, rows in sorted(loop_by_strategy.items())
    }

    zero_return_cases = [
        {
            "origin_label": case["origin"]["label"],
            "density_class": case["origin"]["density_class"],
            "route_type": case["route_type"],
            "generation_pipeline": case.get("generation_pipeline"),
            "time_budget_min": case["time_budget_min"],
            "target_distance_m": case["target_distance_m"],
            "start_snap_distance_m": case.get("start_snap_distance_m"),
        }
        for case in valid_cases
        if case["returned"] == 0
    ]

    return {
        "interpretation_note": (
            "Both route types are generated through the production discovery "
            "pipeline. One-way rows use controlled reachable destinations to "
            "avoid geocoding dependence; loop rows use category-based POI "
            "discovery with Fréchet diversity, Pareto fill-back, and fallback."
        ),
        "by_density_signed_error": by_density,
        "by_budget_signed_error": by_budget,
        "by_origin_signed_error": by_origin,
        "loop_by_strategy": loop_by_strategy,
        "zero_return_cases": zero_return_cases,
    }


# -- 2a: Distance Fidelity Surface -------------------------------------------


def _run_route_generation_case(origin, time_min, route_type):
    graph, start_node = _load_origin_graph(origin)
    start_snap_distance_m = _snap_distance_m(graph, start_node, origin)
    target_distance_m = PACE_M_PER_MIN * time_min
    t0 = time.time()
    generation_pipeline = None
    parsed_query = None
    controlled_destination = None

    with _maybe_silence_generators():
        if route_type == "one_way":
            generation_pipeline = "discovery_one_way_pipeline"
            controlled_destination = _select_controlled_destination(
                graph,
                start_node,
                origin,
                target_distance_m,
            )
            if controlled_destination is None:
                routes = []
            else:
                query_text = DISCOVERY_ONE_WAY_QUERY_TEMPLATE.format(
                    destination=controlled_destination["name"]
                )
                parsed_query = _build_discovery_parsed_query(
                    origin,
                    categories=DISCOVERY_TEST_CATEGORIES,
                    query_text=query_text,
                    intent="one_way",
                    destination=controlled_destination,
                )
                routes = generate_discovery_routes(
                    origin["lat"],
                    origin["lon"],
                    parsed_query,
                    time_min=time_min,
                    pace=PACE_M_PER_MIN,
                    k=K_ROUTES,
                )
        elif route_type == "loop":
            generation_pipeline = "discovery_loop_pipeline"
            parsed_query = _build_discovery_parsed_query(
                origin,
                categories=DISCOVERY_TEST_CATEGORIES,
                query_text=DISCOVERY_LOOP_QUERY_TEXT,
                intent="discover",
            )
            routes = generate_discovery_routes(
                origin["lat"],
                origin["lon"],
                parsed_query,
                time_min=time_min,
                pace=PACE_M_PER_MIN,
                k=K_ROUTES,
            )
        else:
            raise ValueError(f"Unknown route_type: {route_type}")

    route_rows = []
    for idx, route in enumerate(routes, start=1):
        actual_m = _route_length_m(route)
        props = _route_props(route)
        route_row = {
            "rank": idx,
            "actual_length_m": _round_or_none(actual_m, 1),
            "deviation_pct": _round_or_none(
                _distance_deviation_pct(actual_m, target_distance_m), 2
            ),
            "score": props.get("score"),
            "strategy_used": props.get("return_strategy")
            or props.get("strategy_used"),
            "return_strategy": props.get("return_strategy"),
            "route_type": props.get("route_type"),
            "target_poi_id": props.get("target_poi_id"),
            "target_poi_name": props.get("target_poi_name"),
            "target_poi_category": props.get("target_poi_category"),
            "poi_score": props.get("poi_score"),
            "diversity_score": props.get("diversity_score"),
            "discovery_source": route.get("discovery_source")
            or props.get("discovery_source"),
            "via_poi_count": props.get("via_poi_count"),
            "is_one_way": props.get("is_one_way"),
            "is_loop": props.get("is_loop"),
        }
        if route_type == "one_way" and controlled_destination:
            end = _last_route_coord(route)
            destination_gap_m = (
                _haversine_m(
                    controlled_destination["lat"],
                    controlled_destination["lon"],
                    end[0],
                    end[1],
                )
                if end
                else None
            )
            route_row["destination_endpoint_gap_m"] = _round_or_none(
                destination_gap_m,
                1,
            )
            route_row["budget_compliant_120pct"] = (
                actual_m <= target_distance_m * 1.20
                if actual_m is not None
                else None
            )
        if route_type == "loop":
            end = _last_route_coord(route)
            closure_gap_m = (
                _haversine_m(origin["lat"], origin["lon"], end[0], end[1])
                if end
                else None
            )
            route_row["closure_gap_m"] = _round_or_none(closure_gap_m, 1)
        route_rows.append(route_row)

    deviations = [row["deviation_pct"] for row in route_rows]
    return {
        "origin": origin,
        "time_budget_min": time_min,
        "route_type": route_type,
        "target_distance_m": round(target_distance_m, 1),
        "start_snap_distance_m": _round_or_none(start_snap_distance_m, 1),
        "generation_pipeline": generation_pipeline,
        "discovery_query_text": parsed_query.get("query_text") if parsed_query else None,
        "discovery_categories": list(DISCOVERY_TEST_CATEGORIES),
        "controlled_destination": controlled_destination,
        "requested_k": K_ROUTES,
        "returned": len(routes),
        "yield_rate": _round_or_none(len(routes) / K_ROUTES, 3),
        "mean_deviation_pct": _round_or_none(_mean_or_none(deviations), 2),
        "max_deviation_pct": _round_or_none(max(deviations), 2) if deviations else None,
        "runtime_s": _round_or_none(time.time() - t0, 3),
        "routes": route_rows,
    }


def run_2a_distance_fidelity_surface():
    print("\n[2a] Distance Fidelity Surface")
    print("=" * 60)

    cases = []
    for origin in ORIGINS:
        for time_min in TIME_BUDGETS_MIN:
            for route_type in ("one_way", "loop"):
                print(f"  {origin['label']} {time_min}min {route_type}")
                try:
                    cases.append(_run_route_generation_case(origin, time_min, route_type))
                except Exception as exc:
                    cases.append(
                        {
                            "origin": origin,
                            "time_budget_min": time_min,
                            "route_type": route_type,
                            "error": str(exc),
                        }
                    )
                    print(f"    ERROR: {exc}")

    valid = [row for row in cases if "error" not in row]
    by_origin_budget = []
    for origin in ORIGINS:
        for time_min in TIME_BUDGETS_MIN:
            rows = [
                row
                for row in valid
                if row["origin"]["label"] == origin["label"]
                and row["time_budget_min"] == time_min
            ]
            by_type = {row["route_type"]: row for row in rows}
            by_origin_budget.append(
                {
                    "origin_label": origin["label"],
                    "region": origin["region"],
                    "density_class": origin["density_class"],
                    "time_budget_min": time_min,
                    "one_way_mean_deviation_pct": by_type.get("one_way", {}).get(
                        "mean_deviation_pct"
                    ),
                    "one_way_yield": by_type.get("one_way", {}).get("returned"),
                    "one_way_generation_pipeline": by_type.get("one_way", {}).get(
                        "generation_pipeline"
                    ),
                    "loop_mean_deviation_pct": by_type.get("loop", {}).get(
                        "mean_deviation_pct"
                    ),
                    "loop_yield": by_type.get("loop", {}).get("returned"),
                    "loop_generation_pipeline": by_type.get("loop", {}).get(
                        "generation_pipeline"
                    ),
                }
            )

    by_density_route_type = {}
    for density in sorted({origin["density_class"] for origin in ORIGINS}):
        for route_type in ("one_way", "loop"):
            rows = [
                row
                for row in valid
                if row["origin"]["density_class"] == density
                and row["route_type"] == route_type
            ]
            key = f"{density}_{route_type}"
            by_density_route_type[key] = {
                "density_class": density,
                "route_type": route_type,
                "cases": len(rows),
                "mean_deviation_pct": _round_or_none(
                    _mean_or_none([row["mean_deviation_pct"] for row in rows]), 2
                ),
                "mean_yield_rate": _round_or_none(
                    _mean_or_none([row["yield_rate"] for row in rows]), 3
                ),
            }

    return {
        "time_budgets_min": TIME_BUDGETS_MIN,
        "pace_m_per_min": PACE_M_PER_MIN,
        "requested_k": K_ROUTES,
        "design_note": (
            "Both rows use the production discovery pipeline. One-way rows use "
            "controlled destination queries so the destination is reachable "
            "within the time budget without depending on external geocoding. "
            "Loop rows use category-based discovery queries over "
            f"{DISCOVERY_TEST_CATEGORIES}."
        ),
        "table_origin_budget": by_origin_budget,
        "by_density_route_type": by_density_route_type,
        "diagnostics": _build_2a_diagnostics(cases),
        "cases": cases,
    }


# -- 2b: POI Availability by Category Density ---------------------------------


def _generate_poi_routes_for_case(origin, scored_pois, time_min, target_distance_m):
    graph, start_node = _load_origin_graph(origin)
    generated = []

    for scored in scored_pois[:POI_ROUTE_ATTEMPTS]:
        with _maybe_silence_generators():
            route = generate_poi_targeted_route(
                graph,
                start_node,
                scored["poi"],
                time_min,
                pace=PACE_M_PER_MIN,
            )
        if route is None:
            continue

        actual_m = _route_length_m(route)
        props = _route_props(route)
        generated.append(
            {
                "poi_id": scored.get("poi_id"),
                "poi_name": scored.get("poi_name"),
                "poi_category": scored.get("poi_category"),
                "poi_score": scored.get("total_score"),
                "poi_distance_from_origin_m": _round_or_none(
                    _poi_distance_m(origin, scored), 1
                ),
                "actual_length_m": _round_or_none(actual_m, 1),
                "deviation_pct": _round_or_none(
                    _distance_deviation_pct(actual_m, target_distance_m), 2
                ),
                "return_strategy": props.get("return_strategy"),
            }
        )
        if len(generated) >= K_ROUTES:
            break

    return generated


def _run_poi_category_case(origin, category_group, category_spec):
    time_min = POI_TIME_BUDGET_MIN
    target_distance_m = PACE_M_PER_MIN * time_min
    category_label = category_spec["label"]
    db_categories = list(category_spec["db_categories"])
    preferred_prefs, widened_prefs = _build_poi_preferences(
        origin, db_categories, target_distance_m
    )
    t0 = time.time()

    preferred = find_and_rank_pois(preferred_prefs, limit=POI_LIMIT)
    widened_search_triggered = False
    selected = preferred
    selected_window = "preferred_budget_window"

    if not selected:
        widened_search_triggered = True
        selected = find_and_rank_pois(widened_prefs, limit=POI_LIMIT)
        selected_window = "widened_search_window"

    generated_routes = []
    if selected:
        generated_routes = _generate_poi_routes_for_case(
            origin, selected, time_min, target_distance_m
        )

    deviations = [row["deviation_pct"] for row in generated_routes]
    return {
        "origin": origin,
        "category": category_label,
        "db_categories": db_categories,
        "fresh_db_count": category_spec.get("fresh_db_count"),
        "category_density_group": category_group,
        "time_budget_min": time_min,
        "target_distance_m": round(target_distance_m, 1),
        "preferred_window": {
            "min_distance_m": round(preferred_prefs["min_distance_m"], 1),
            "max_distance_m": round(preferred_prefs["max_distance_m"], 1),
            "pois_found": len(preferred),
        },
        "widened_window": {
            "min_distance_m": round(widened_prefs["min_distance_m"], 1),
            "max_distance_m": round(widened_prefs["max_distance_m"], 1),
            "queried": widened_search_triggered,
            "pois_found": len(selected) if widened_search_triggered else None,
        },
        "poi_found_in_budget_window": bool(preferred),
        "widened_search_triggered": widened_search_triggered,
        "matching_poi_found": bool(selected),
        "selected_window": selected_window,
        "routes_returned": len(generated_routes),
        "route_yield_rate": _round_or_none(len(generated_routes) / K_ROUTES, 3),
        "mean_route_deviation_pct": _round_or_none(_mean_or_none(deviations), 2),
        "max_route_deviation_pct": _round_or_none(max(deviations), 2)
        if deviations
        else None,
        "runtime_s": _round_or_none(time.time() - t0, 3),
        "routes": generated_routes,
    }


def run_2b_poi_availability_by_category_density():
    print("\n[2b] POI Availability by Category Density")
    print("=" * 60)

    cases = []
    for origin in ORIGINS:
        for category_group, category_specs in CATEGORY_GROUPS.items():
            for category_spec in category_specs:
                print(
                    f"  {origin['label']} {category_group}/{category_spec['label']} "
                    f"({','.join(category_spec['db_categories'])})"
                )
                try:
                    cases.append(
                        _run_poi_category_case(origin, category_group, category_spec)
                    )
                except Exception as exc:
                    cases.append(
                        {
                            "origin": origin,
                            "category": category_spec["label"],
                            "db_categories": category_spec["db_categories"],
                            "category_density_group": category_group,
                            "error": str(exc),
                        }
                    )
                    print(f"    ERROR: {exc}")

    valid = [row for row in cases if "error" not in row]
    matrix_9x3 = []
    for origin in ORIGINS:
        for category_group in CATEGORY_GROUPS:
            category_specs = _category_specs_for_group(category_group)
            rows = [
                row
                for row in valid
                if row["origin"]["label"] == origin["label"]
                and row["category_density_group"] == category_group
            ]
            matrix_9x3.append(
                {
                    "origin_label": origin["label"],
                    "region": origin["region"],
                    "density_class": origin["density_class"],
                    "category_density_group": category_group,
                    "categories": [
                        {
                            "label": spec["label"],
                            "db_categories": spec["db_categories"],
                            "fresh_db_count": spec.get("fresh_db_count"),
                        }
                        for spec in category_specs
                    ],
                    "poi_hit_rate": _round_or_none(
                        sum(1 for row in rows if row["matching_poi_found"]) / len(rows)
                        if rows
                        else None,
                        3,
                    ),
                    "budget_window_hit_rate": _round_or_none(
                        sum(1 for row in rows if row["poi_found_in_budget_window"])
                        / len(rows)
                        if rows
                        else None,
                        3,
                    ),
                    "widened_fallback_rate": _round_or_none(
                        sum(1 for row in rows if row["widened_search_triggered"])
                        / len(rows)
                        if rows
                        else None,
                        3,
                    ),
                    "mean_route_deviation_pct": _round_or_none(
                        _mean_or_none([row["mean_route_deviation_pct"] for row in rows]),
                        2,
                    ),
                }
            )

    widened_rows = [
        row
        for row in valid
        if row["widened_search_triggered"] and row["mean_route_deviation_pct"] is not None
    ]
    preferred_rows = [
        row
        for row in valid
        if not row["widened_search_triggered"] and row["mean_route_deviation_pct"] is not None
    ]

    return {
        "time_budget_min": POI_TIME_BUDGET_MIN,
        "pace_m_per_min": PACE_M_PER_MIN,
        "category_groups": CATEGORY_GROUPS,
        "design_note": (
            "Category density groups are aligned to the live fresh POI table. "
            "Categories absent from the database, such as pharmacy, are excluded; "
            "bar and pub are grouped as drinking_place because they represent the "
            "same user intent but are stored as separate DB categories."
        ),
        "matrix_9x3": matrix_9x3,
        "summary": {
            "cases": len(valid),
            "category_labels": [
                {
                    "density_group": category_group,
                    "label": spec["label"],
                    "db_categories": spec["db_categories"],
                    "fresh_db_count": spec.get("fresh_db_count"),
                }
                for category_group, spec in _all_category_specs()
            ],
            "matching_poi_hit_rate": _round_or_none(
                sum(1 for row in valid if row["matching_poi_found"]) / len(valid)
                if valid
                else None,
                3,
            ),
            "budget_window_hit_rate": _round_or_none(
                sum(1 for row in valid if row["poi_found_in_budget_window"]) / len(valid)
                if valid
                else None,
                3,
            ),
            "widened_fallback_rate": _round_or_none(
                sum(1 for row in valid if row["widened_search_triggered"]) / len(valid)
                if valid
                else None,
                3,
            ),
            "mean_deviation_preferred_window_pct": _round_or_none(
                _mean_or_none([row["mean_route_deviation_pct"] for row in preferred_rows]),
                2,
            ),
            "mean_deviation_widened_window_pct": _round_or_none(
                _mean_or_none([row["mean_route_deviation_pct"] for row in widened_rows]),
                2,
            ),
        },
        "cases": cases,
    }


# -- 2c: Loop Closure Accuracy ------------------------------------------------


def run_2c_loop_closure_accuracy(distance_surface):
    print("\n[2c] Loop Closure Accuracy")
    print("=" * 60)

    closure_rows = []
    for case in distance_surface.get("cases", []):
        if case.get("route_type") != "loop" or "error" in case:
            continue
        print(f"  {case['origin']['label']} {case['time_budget_min']}min loop closure")
        for route in case.get("routes", []):
            closure_rows.append(
                {
                    "origin": case["origin"],
                    "time_budget_min": case["time_budget_min"],
                    "generation_pipeline": case.get("generation_pipeline"),
                    "rank": route["rank"],
                    "target_distance_m": case["target_distance_m"],
                    "actual_length_m": route.get("actual_length_m"),
                    "distance_deviation_pct": route.get("deviation_pct"),
                    "closure_gap_m": route.get("closure_gap_m"),
                    "strategy_used": route.get("strategy_used"),
                }
            )

    valid = [row for row in closure_rows if "error" not in row]
    gaps = [row["closure_gap_m"] for row in valid if row["closure_gap_m"] is not None]

    by_strategy = {}
    for strategy in sorted({row.get("strategy_used") or "unknown" for row in valid}):
        rows = [(row) for row in valid if (row.get("strategy_used") or "unknown") == strategy]
        by_strategy[strategy] = {
            "routes": len(rows),
            "mean_closure_gap_m": _round_or_none(
                _mean_or_none([row["closure_gap_m"] for row in rows]), 1
            ),
            "max_closure_gap_m": _round_or_none(
                max([row["closure_gap_m"] for row in rows if row["closure_gap_m"] is not None])
                if any(row["closure_gap_m"] is not None for row in rows)
                else None,
                1,
            ),
            "share_under_50m": _round_or_none(
                sum(1 for row in rows if (row.get("closure_gap_m") or float("inf")) <= 50)
                / len(rows)
                if rows
                else None,
                3,
            ),
        }

    by_density = {}
    for density in sorted({origin["density_class"] for origin in ORIGINS}):
        rows = [row for row in valid if row["origin"]["density_class"] == density]
        by_density[density] = {
            "routes": len(rows),
            "mean_closure_gap_m": _round_or_none(
                _mean_or_none([row["closure_gap_m"] for row in rows]), 1
            ),
            "max_closure_gap_m": _round_or_none(
                max([row["closure_gap_m"] for row in rows if row["closure_gap_m"] is not None])
                if any(row["closure_gap_m"] is not None for row in rows)
                else None,
                1,
            ),
        }

    return {
        "summary": {
            "loop_routes_measured": len(valid),
            "mean_closure_gap_m": _round_or_none(_mean_or_none(gaps), 1),
            "median_closure_gap_m": _round_or_none(_median_or_none(gaps), 1),
            "max_closure_gap_m": _round_or_none(max(gaps), 1) if gaps else None,
            "share_under_50m": _round_or_none(
                sum(1 for gap in gaps if gap <= 50) / len(gaps) if gaps else None,
                3,
            ),
        },
        "by_strategy": by_strategy,
        "by_density": by_density,
        "cases": closure_rows,
    }


# -- Main ---------------------------------------------------------------------


def run():
    t0 = time.time()
    print("=" * 72)
    print("Experiment 02 - Constraint Satisfaction Evaluation")
    print("=" * 72)

    exp_2a = run_2a_distance_fidelity_surface()
    exp_2b = run_2b_poi_availability_by_category_density()
    exp_2c = run_2c_loop_closure_accuracy(exp_2a)

    out = {
        "meta": {
            "generated_at_epoch_s": round(time.time(), 3),
            "duration_s": round(time.time() - t0, 2),
            "result_path": str(RESULT_PATH),
            "notes": [
                "2a reports destination-based one-way discovery and category-based loop discovery fidelity separately.",
                "2b uses a 45 minute POI budget because the prompt did not specify a separate time budget.",
                "2c measures closure on the same loop routes generated in 2a.",
            ],
        },
        "experiment_2a_distance_fidelity_surface": exp_2a,
        "experiment_2b_poi_availability_by_category_density": exp_2b,
        "experiment_2c_loop_closure_accuracy": exp_2c,
    }

    RESULT_PATH.write_text(json.dumps(_json_safe(out), indent=2))
    print(f"\nSaved results to {RESULT_PATH}")


if __name__ == "__main__":
    run()
