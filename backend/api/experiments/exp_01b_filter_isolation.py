"""
Experiment 01b — Filter Isolation Study
========================================
Companion to exp_01_diversity_ablation.py

Where the ablation study removes one filter at a time from the full pipeline
(showing what the system loses), this experiment applies each filter
*independently* to the same raw candidate pool (showing what each filter
contributes on its own).

The key difference: in the ablation, Fréchet never fires because Jaccard
runs first and already removed those candidates. Here, Fréchet is evaluated
on a pool that Jaccard has NOT touched, so we can measure what it catches
independently — specifically routes that are geometrically parallel but
share no edges.

Design
------
Stage 1 — Raw pool generation:
    Generate a large pool of routes with NO filtering at all (no Jaccard,
    no Fréchet, no angular constraint). Collect up to RAW_POOL_SIZE routes.
    This is the shared baseline that all three filters are evaluated against.

Stage 2 — Independent filter application:
    Apply each filter to the same raw pool in isolation:

    JACCARD_ONLY:   Accept routes greedily if Jaccard similarity to all
                    previously accepted routes is below the threshold.
                    Measure the diversity of the resulting accepted set.

    FRECHET_ONLY:   Same greedy acceptance using only the Fréchet threshold.
                    This directly reveals whether Fréchet catches anything
                    Jaccard would miss — parallel-corridor routes with no
                    shared edges.

    ANGULAR_ONLY:   Re-order the raw pool by angular sector rather than
                    score order, then accept the first K without any
                    similarity filtering. Measures the diversity contribution
                    of candidate selection alone, before any path-level filter.

    NO_FILTER:      Accept the first K routes in raw score order with no
                    filtering. This is the baseline everything is compared to.

Primary metrics (same as exp_01):
    - Mean pairwise Fréchet distance of the accepted set (higher = more diverse)
    - Min pairwise Fréchet (worst-case pair — the most similar two routes)
    - Acceptance rate (routes accepted / RAW_POOL_SIZE attempted)

Secondary metric:
    - Rejection rate per filter: what fraction of the raw pool each filter rejects
    - Bearing spread of accepted routes: std deviation of bearings (angular only)

Usage:
    docker compose -f docker-compose.dev.yml exec backend \
        python api/experiments/exp_01b_filter_isolation.py

Output:
    api/experiments/results/exp_01b_filter_isolation.json
"""

import os
import sys
import django
import time
import json
import itertools
import statistics
from pathlib import Path

# ── Django bootstrap ──────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BASE_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings")
django.setup()

# ── Project imports ───────────────────────────────────────────────────────────
import networkx as nx

from api.utils.graph_cache import (
    get_simple_graph,
    get_graph_for_region,
    nearest_node_fast,
    nearest_node_for_region,
    nodes_in_radius,
    _load_region,
    _build_spatial_index,
)
from api.utils.graph import (
    astar_heuristic,
    calculate_bearing,
    calculate_jaccard_similarity,
    path_length_m,
    path_coords_lonlat,
    frechet_similarity,
    bidirectional_astar_path,
)
from api.utils.route_diversity import frechet_distance

# ── Configuration ─────────────────────────────────────────────────────────────

RESULTS_DIR = Path(__file__).parent / "results"
RESULTS_DIR.mkdir(exist_ok=True)

TEST_ORIGINS = [
    # Greater Manchester
    ("manchester_piccadilly", 53.4808, -2.2426, "greater_manchester"),
    ("didsbury_suburban",     53.4115, -2.2184, "greater_manchester"),
    ("worsley_sparse",        53.5029, -2.3884, "greater_manchester"),
    # Merseyside
    ("liverpool_centre",      53.4084, -2.9916, "merseyside"),
    ("wavertree_suburban",    53.4050, -2.9310, "merseyside"),
    ("crosby_sparse",         53.4770, -3.0330, "merseyside"),
    # Cheshire
    ("chester_centre",        53.1905, -2.8910, "cheshire"),
    ("wilmslow_suburban",     53.3290, -2.2310, "cheshire"),
    ("tarporley_sparse",      53.1680, -2.6600, "cheshire"),
]

TARGET_DISTANCES_M = [2400, 4800, 8000]

# How many raw (unfiltered) routes to generate as the shared baseline pool.
# Must be comfortably larger than K so each filter has meaningful candidates
# to accept or reject.
RAW_POOL_SIZE = 20

# Final accepted set size — what the pipeline would normally return
K = 5

# Pipeline thresholds (matching views_suggest.py constants)
DISTANCE_MIN_FACTOR    = 0.85
DISTANCE_MAX_FACTOR    = 1.15
NON_LOOP_SIMILARITY_MAX = 0.50    # Jaccard threshold
FRECHET_MIN_DISTANCE_M  = 150.0   # Fréchet threshold
MIN_ANGULAR_SEPARATION  = 30.0    # degrees, for angular filter
MAX_CANDIDATES_TO_TRY   = 200     # higher limit so the pool fills up


# ── Stage 1: Raw pool generation ──────────────────────────────────────────────

def generate_raw_pool(G, start: int, target_distance: float, pool_size: int) -> list:
    """
    Generate a pool of routes with NO diversity filtering.

    Routes are accepted purely on distance-budget compliance (lo/hi bounds).
    Candidates are tried in score order (closest to target distance first).
    Angular sector sampling is NOT applied — this ensures the pool represents
    the unordered set of all reachable routes, not a pre-selected diverse subset.

    Each route dict contains:
        coords:       [[lon, lat], ...]  GeoJSON convention
        path:         [node_id, ...]     for Jaccard computation
        length_m:     float
        bearing_deg:  float              bearing from origin to endpoint
        score:        float              |length - target| / target
    """
    lo = target_distance * DISTANCE_MIN_FACTOR
    hi = target_distance * DISTANCE_MAX_FACTOR

    start_lat = G.nodes[start]["y"]
    start_lon = G.nodes[start]["x"]

    # Collect all candidate nodes in the distance annulus
    outer_nodes = nodes_in_radius(start_lat, start_lon, hi * 1.5)
    candidates = []
    for n, d in outer_nodes:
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

    # Sort by score — best (closest to target) first
    candidates.sort(key=lambda x: x[0])

    pool = []
    tried = 0

    for score, end, bearing in candidates:
        tried += 1
        if tried > MAX_CANDIDATES_TO_TRY:
            break
        if len(pool) >= pool_size:
            break

        try:
            path = bidirectional_astar_path(
                G, start, end,
                heuristic=lambda u, v: astar_heuristic(u, v, G),
                weight="length",
            )
        except Exception:
            try:
                path = nx.astar_path(
                    G, start, end,
                    heuristic=lambda u, v: astar_heuristic(u, v, G),
                    weight="length",
                )
            except (nx.NetworkXNoPath, nx.NodeNotFound):
                continue

        length_m = path_length_m(G, path)
        if not (lo <= length_m <= hi):
            continue

        coords = path_coords_lonlat(G, path)
        pool.append({
            "coords":      coords,
            "path":        path,
            "length_m":    round(length_m, 1),
            "bearing_deg": round(bearing, 1),
            "score":       round(score, 4),
        })

    return pool


# ── Stage 2: Independent filter application ───────────────────────────────────

def apply_jaccard_only(pool: list, k: int) -> dict:
    """
    Greedily accept routes from the pool using only Jaccard edge-overlap.
    A route is accepted if its Jaccard similarity to every already-accepted
    route is below NON_LOOP_SIMILARITY_MAX.
    """
    accepted = []
    accepted_paths = []
    rejected_indices = []

    for i, route in enumerate(pool):
        if len(accepted) >= k:
            break

        max_jac = 0.0
        for existing_path in accepted_paths:
            sim = calculate_jaccard_similarity(route["path"], existing_path)
            max_jac = max(max_jac, sim)

        if max_jac <= NON_LOOP_SIMILARITY_MAX:
            accepted.append(route)
            accepted_paths.append(route["path"])
        else:
            rejected_indices.append(i)

    return {
        "accepted": accepted,
        "n_accepted": len(accepted),
        "n_rejected": len(rejected_indices),
        "rejection_rate": round(len(rejected_indices) / len(pool), 3) if pool else 0,
        "rejected_at_indices": rejected_indices,
    }


def apply_frechet_only(pool: list, k: int) -> dict:
    """
    Greedily accept routes from the pool using only Fréchet geometric distance.
    A route is accepted if its Fréchet distance to every already-accepted
    route is above FRECHET_MIN_DISTANCE_M (i.e. not too geometrically similar).

    This is the critical test: Fréchet can catch parallel-corridor routes
    that share no edges (Jaccard = 0) but trace the same spatial corridor.
    """
    accepted = []
    rejected_indices = []

    for i, route in enumerate(pool):
        if len(accepted) >= k:
            break

        too_similar = False
        for existing in accepted:
            # frechet_similarity returns True if the routes are TOO similar
            # (distance below threshold) — i.e. we should reject
            if frechet_similarity(
                route["coords"],
                existing["coords"],
                FRECHET_MIN_DISTANCE_M,
            ):
                too_similar = True
                break

        if not too_similar:
            accepted.append(route)
        else:
            rejected_indices.append(i)

    return {
        "accepted": accepted,
        "n_accepted": len(accepted),
        "n_rejected": len(rejected_indices),
        "rejection_rate": round(len(rejected_indices) / len(pool), 3) if pool else 0,
        "rejected_at_indices": rejected_indices,
    }


def apply_angular_only(pool: list, k: int) -> dict:
    """
    Select routes purely by angular sector — no path-level similarity check.

    The pool is re-ordered by sector assignment (360° / k sectors), and the
    best-scoring candidate from each sector is selected first. This measures
    what angular sampling contributes to diversity *before* any path filter
    is applied — i.e. does spreading candidates angularly produce a more
    diverse accepted set than taking the top-k by score alone?

    Crucially, unlike the full pipeline, no Jaccard or Fréchet check is
    performed after selection. This isolates the angular contribution.
    """
    if not pool:
        return {
            "accepted": [], "n_accepted": 0, "n_rejected": 0,
            "rejection_rate": 0, "rejected_at_indices": [],
        }

    sector_size = 360.0 / k
    sectors = {i: [] for i in range(k)}

    for route in pool:
        sector = int(route["bearing_deg"] / sector_size) % k
        sectors[sector].append(route)

    # Sort each sector by score (best first)
    for s in sectors.values():
        s.sort(key=lambda r: r["score"])

    # Primary: one best from each sector with minimum angular separation
    accepted = []
    used_bearings = []

    for sector_id in range(k):
        for candidate in sectors[sector_id][:10]:
            bearing = candidate["bearing_deg"]
            min_sep = float("inf")
            for ub in used_bearings:
                diff = abs(bearing - ub)
                if diff > 180:
                    diff = 360 - diff
                min_sep = min(min_sep, diff)
            if not used_bearings or min_sep >= MIN_ANGULAR_SEPARATION:
                accepted.append(candidate)
                used_bearings.append(bearing)
                break

    # Fill remaining slots from leftover candidates in score order
    accepted_set = set(id(r) for r in accepted)
    remaining = [r for r in pool if id(r) not in accepted_set]
    remaining.sort(key=lambda r: r["score"])
    for r in remaining:
        if len(accepted) >= k:
            break
        accepted.append(r)

    accepted_indices = {id(r) for r in accepted}
    rejected_indices = [i for i, r in enumerate(pool) if id(r) not in accepted_indices]

    return {
        "accepted": accepted,
        "n_accepted": len(accepted),
        "n_rejected": len(rejected_indices),
        "rejection_rate": round(len(rejected_indices) / len(pool), 3) if pool else 0,
        "rejected_at_indices": rejected_indices,
    }


def apply_no_filter(pool: list, k: int) -> dict:
    """
    Baseline: accept the first k routes in raw score order with no filtering.
    """
    accepted = pool[:k]
    rejected_indices = list(range(k, len(pool)))
    return {
        "accepted": accepted,
        "n_accepted": len(accepted),
        "n_rejected": len(rejected_indices),
        "rejection_rate": 0.0,
        "rejected_at_indices": rejected_indices,
    }


# ── Metrics ───────────────────────────────────────────────────────────────────

def _latlon(lonlat_list):
    """Convert [[lon, lat]] (GeoJSON) to [(lat, lon)] for frechet_distance()."""
    return [(lat, lon) for lon, lat in lonlat_list]


def compute_diversity_metrics(routes: list) -> dict:
    """Pairwise Fréchet and Jaccard across the accepted set."""
    n = len(routes)
    if n < 2:
        return {
            "mean_frechet_m": None,
            "min_frechet_m":  None,
            "max_frechet_m":  None,
            "mean_jaccard":   None,
            "bearing_std_deg": round(
                statistics.stdev([r["bearing_deg"] for r in routes]), 1
            ) if n > 1 else None,
            "n_routes": n,
        }

    pairs = list(itertools.combinations(range(n), 2))
    frechet_vals = []
    jaccard_vals = []

    for i, j in pairs:
        fd = frechet_distance(
            _latlon(routes[i]["coords"]),
            _latlon(routes[j]["coords"]),
        )
        frechet_vals.append(fd)

        # Jaccard requires node paths
        if "path" in routes[i] and "path" in routes[j]:
            jac = calculate_jaccard_similarity(routes[i]["path"], routes[j]["path"])
            jaccard_vals.append(jac)

    bearings = [r["bearing_deg"] for r in routes]

    return {
        "mean_frechet_m":   round(sum(frechet_vals) / len(frechet_vals), 1),
        "min_frechet_m":    round(min(frechet_vals), 1),
        "max_frechet_m":    round(max(frechet_vals), 1),
        "mean_jaccard":     round(sum(jaccard_vals) / len(jaccard_vals), 4)
                            if jaccard_vals else None,
        "bearing_std_deg":  round(statistics.stdev(bearings), 1) if len(bearings) > 1 else None,
        "n_routes": n,
    }


# ── Experiment runner ─────────────────────────────────────────────────────────

FILTERS = {
    "NO_FILTER":    apply_no_filter,
    "JACCARD_ONLY": apply_jaccard_only,
    "FRECHET_ONLY": apply_frechet_only,
    "ANGULAR_ONLY": apply_angular_only,
}


def run():
    print("=" * 60)
    print("Experiment 01b — Filter Isolation Study")
    print("=" * 60)

    for region in ("greater_manchester", "merseyside", "cheshire"):
        print(f"Loading graph: {region}")
        G = _load_region(region)
        _build_spatial_index(region)
        print(f"  {len(G.nodes):,} nodes, {len(G.edges):,} edges")
    print()

    all_results = []

    for origin_label, lat, lon, region in TEST_ORIGINS:
        G = get_graph_for_region(lat, lon)
        start_node = nearest_node_for_region(lat, lon)

        for target_m in TARGET_DISTANCES_M:
            trial_key = f"{origin_label}_{int(target_m)}m"
            print(f"\n── Trial: {trial_key} ({region}) ──")

            t0 = time.perf_counter()
            pool = generate_raw_pool(G, start_node, target_m, RAW_POOL_SIZE)
            pool_time = time.perf_counter() - t0
            print(f"  Raw pool: {len(pool)}/{RAW_POOL_SIZE} routes ({pool_time:.2f}s)")

            if len(pool) < 2:
                print(f"  Pool too small — skipping trial")
                continue

            trial_result = {
                "trial":              trial_key,
                "origin":             origin_label,
                "region":             region,
                "lat":                lat,
                "lon":                lon,
                "target_distance_m":  target_m,
                "pool_size":          len(pool),
                "pool_bearing_spread_deg": round(
                    statistics.stdev([r["bearing_deg"] for r in pool]), 1
                ) if len(pool) > 1 else None,
                "filters": {},
            }

            for filter_name, filter_fn in FILTERS.items():
                result = filter_fn(pool, K)
                metrics = compute_diversity_metrics(result["accepted"])

                trial_result["filters"][filter_name] = {
                    "n_accepted":      result["n_accepted"],
                    "n_rejected":      result["n_rejected"],
                    "rejection_rate":  result["rejection_rate"],
                    **metrics,
                }

                mf  = metrics["mean_frechet_m"]
                mj  = metrics["mean_jaccard"]
                bsd = metrics["bearing_std_deg"]
                print(
                    f"  {filter_name:<14} "
                    f"accepted={result['n_accepted']}/{len(pool)}  "
                    f"rejected={result['n_rejected']}  "
                    f"mean_frechet={str(round(mf, 1)) + 'm' if mf else 'N/A':>9}  "
                    f"mean_jaccard={str(round(mj, 3)) if mj is not None else 'N/A':>6}  "
                    f"bearing_std={str(bsd) + '°' if bsd else 'N/A':>7}"
                )

            all_results.append(trial_result)

    # ── Cross-trial summary by region and overall ─────────────────────────────
    print("\n" + "=" * 60)
    print("Summary — mean Fréchet and rejection rate by filter and region")
    print("=" * 60)

    for region in ("greater_manchester", "merseyside", "cheshire", None):
        label = region if region else "ALL REGIONS"
        region_trials = (
            [r for r in all_results if r.get("region") == region]
            if region else all_results
        )
        print(f"\n  {label}")
        for filter_name in FILTERS:
            frechet_vals = [
                r["filters"][filter_name]["mean_frechet_m"]
                for r in region_trials
                if r["filters"].get(filter_name, {}).get("mean_frechet_m") is not None
            ]
            rejection_vals = [
                r["filters"][filter_name]["rejection_rate"]
                for r in region_trials
                if filter_name in r["filters"]
            ]
            if frechet_vals:
                gm_f  = sum(frechet_vals) / len(frechet_vals)
                gm_rr = sum(rejection_vals) / len(rejection_vals) if rejection_vals else 0
                print(
                    f"    {filter_name:<14}  "
                    f"mean_frechet={gm_f:>8.1f}m  "
                    f"mean_rejection_rate={gm_rr:.1%}"
                )

    out_path = RESULTS_DIR / "exp_01b_filter_isolation.json"
    out_path.write_text(json.dumps({
        "experiment": "exp_01b_filter_isolation",
        "description": (
            "Each filter applied independently to the same raw unfiltered route "
            "pool. Tested across Greater Manchester, Merseyside, and Cheshire at "
            "three graph-density levels (city-centre / suburban / sparse) per region."
        ),
        "parameters": {
            "raw_pool_size":          RAW_POOL_SIZE,
            "k":                      K,
            "jaccard_threshold":      NON_LOOP_SIMILARITY_MAX,
            "frechet_threshold_m":    FRECHET_MIN_DISTANCE_M,
            "min_angular_separation": MIN_ANGULAR_SEPARATION,
        },
        "filters": {
            "NO_FILTER":    "Baseline — first K routes in score order, no filtering",
            "JACCARD_ONLY": "Accept if Jaccard similarity to all accepted < threshold",
            "FRECHET_ONLY": "Accept if Fréchet distance to all accepted > threshold",
            "ANGULAR_ONLY": "Select by sector/bearing spread, no path-level filter",
        },
        "trials": all_results,
    }, indent=2))
    print(f"\nResults saved → {out_path}")


if __name__ == "__main__":
    run()
