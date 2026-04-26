"""
Experiment 01f - Production Discovery Diversity Benchmark
=========================================================

Purpose
-------
Experiment 01a measures the diversity filters by reimplementing the
non-loop suggestion pipeline from views_suggest.py with ablation switches.
This companion experiment runs the production discovery pipeline itself
(`generate_discovery_routes`) on the same nine origins and three target
distances, so the report can distinguish:

  * filter-level diversity behaviour in the lower-level suggestion pipeline;
  * user-facing diversity behaviour after POI targeting, discovery Fréchet
    filtering, Pareto selection, and fill-back.

This file only adds an experiment and does not modify production code.

Usage
-----
  docker compose -f docker-compose.dev.yml exec backend \
      python api/experiments/exp_01f_discovery_diversity.py

Output
------
  api/experiments/results/exp_01f_discovery_diversity.json
"""

from __future__ import annotations

import contextlib
import json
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
from api.utils.discovery_routes import generate_discovery_routes
from api.utils.graph import haversine_m
from api.utils.route_diversity import frechet_distance


RESULTS_DIR = Path(__file__).parent / "results"
RESULTS_DIR.mkdir(exist_ok=True)
RESULT_PATH = RESULTS_DIR / "exp_01f_discovery_diversity.json"

PACE_M_PER_MIN = 80.0
K_ROUTES = 5
TARGET_DISTANCES_M = [2400, 4800, 8000]
DISCOVERY_CATEGORIES = ["cafe", "restaurant", "park"]
DISCOVERY_QUERY_TEXT = "cafes restaurants and parks near me"
QUIET_GENERATORS = True

TEST_ORIGINS = [
    {
        "label": "manchester_piccadilly",
        "region": "greater_manchester",
        "density_class": "dense",
        "lat": 53.4808,
        "lon": -2.2426,
    },
    {
        "label": "didsbury_suburban",
        "region": "greater_manchester",
        "density_class": "suburban",
        "lat": 53.4115,
        "lon": -2.2184,
    },
    {
        "label": "worsley_sparse",
        "region": "greater_manchester",
        "density_class": "sparse",
        "lat": 53.5029,
        "lon": -2.3884,
    },
    {
        "label": "liverpool_centre",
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


@contextlib.contextmanager
def maybe_silence_generators():
    if not QUIET_GENERATORS:
        yield
        return
    with open(os.devnull, "w") as sink:
        old_stdout = sys.stdout
        try:
            sys.stdout = sink
            yield
        finally:
            sys.stdout = old_stdout


def mean_or_none(values):
    clean = [v for v in values if v is not None]
    return statistics.mean(clean) if clean else None


def round_or_none(value, digits=1):
    return round(value, digits) if value is not None else None


def route_coords_latlon(route):
    coords = route.get("coords")
    if coords:
        return [(float(lat), float(lon)) for lat, lon in coords]

    geom = route.get("geometry", {})
    lonlat = geom.get("coordinates", [])
    return [(float(lat), float(lon)) for lon, lat in lonlat]


def route_length_m(route):
    props = route.get("properties", {})
    for key in ("total_length_m", "distance", "path_distance_m"):
        if props.get(key) is not None:
            return float(props[key])
        if route.get(key) is not None:
            return float(route[key])

    coords = route_coords_latlon(route)
    return sum(
        haversine_m(a[0], a[1], b[0], b[1])
        for a, b in zip(coords, coords[1:])
    )


def route_set_metrics(routes, target_distance_m):
    frechet_vals = []
    pairwise = []
    coords_by_route = [route_coords_latlon(route) for route in routes]

    for i in range(len(coords_by_route)):
        for j in range(i + 1, len(coords_by_route)):
            fd = frechet_distance(coords_by_route[i], coords_by_route[j])
            frechet_vals.append(fd)
            pairwise.append({"pair": [i, j], "frechet_m": round(fd, 1)})

    lengths = [route_length_m(route) for route in routes]
    deviations = [
        abs(length - target_distance_m) / target_distance_m * 100.0
        for length in lengths
    ]
    diversity_scores = [
        route.get("diversity_score")
        or route.get("properties", {}).get("diversity_score")
        for route in routes
    ]
    poi_scores = [
        route.get("poi_score")
        or route.get("properties", {}).get("poi_score")
        for route in routes
    ]

    return {
        "n_routes": len(routes),
        "route_yield": round(len(routes) / K_ROUTES, 3),
        "mean_frechet_m": round_or_none(mean_or_none(frechet_vals), 1),
        "min_frechet_m": round_or_none(min(frechet_vals), 1) if frechet_vals else None,
        "max_frechet_m": round_or_none(max(frechet_vals), 1) if frechet_vals else None,
        "mean_length_m": round_or_none(mean_or_none(lengths), 1),
        "mean_deviation_pct": round_or_none(mean_or_none(deviations), 2),
        "mean_diversity_score": round_or_none(mean_or_none(diversity_scores), 3),
        "mean_poi_score": round_or_none(mean_or_none(poi_scores), 2),
        "pairwise_details": pairwise,
    }


def build_parsed_query(origin):
    return {
        "intent": "discover",
        "query_text": DISCOVERY_QUERY_TEXT,
        "categories": list(DISCOVERY_CATEGORIES),
        "suggested_categories": [],
        "attributes": [],
        "negated_categories": [],
        "negated_attributes": [],
        "seen_poi_ids": [],
        "seen_destination_stops": [],
        "reference_point": (origin["lat"], origin["lon"]),
        "timing": None,
        "max_distance_m": None,
        "include_multi_poi": False,
    }


def run_case(origin, target_distance_m):
    time_min = target_distance_m / PACE_M_PER_MIN
    parsed_query = build_parsed_query(origin)
    t0 = time.time()
    with maybe_silence_generators():
        routes = generate_discovery_routes(
            origin["lat"],
            origin["lon"],
            parsed_query,
            time_min=time_min,
            pace=PACE_M_PER_MIN,
            k=K_ROUTES,
        )

    metrics = route_set_metrics(routes, target_distance_m)
    return {
        "trial": f"{origin['label']}_{target_distance_m}m",
        "origin": origin,
        "target_distance_m": target_distance_m,
        "time_budget_min": round(time_min, 1),
        "query_text": DISCOVERY_QUERY_TEXT,
        "categories": list(DISCOVERY_CATEGORIES),
        "elapsed_s": round(time.time() - t0, 3),
        **metrics,
    }


def summarise_trials(trials):
    def rows_where(key, value):
        return [row for row in trials if row["origin"][key] == value]

    overall = {
        "trials": len(trials),
        "requested_routes": len(trials) * K_ROUTES,
        "returned_routes": sum(row["n_routes"] for row in trials),
        "mean_routes_per_trial": round_or_none(
            mean_or_none([row["n_routes"] for row in trials]), 2
        ),
        "mean_route_yield": round_or_none(
            mean_or_none([row["route_yield"] for row in trials]), 3
        ),
        "mean_frechet_m": round_or_none(
            mean_or_none([row["mean_frechet_m"] for row in trials]), 1
        ),
        "mean_min_frechet_m": round_or_none(
            mean_or_none([row["min_frechet_m"] for row in trials]), 1
        ),
        "mean_deviation_pct": round_or_none(
            mean_or_none([row["mean_deviation_pct"] for row in trials]), 2
        ),
    }

    by_region = {}
    for region in sorted({row["origin"]["region"] for row in trials}):
        rows = rows_where("region", region)
        by_region[region] = {
            "trials": len(rows),
            "returned_routes": sum(row["n_routes"] for row in rows),
            "requested_routes": len(rows) * K_ROUTES,
            "mean_frechet_m": round_or_none(
                mean_or_none([row["mean_frechet_m"] for row in rows]), 1
            ),
            "mean_route_yield": round_or_none(
                mean_or_none([row["route_yield"] for row in rows]), 3
            ),
        }

    by_density = {}
    for density in sorted({row["origin"]["density_class"] for row in trials}):
        rows = rows_where("density_class", density)
        by_density[density] = {
            "trials": len(rows),
            "returned_routes": sum(row["n_routes"] for row in rows),
            "requested_routes": len(rows) * K_ROUTES,
            "mean_frechet_m": round_or_none(
                mean_or_none([row["mean_frechet_m"] for row in rows]), 1
            ),
            "mean_route_yield": round_or_none(
                mean_or_none([row["route_yield"] for row in rows]), 3
            ),
        }

    by_origin = {}
    for label in sorted({row["origin"]["label"] for row in trials}):
        rows = [row for row in trials if row["origin"]["label"] == label]
        by_origin[label] = {
            "trials": len(rows),
            "returned_routes": sum(row["n_routes"] for row in rows),
            "requested_routes": len(rows) * K_ROUTES,
            "mean_frechet_m": round_or_none(
                mean_or_none([row["mean_frechet_m"] for row in rows]), 1
            ),
            "mean_route_yield": round_or_none(
                mean_or_none([row["route_yield"] for row in rows]), 3
            ),
        }

    return {
        "overall": overall,
        "by_region": by_region,
        "by_density": by_density,
        "by_origin": by_origin,
    }


def load_exp01_full_baseline():
    baseline_path = RESULTS_DIR / "exp_01_diversity_ablation.json"
    if not baseline_path.exists():
        return None

    data = json.loads(baseline_path.read_text())
    rows = []
    for trial in data.get("trials", []):
        metrics = trial.get("conditions", {}).get("FULL", {})
        rows.append(
            {
                "origin": trial["origin"],
                "region": trial["region"],
                "target_distance_m": trial["target_distance_m"],
                "n_routes": metrics.get("n_routes", 0),
                "mean_frechet_m": metrics.get("mean_frechet_m"),
            }
        )

    return {
        "source": str(baseline_path),
        "note": (
            "Baseline is Experiment 01a FULL, which replicates the "
            "views_suggest non-loop diversity pipeline rather than "
            "production discovery mode."
        ),
        "returned_routes": sum(row["n_routes"] for row in rows),
        "requested_routes": len(rows) * data.get("k", K_ROUTES),
        "mean_routes_per_trial": round_or_none(
            mean_or_none([row["n_routes"] for row in rows]), 2
        ),
        "mean_frechet_m": round_or_none(
            mean_or_none([row["mean_frechet_m"] for row in rows]), 1
        ),
    }


def run():
    print("=" * 72)
    print("Experiment 01f - Production Discovery Diversity Benchmark")
    print("=" * 72)
    trials = []
    for origin in TEST_ORIGINS:
        for target_distance_m in TARGET_DISTANCES_M:
            print(f"  {origin['label']} {target_distance_m}m")
            try:
                trials.append(run_case(origin, target_distance_m))
            except Exception as exc:
                trials.append(
                    {
                        "trial": f"{origin['label']}_{target_distance_m}m",
                        "origin": origin,
                        "target_distance_m": target_distance_m,
                        "error": str(exc),
                        "n_routes": 0,
                        "route_yield": 0.0,
                    }
                )
                print(f"    ERROR: {exc}")

    valid = [row for row in trials if "error" not in row]
    out = {
        "experiment": "01f_production_discovery_diversity",
        "description": (
            "Production discovery-mode diversity benchmark using category "
            "queries over cafes, restaurants and parks. This complements "
            "Experiment 01a, which isolates lower-level suggestion filters."
        ),
        "parameters": {
            "k": K_ROUTES,
            "pace_m_per_min": PACE_M_PER_MIN,
            "target_distances_m": TARGET_DISTANCES_M,
            "time_budgets_min": [d / PACE_M_PER_MIN for d in TARGET_DISTANCES_M],
            "categories": DISCOVERY_CATEGORIES,
            "query_text": DISCOVERY_QUERY_TEXT,
        },
        "summary": summarise_trials(valid),
        "comparison_baseline_exp01a_full": load_exp01_full_baseline(),
        "trials": trials,
    }
    RESULT_PATH.write_text(json.dumps(out, indent=2))

    overall = out["summary"]["overall"]
    baseline = out["comparison_baseline_exp01a_full"] or {}
    print("\nSummary")
    print(
        f"  Discovery: mean Frechet={overall['mean_frechet_m']}m, "
        f"routes={overall['returned_routes']}/{overall['requested_routes']}, "
        f"mean routes/trial={overall['mean_routes_per_trial']}"
    )
    if baseline:
        print(
            f"  Exp01a FULL baseline: mean Frechet={baseline['mean_frechet_m']}m, "
            f"routes={baseline['returned_routes']}/{baseline['requested_routes']}, "
            f"mean routes/trial={baseline['mean_routes_per_trial']}"
        )
    print(f"\nWrote {RESULT_PATH}")


if __name__ == "__main__":
    run()
