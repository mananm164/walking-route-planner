"""
Experiment 01 — Route Diversity Ablation Study
===============================================
Aim 1: Generate multiple geometrically distinct routes that offer meaningfully
different walking experiences from the same origin.

Research question:
  How much does each filtering stage (Jaccard, Fréchet, angular sector sampling)
  independently contribute to geometric diversity in the accepted route set?

Method:
  Four conditions are run on identical origin/budget pairs:
    - FULL:         Complete pipeline (angular sectors + Jaccard + Fréchet)
    - NO_JACCARD:   Angular sectors + Fréchet only  (Jaccard filter removed)
    - NO_FRECHET:   Angular sectors + Jaccard only  (Fréchet filter removed)
    - NO_ANGULAR:   Jaccard + Fréchet only          (all candidates fed in score order)

  Primary metric: mean pairwise discrete Fréchet distance (metres) across the
  accepted route set for each trial. Higher = more geometrically diverse.

  Secondary metrics: min pairwise Fréchet (worst-case pair), mean pairwise
  Jaccard similarity (lower = better), and acceptance rate (routes returned / k).

  Following Chondrogiannis et al. (2015), geometric distance between alternative
  paths is used as the primary quality measure for alternative route computation.

Usage:
  cd route-app/backend
  python api/experiments/exp_01_diversity_ablation.py

Output:
  api/experiments/results/exp_01_diversity_ablation.json
"""

import os
import sys
import django
import time
import json
import copy
import itertools
from pathlib import Path

# ── Django bootstrap ──────────────────────────────────────────────────────────
# Walk up from api/experiments/ -> api/ -> backend/ (where manage.py lives)
BASE_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BASE_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings")
django.setup()

# ── Project imports (safe after django.setup()) ───────────────────────────────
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

# ── Experiment configuration ──────────────────────────────────────────────────

RESULTS_DIR = Path(__file__).parent / "results"
RESULTS_DIR.mkdir(exist_ok=True)

# Test origins spanning all three regions and three graph-density categories
# (city-centre dense / suburban / semi-rural) per region.
# Each tuple: (label, lat, lon, region_key)
TEST_ORIGINS = [
    # Greater Manchester
    ("manchester_piccadilly",  53.4808, -2.2426, "greater_manchester"),
    ("didsbury_suburban",      53.4115, -2.2184, "greater_manchester"),
    ("worsley_sparse",         53.5029, -2.3884, "greater_manchester"),
    # Merseyside
    ("liverpool_centre",       53.4084, -2.9916, "merseyside"),
    ("wavertree_suburban",     53.4050, -2.9310, "merseyside"),
    ("crosby_sparse",          53.4770, -3.0330, "merseyside"),
    # Cheshire
    ("chester_centre",         53.1905, -2.8910, "cheshire"),
    ("wilmslow_suburban",      53.3290, -2.2310, "cheshire"),
    ("tarporley_sparse",       53.1680, -2.6600, "cheshire"),
]

# Budget in metres (roughly 30-min, 60-min and 100-min walks at 80 m/min)
TARGET_DISTANCES_M = [2400, 4800, 8000]

K = 5
MAX_CANDIDATES_TO_TRY = 150
DISTANCE_MIN_FACTOR = 0.85
DISTANCE_MAX_FACTOR = 1.15
NON_LOOP_SIMILARITY_MAX = 0.50   # Jaccard threshold (original)
FRECHET_MIN_DISTANCE_M = 150.0   # Fréchet threshold (original)
MIN_ANGULAR_SEPARATION = 30.0    # degrees
CANDIDATES_PER_SECTOR = 5


# ── Core: stripped-down route generator with ablation flags ──────────────────
#
# This replicates the filtering logic from generate_non_loop_routes() in
# views_suggest.py but accepts boolean flags to disable each stage independently.
# No HTTP layer, no Django request objects — pure function.

def _generate_routes_ablation(
    G,
    start: int,
    target_distance: float,
    k: int,
    skip_jaccard: bool = False,
    skip_frechet: bool = False,
    skip_angular: bool = False,
) -> list:
    """
    Generate up to k non-loop routes with selective filter ablation.

    Args:
        G:               Simplified DiGraph from graph_cache
        start:           Start node ID (from nearest_node_fast)
        target_distance: Desired route length in metres
        k:               Number of routes to return
        skip_jaccard:    If True, disable Jaccard edge-overlap filter
        skip_frechet:    If True, disable Fréchet geometric-similarity filter
        skip_angular:    If True, skip sector-based angular diversity selection
                         (candidates are fed in raw score order instead)

    Returns:
        List of route dicts, each containing:
          - coords: list of [lon, lat] pairs  (lonlat, matching GeoJSON convention)
          - length_m: float
          - jaccard_to_prev: list of Jaccard similarities to each accepted route
    """
    lo = target_distance * DISTANCE_MIN_FACTOR
    hi = target_distance * DISTANCE_MAX_FACTOR

    start_lat = G.nodes[start]["y"]
    start_lon = G.nodes[start]["x"]

    # Step 1 — collect candidate nodes within the distance annulus
    outer_nodes = nodes_in_radius(start_lat, start_lon, hi * 1.5)
    scored = []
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
        score = abs(h - target_distance)
        scored.append((score, n, bearing))

    if not scored:
        return []

    scored.sort(key=lambda x: x[0])

    # Step 2 — candidate selection: angular sectors vs raw score order
    if skip_angular:
        # No sector logic — just use candidates in score order as-is
        diverse_candidates = scored
    else:
        sector_size = 360.0 / k
        sectors = {i: [] for i in range(k)}
        for candidate in scored:
            bearing = candidate[2]
            sector = int(bearing / sector_size) % k
            sectors[sector].append(candidate)

        primary_candidates = []
        used_bearings = []

        for sector_id in range(k):
            sector_candidates = sorted(sectors[sector_id], key=lambda x: x[0])
            for candidate in sector_candidates[:CANDIDATES_PER_SECTOR]:
                bearing = candidate[2]
                min_sep = float("inf")
                for ub in used_bearings:
                    diff = abs(bearing - ub)
                    if diff > 180:
                        diff = 360 - diff
                    min_sep = min(min_sep, diff)
                if not used_bearings or min_sep >= MIN_ANGULAR_SEPARATION:
                    primary_candidates.append(candidate)
                    used_bearings.append(bearing)
                    break

        if not primary_candidates:
            primary_candidates = [sectors[i][0] for i in range(k) if sectors[i]]

        primary_set = set(id(c) for c in primary_candidates)
        backup_candidates = [
            c for sid in range(k)
            for c in sectors[sid]
            if id(c) not in primary_set
        ]
        backup_candidates.sort(key=lambda x: x[0])
        diverse_candidates = primary_candidates + backup_candidates

    # Step 3 — pathfinding + filtering
    accepted_routes = []
    accepted_paths = []
    tried = 0

    for candidate_data in diverse_candidates:
        tried += 1
        if tried > MAX_CANDIDATES_TO_TRY:
            break

        _, end, bearing = candidate_data

        # Bidirectional A* (falls back to unidirectional on failure)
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

        # ── Jaccard filter ────────────────────────────────────────────────────
        jaccard_to_prev = []
        if not skip_jaccard:
            max_jac = 0.0
            for existing_path in accepted_paths:
                sim = calculate_jaccard_similarity(path, existing_path)
                jaccard_to_prev.append(round(sim, 4))
                max_jac = max(max_jac, sim)
            if max_jac > NON_LOOP_SIMILARITY_MAX:
                continue
        else:
            # Still record Jaccard for measurement even though we don't filter on it
            for existing_path in accepted_paths:
                sim = calculate_jaccard_similarity(path, existing_path)
                jaccard_to_prev.append(round(sim, 4))

        # ── Fréchet filter ────────────────────────────────────────────────────
        coords = path_coords_lonlat(G, path)
        if not skip_frechet:
            too_similar = False
            for accepted_route in accepted_routes:
                if frechet_similarity(
                    coords,
                    accepted_route["coords"],
                    FRECHET_MIN_DISTANCE_M,
                ):
                    too_similar = True
                    break
            if too_similar:
                continue

        accepted_routes.append({
            "coords": coords,
            "length_m": round(length_m, 1),
            "bearing_deg": round(bearing, 1),
            "jaccard_to_prev": jaccard_to_prev,
        })
        accepted_paths.append(path)

        if len(accepted_routes) >= k:
            break

    return accepted_routes


# ── Metrics ───────────────────────────────────────────────────────────────────

def _latlon_coords(lonlat_list):
    """Convert [[lon, lat], ...] (GeoJSON) to [(lat, lon), ...] for frechet_distance()."""
    return [(lat, lon) for lon, lat in lonlat_list]


def compute_metrics(routes: list) -> dict:
    """
    Compute pairwise diversity metrics across the accepted route set.

    Returns:
        dict with:
          mean_frechet_m:   mean pairwise Fréchet distance (primary metric)
          min_frechet_m:    worst-case (most similar) pair
          max_frechet_m:    best-case (most different) pair
          mean_jaccard:     mean pairwise Jaccard edge-overlap (lower = better)
          n_routes:         number of routes actually returned
          pairwise_details: per-pair breakdown for the full results file
    """
    n = len(routes)
    if n < 2:
        return {
            "mean_frechet_m": None,
            "min_frechet_m": None,
            "max_frechet_m": None,
            "mean_jaccard": None,
            "n_routes": n,
            "pairwise_details": [],
        }

    pairs = list(itertools.combinations(range(n), 2))
    pairwise = []

    for i, j in pairs:
        coords_i = _latlon_coords(routes[i]["coords"])
        coords_j = _latlon_coords(routes[j]["coords"])

        fd = frechet_distance(coords_i, coords_j)

        # Jaccard between the two bearing/length representations — we need
        # the original node paths but they are not stored. Use the Jaccard
        # values recorded during generation for route j against its predecessors.
        # For pairs not captured there (i > 0, j > i+1) we record None.
        jac = None
        if j < len(routes) and (j - i - 1) < len(routes[j].get("jaccard_to_prev", [])):
            jac = routes[j]["jaccard_to_prev"][i]

        pairwise.append({
            "pair": (i, j),
            "frechet_m": round(fd, 1),
            "jaccard": jac,
        })

    frechet_vals = [p["frechet_m"] for p in pairwise]
    jaccard_vals = [p["jaccard"] for p in pairwise if p["jaccard"] is not None]

    return {
        "mean_frechet_m": round(sum(frechet_vals) / len(frechet_vals), 1),
        "min_frechet_m":  round(min(frechet_vals), 1),
        "max_frechet_m":  round(max(frechet_vals), 1),
        "mean_jaccard":   round(sum(jaccard_vals) / len(jaccard_vals), 4) if jaccard_vals else None,
        "n_routes": n,
        "pairwise_details": pairwise,
    }


# ── Experiment runner ─────────────────────────────────────────────────────────

CONDITIONS = {
    "FULL":        dict(skip_jaccard=False, skip_frechet=False, skip_angular=False),
    "NO_JACCARD":  dict(skip_jaccard=True,  skip_frechet=False, skip_angular=False),
    "NO_FRECHET":  dict(skip_jaccard=False, skip_frechet=True,  skip_angular=False),
    "NO_ANGULAR":  dict(skip_jaccard=False, skip_frechet=False, skip_angular=True),
}


def run():
    print("=" * 60)
    print("Experiment 01 — Route Diversity Ablation")
    print("=" * 60)

    # Pre-load all three regional graphs so the first trial per region
    # doesn't pay the pickle-load cost mid-experiment.
    for region in ("greater_manchester", "merseyside", "cheshire"):
        print(f"Loading graph: {region}")
        G = _load_region(region)
        _build_spatial_index(region)
        print(f"  {len(G.nodes):,} nodes, {len(G.edges):,} edges")
    print()

    all_results = []

    for origin_label, lat, lon, region in TEST_ORIGINS:
        # Load the correct regional graph for this origin
        G = get_graph_for_region(lat, lon)
        start_node = nearest_node_for_region(lat, lon)

        for target_m in TARGET_DISTANCES_M:
            trial_key = f"{origin_label}_{int(target_m)}m"
            print(f"\n── Trial: {trial_key} ({region}) ──")

            trial_results = {
                "trial": trial_key,
                "origin": origin_label,
                "region": region,
                "lat": lat,
                "lon": lon,
                "target_distance_m": target_m,
                "conditions": {},
            }

            for condition_name, flags in CONDITIONS.items():
                t0 = time.perf_counter()
                routes = _generate_routes_ablation(
                    G, start_node, target_m, K, **flags
                )
                elapsed = time.perf_counter() - t0

                metrics = compute_metrics(routes)
                metrics["elapsed_s"] = round(elapsed, 3)

                trial_results["conditions"][condition_name] = metrics

                mf = metrics["mean_frechet_m"]
                nr = metrics["n_routes"]
                print(
                    f"  {condition_name:<12} "
                    f"routes={nr}/{K}  "
                    f"mean_frechet={mf if mf is not None else 'N/A':>8}m  "
                    f"({elapsed:.2f}s)"
                )

            all_results.append(trial_results)

    # ── Aggregate summary — by region and overall ─────────────────────────────
    print("\n" + "=" * 60)
    print("Summary — mean Fréchet by condition and region")
    print("=" * 60)

    for region in ("greater_manchester", "merseyside", "cheshire"):
        region_trials = [r for r in all_results if r.get("region") == region]
        print(f"\n  {region}")
        for condition_name in CONDITIONS:
            vals = [
                r["conditions"][condition_name]["mean_frechet_m"]
                for r in region_trials
                if r["conditions"][condition_name]["mean_frechet_m"] is not None
            ]
            if vals:
                print(f"    {condition_name:<12}  mean = {sum(vals)/len(vals):.1f}m  (n={len(vals)})")

    print("\n  ALL REGIONS")
    for condition_name in CONDITIONS:
        vals = [
            r["conditions"][condition_name]["mean_frechet_m"]
            for r in all_results
            if r["conditions"][condition_name]["mean_frechet_m"] is not None
        ]
        if vals:
            print(f"    {condition_name:<12}  grand mean = {sum(vals)/len(vals):.1f}m  (n={len(vals)})")

    # ── Save ──────────────────────────────────────────────────────────────────
    output = {
        "experiment": "exp_01_diversity_ablation",
        "description": (
            "Ablation study: contribution of each filtering stage to route "
            "geometric diversity, measured by mean pairwise discrete Fréchet "
            "distance (Chondrogiannis et al., 2015). Tested across Greater "
            "Manchester, Merseyside, and Cheshire at three graph-density "
            "levels (city-centre / suburban / sparse) per region."
        ),
        "conditions": {
            name: {**flags, "description": _condition_description(name)}
            for name, flags in CONDITIONS.items()
        },
        "k": K,
        "trials": all_results,
    }

    out_path = RESULTS_DIR / "exp_01_diversity_ablation.json"
    out_path.write_text(json.dumps(output, indent=2))
    print(f"\nResults saved → {out_path}")


def _condition_description(name: str) -> str:
    return {
        "FULL":       "Complete pipeline: angular sector sampling + Jaccard filter + Fréchet filter",
        "NO_JACCARD": "Angular sectors + Fréchet only — Jaccard edge-overlap filter disabled",
        "NO_FRECHET": "Angular sectors + Jaccard only — Fréchet geometric filter disabled",
        "NO_ANGULAR": "Jaccard + Fréchet only — candidates selected by score order, no sector sampling",
    }[name]


if __name__ == "__main__":
    run()
