"""
Experiment 01c — Parallel Corridor Search
==========================================
Aim: Determine whether the Fréchet filter catches route pairs that Jaccard
misses — specifically routes that share few or no edges (low Jaccard) but
trace geometrically similar corridors through adjacent streets (low Fréchet).

This is the "parallel-corridor" failure mode described by Chondrogiannis et al.
(2015): two routes on parallel streets one block apart can have Jaccard ≈ 0
but be perceptually identical to a walker. Jaccard cannot detect this;
Fréchet can.

Research question:
  Does this failure mode exist in practice in the Greater Manchester,
  Merseyside, and Cheshire graphs? If so, at which Fréchet threshold does
  it first appear, and in which urban contexts?

Method:
  For each test origin:
    1. Generate a large unfiltered pool of routes (up to POOL_SIZE)
    2. Compute all pairwise Jaccard + raw Fréchet distance
    3. Classify each pair into one of four quadrants:
         Q1 — low Jaccard, low Fréchet  → PARALLEL CORRIDOR (Fréchet catches, Jaccard misses)
         Q2 — low Jaccard, high Fréchet → genuinely diverse (both agree: accept)
         Q3 — high Jaccard, low Fréchet → overlapping + similar (both would reject)
         Q4 — high Jaccard, high Fréchet→ edge overlap but different shape (rare)
    4. For each Fréchet threshold [50, 100, 150, 250, 500m], count Q1 pairs
       (the ones Fréchet catches that Jaccard misses)
    5. Save the top-3 Q1 examples per origin as GeoJSON for visualisation

Origins chosen for parallel-corridor likelihood:
  - Dense grid street patterns (city centres) where two routes can run
    one block apart with entirely different edges
  - Constrained chokepoint areas (peninsulas, canal corridors, ring roads)
    where multiple routes funnel through the same spatial band
  - Locations that showed high unfiltered Jaccard in exp_01b (indicating
    route clustering in score-ranked candidates)

Thresholds tested: [50, 100, 150, 250, 500] metres
  150m is the production threshold in views_suggest.py.
  The others establish whether the production threshold is well-calibrated.

Output:
  api/experiments/results/exp_01c_parallel_corridor_search.json
    — full pairwise analysis, quadrant counts, threshold breakdown
  api/experiments/results/exp_01c_examples/
    — GeoJSON files for the best Q1 examples found (one per origin)
      suitable for direct import into geojson.io or QGIS

Usage:
  docker compose -f docker-compose.dev.yml exec backend \\
      python api/experiments/exp_01c_parallel_corridor_search.py
"""

import os
import sys
import django
import json
import itertools
import time
from pathlib import Path

# ── Django bootstrap ──────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BASE_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings")
django.setup()

# ── Project imports ───────────────────────────────────────────────────────────
import networkx as nx

from api.utils.graph_cache import (
    get_graph_for_region,
    nearest_node_for_region,
    nodes_in_radius,
    _load_region,
    _build_spatial_index,
)
from api.utils.graph import (
    astar_heuristic,
    calculate_bearing,
    path_length_m,
    path_coords_lonlat,
    calculate_jaccard_similarity,
    bidirectional_astar_path,
    frechet_similarity,
)
from api.utils.route_diversity import frechet_distance

# ── Configuration ─────────────────────────────────────────────────────────────

RESULTS_DIR = Path(__file__).parent / "results"
EXAMPLES_DIR = RESULTS_DIR / "exp_01c_examples"
RESULTS_DIR.mkdir(exist_ok=True)
EXAMPLES_DIR.mkdir(exist_ok=True)

# Fréchet thresholds to test (metres). 150m is production value.
FRECHET_THRESHOLDS = [50, 100, 150, 250, 500]

# Jaccard threshold below which a pair is considered "topologically distinct"
JACCARD_LOW = 0.10

# Pipeline distance bounds
DISTANCE_MIN_FACTOR = 0.85
DISTANCE_MAX_FACTOR = 1.15

# How many routes to generate per origin (larger pool = more pairs to test)
POOL_SIZE = 50
MAX_CANDIDATES = 400   # candidate nodes to scan before stopping

# Origins chosen specifically for parallel-corridor likelihood.
# Rationale per origin is documented inline.
TEST_ORIGINS = [
    # ── Greater Manchester ────────────────────────────────────────────────────
    # Piccadilly: dense Victorian grid, many parallel N-S and E-W street pairs
    ("manchester_piccadilly",   53.4808, -2.2426, "greater_manchester", 2400,
     "Dense Victorian grid — parallel N-S streets (Oldham St/Lever St corridor)"),

    # Deansgate: constrained by river Irwell to west, canal to south
    # Routes must pass through narrow chokepoints — prime parallel-corridor area
    ("manchester_deansgate",    53.4770, -2.2490, "greater_manchester", 3200,
     "Canal/river chokepoint — routes funnelled into same spatial band"),

    # Salford: grid streets near MediaCityUK, canal corridor
    ("salford_mediacity",       53.4727, -2.2984, "greater_manchester", 3200,
     "Canal corridor — Bridgewater Way forces route clustering"),

    # ── Merseyside ────────────────────────────────────────────────────────────
    # Liverpool city centre: tight grid, very high route density
    # exp_01b showed near-zero Jaccard rejection here — natural diversity
    # but testing whether Fréchet still finds corridor pairs
    ("liverpool_centre",        53.4084, -2.9916, "merseyside", 2400,
     "Liverpool grid — tight street spacing, high candidate density"),

    # Wavertree: exp_01b showed mean_jaccard=0.385 at 8000m — heavy clustering
    # Most likely Merseyside origin to contain parallel corridors
    ("wavertree_suburban",      53.4050, -2.9310, "merseyside", 4800,
     "Suburban Merseyside — exp_01b showed high route clustering at this budget"),

    # Birkenhead: peninsula geography forces routes along limited corridors
    ("birkenhead_peninsula",    53.3930, -3.0140, "merseyside", 3200,
     "Peninsula constraint — limited exit routes create corridor clustering"),

    # ── Cheshire ─────────────────────────────────────────────────────────────
    # Chester city centre: walled city with limited entry/exit points
    # exp_01b showed mean_jaccard=0.691 at 8000m — extreme clustering
    ("chester_centre",          53.1905, -2.8910, "cheshire", 4800,
     "Walled city — exp_01b showed jaccard=0.691, highest in dataset"),

    # Chester at longer budget: forces routes outside walls into ring road band
    ("chester_centre_long",     53.1905, -2.8910, "cheshire", 8000,
     "Chester 8km — routes forced into ring road / river Dee corridor"),

    # Tarporley: exp_01b showed jaccard=0.375 at 8000m — rural corridor clustering
    ("tarporley_sparse",        53.1680, -2.6600, "cheshire", 8000,
     "Rural Cheshire — limited road network forces corridor reuse"),

    # Warrington: post-industrial grid + canal, constrained by motorway
    ("warrington_centre",       53.3900, -2.5970, "cheshire", 4800,
     "Canal + motorway constraints — routes funnelled along limited corridors"),
]


# ── Pool generation ───────────────────────────────────────────────────────────

def generate_pool(G, start: int, target_distance: float, pool_size: int) -> list:
    """
    Generate an unfiltered pool of routes from start node.
    No Jaccard, Fréchet, or angular filtering — pure distance compliance.
    Candidates tried in score order (closest to target first).
    """
    lo = target_distance * DISTANCE_MIN_FACTOR
    hi = target_distance * DISTANCE_MAX_FACTOR

    start_lat = G.nodes[start]["y"]
    start_lon = G.nodes[start]["x"]

    outer = nodes_in_radius(start_lat, start_lon, hi * 1.5)
    candidates = sorted(
        [
            (abs(astar_heuristic(start, n, G) - target_distance), n,
             calculate_bearing(G, start, n))
            for n, d in outer
            if n != start
            and d.get("y") is not None
            and lo * 0.5 <= astar_heuristic(start, n, G) <= hi * 1.5
        ],
        key=lambda x: x[0],
    )

    pool = []
    for score, end, bearing in candidates[:MAX_CANDIDATES]:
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
            "coords":      coords,       # [[lon, lat], ...]
            "path":        path,         # [node_id, ...]
            "length_m":    round(length_m, 1),
            "bearing_deg": round(bearing, 1),
        })

    return pool


# ── Pairwise analysis ─────────────────────────────────────────────────────────

def analyse_pairs(pool: list) -> list:
    """
    Compute Jaccard similarity and raw Fréchet distance for every route pair.
    Returns list of dicts sorted by Fréchet distance ascending (most similar first).
    """
    results = []
    for i, j in itertools.combinations(range(len(pool)), 2):
        jac = calculate_jaccard_similarity(pool[i]["path"], pool[j]["path"])
        fd  = frechet_distance(
            [(lat, lon) for lon, lat in pool[i]["coords"]],
            [(lat, lon) for lon, lat in pool[j]["coords"]],
        )
        results.append({
            "i": i, "j": j,
            "jaccard":    round(jac, 4),
            "frechet_m":  round(fd, 1),
        })

    results.sort(key=lambda x: x["frechet_m"])
    return results


def classify_quadrant(jac: float, fd: float, frechet_thresh: float) -> str:
    """
    Q1: low Jaccard + low Fréchet  → parallel corridor (Fréchet catches, Jaccard misses)
    Q2: low Jaccard + high Fréchet → genuinely diverse
    Q3: high Jaccard + low Fréchet → overlapping + similar (both filters catch)
    Q4: high Jaccard + high Fréchet→ edge overlap but spatially different
    """
    low_jac = jac < JACCARD_LOW
    low_fd  = fd  < frechet_thresh
    if low_jac and low_fd:
        return "Q1_parallel_corridor"
    elif low_jac and not low_fd:
        return "Q2_genuinely_diverse"
    elif not low_jac and low_fd:
        return "Q3_overlapping_similar"
    else:
        return "Q4_overlap_different_shape"


def threshold_breakdown(pairs: list, pool: list) -> dict:
    """
    For each Fréchet threshold, count Q1-Q4 pairs and return the best Q1 example.
    """
    breakdown = {}
    for thresh in FRECHET_THRESHOLDS:
        counts = {
            "Q1_parallel_corridor":    0,
            "Q2_genuinely_diverse":    0,
            "Q3_overlapping_similar":  0,
            "Q4_overlap_different_shape": 0,
        }
        q1_examples = []

        for p in pairs:
            q = classify_quadrant(p["jaccard"], p["frechet_m"], thresh)
            counts[q] += 1
            if q == "Q1_parallel_corridor":
                q1_examples.append(p)

        # q1_examples already sorted by frechet_m (closest pair first)
        best_q1 = q1_examples[:3] if q1_examples else []

        breakdown[thresh] = {
            "counts":      counts,
            "q1_found":    len(q1_examples),
            "best_q1":     best_q1,
        }

    return breakdown


# ── GeoJSON export ────────────────────────────────────────────────────────────

def save_geojson_example(
    pool: list,
    pair: dict,
    origin_label: str,
    thresh: int,
    rank: int,
):
    """
    Save a route pair as a GeoJSON FeatureCollection for visualisation.
    Each route is a separate Feature with properties showing jac/fd.
    """
    i, j = pair["i"], pair["j"]
    features = []

    for idx, color, label in [(i, "#e74c3c", "Route A"), (j, "#3498db", "Route B")]:
        features.append({
            "type": "Feature",
            "geometry": {
                "type": "LineString",
                "coordinates": pool[idx]["coords"],
            },
            "properties": {
                "label":      label,
                "color":      color,
                "length_m":   pool[idx]["length_m"],
                "bearing_deg": pool[idx]["bearing_deg"],
                "jaccard_with_pair":  pair["jaccard"],
                "frechet_m_with_pair": pair["frechet_m"],
                "frechet_threshold_m": thresh,
            },
        })

    fc = {"type": "FeatureCollection", "features": features}
    fname = f"{origin_label}_thresh{thresh}m_rank{rank}.geojson"
    path = EXAMPLES_DIR / fname
    path.write_text(json.dumps(fc, indent=2))
    return str(path)


# ── Main runner ───────────────────────────────────────────────────────────────

def run():
    print("=" * 60)
    print("Experiment 01c — Parallel Corridor Search")
    print("=" * 60)

    # Pre-load all regions
    for region in ("greater_manchester", "merseyside", "cheshire"):
        print(f"Loading graph: {region}")
        G = _load_region(region)
        _build_spatial_index(region)
        print(f"  {len(G.nodes):,} nodes, {len(G.edges):,} edges")
    print()

    all_results = []
    # Track whether ANY Q1 pair was found across the whole experiment
    any_q1_found = False

    for origin_label, lat, lon, region, target_m, rationale in TEST_ORIGINS:
        print(f"\n── {origin_label} ({region}, {target_m}m) ──")
        print(f"   {rationale}")

        G = get_graph_for_region(lat, lon)
        start = nearest_node_for_region(lat, lon)

        t0 = time.perf_counter()
        pool = generate_pool(G, start, target_m, POOL_SIZE)
        pool_time = time.perf_counter() - t0

        n_pairs = len(pool) * (len(pool) - 1) // 2
        print(f"   Pool: {len(pool)} routes ({pool_time:.2f}s) → {n_pairs} pairs")

        if len(pool) < 2:
            print("   Pool too small — skipping")
            continue

        # Compute all pairwise metrics
        t1 = time.perf_counter()
        pairs = analyse_pairs(pool)
        pair_time = time.perf_counter() - t1

        low_jac_count = sum(1 for p in pairs if p["jaccard"] < JACCARD_LOW)
        print(f"   Pairs computed ({pair_time:.2f}s)")
        print(f"   Low-Jaccard pairs (jac < {JACCARD_LOW}): {low_jac_count}/{len(pairs)}")

        # Threshold breakdown
        breakdown = threshold_breakdown(pairs, pool)

        print(f"\n   {'Thresh':>8}  {'Total rej':>10}  {'Q1 (parallel)':>14}  {'Q2 (diverse)':>13}  {'Q3 (overlap+sim)':>17}")
        for thresh in FRECHET_THRESHOLDS:
            bd   = breakdown[thresh]
            q1   = bd["counts"]["Q1_parallel_corridor"]
            q2   = bd["counts"]["Q2_genuinely_diverse"]
            q3   = bd["counts"]["Q3_overlapping_similar"]
            total_rejected = q1 + q3
            marker = " ◄ PRODUCTION" if thresh == 150 else ""
            print(f"   {thresh:>7}m  {total_rejected:>10}  {q1:>14}  {q2:>13}  {q3:>17}{marker}")

            if q1 > 0:
                any_q1_found = True
                ex = bd["best_q1"][0]
                print(f"            Best Q1: routes {ex['i']},{ex['j']}  "
                      f"jac={ex['jaccard']:.4f}  fd={ex['frechet_m']:.1f}m")

        # Save GeoJSON for best Q1 at 150m (production threshold)
        # Fall back to 250m then 500m if none found at 150m
        saved_examples = []
        for thresh in [150, 250, 500]:
            q1_examples = breakdown[thresh]["best_q1"]
            if q1_examples:
                for rank, ex in enumerate(q1_examples[:3], start=1):
                    fpath = save_geojson_example(pool, ex, origin_label, thresh, rank)
                    saved_examples.append(fpath)
                    print(f"   Saved GeoJSON: {Path(fpath).name}")
                break

        if not saved_examples:
            print("   No Q1 (parallel corridor) pairs found at any threshold")

        all_results.append({
            "origin":         origin_label,
            "region":         region,
            "lat":            lat,
            "lon":            lon,
            "target_m":       target_m,
            "rationale":      rationale,
            "pool_size":      len(pool),
            "n_pairs":        len(pairs),
            "low_jac_pairs":  low_jac_count,
            "threshold_breakdown": {
                str(k): {
                    "counts":   v["counts"],
                    "q1_found": v["q1_found"],
                    "best_q1":  v["best_q1"][:3],
                }
                for k, v in breakdown.items()
            },
            "saved_examples": saved_examples,
        })

    # ── Global summary ────────────────────────────────────────────────────────
    print("\n" + "=" * 60)
    print("Global summary — Q1 (parallel corridor) pairs found")
    print("=" * 60)
    print(f"\n{'Origin':<30}  {'@50m':>5}  {'@100m':>6}  {'@150m':>6}  {'@250m':>6}  {'@500m':>6}")
    for r in all_results:
        bd = r["threshold_breakdown"]
        counts = [bd[str(t)]["q1_found"] for t in FRECHET_THRESHOLDS]
        marker = "  ◄" if any(c > 0 for c in counts) else ""
        print(f"  {r['origin']:<28}  "
              + "  ".join(f"{c:>6}" for c in counts)
              + marker)

    if not any_q1_found:
        print("\n  *** No parallel corridor pairs found at any threshold ***")
        print("  This indicates the parallel-corridor failure mode is empirically")
        print("  absent in the test corpus. Fréchet provides theoretical coverage")
        print("  but does not fire on real routes generated from these graphs.")
    else:
        print("\n  Parallel corridor pairs found — see GeoJSON examples in:")
        print(f"  {EXAMPLES_DIR}")

    # ── Verdict ───────────────────────────────────────────────────────────────
    print("\n" + "=" * 60)
    print("Verdict on Fréchet filter at 150m production threshold")
    print("=" * 60)
    total_q1_at_150 = sum(
        r["threshold_breakdown"]["150"]["q1_found"] for r in all_results
    )
    total_q1_at_500 = sum(
        r["threshold_breakdown"]["500"]["q1_found"] for r in all_results
    )
    print(f"  Q1 pairs at 150m (production): {total_q1_at_150}")
    print(f"  Q1 pairs at 500m (relaxed):    {total_q1_at_500}")
    if total_q1_at_150 == 0 and total_q1_at_500 == 0:
        print("\n  CONCLUSION: The parallel-corridor failure mode does not occur")
        print("  in routes generated from the Greater Manchester, Merseyside,")
        print("  and Cheshire graphs at the tested origins and budgets.")
        print("  The Fréchet filter provides a theoretically sound geometric")
        print("  backstop but its empirical contribution in this system is zero.")
        print("  This is attributable to graph topology: in these UK street")
        print("  networks, routes that share few edges are also geometrically")
        print("  well-separated, unlike the dense American-style grids where")
        print("  the parallel-corridor problem was originally characterised.")
    elif total_q1_at_150 == 0 and total_q1_at_500 > 0:
        print("\n  CONCLUSION: Parallel-corridor pairs exist but only at > 150m")
        print("  separation. The production threshold is too tight to catch them.")
        print(f"  Relaxing to 250m or 500m would give Fréchet meaningful work.")
    else:
        print(f"\n  CONCLUSION: Fréchet at 150m catches {total_q1_at_150} parallel-")
        print("  corridor pairs that Jaccard misses. See GeoJSON examples.")

    # ── Save full results ──────────────────────────────────────────────────────
    out_path = RESULTS_DIR / "exp_01c_parallel_corridor_search.json"
    out_path.write_text(json.dumps({
        "experiment":    "exp_01c_parallel_corridor_search",
        "description":   (
            "Searches for route pairs where Jaccard similarity is low (routes "
            "share few edges) but Fréchet distance is also low (routes trace "
            "geometrically similar corridors). These Q1 pairs represent the "
            "parallel-corridor failure mode that Fréchet is designed to catch "
            "but Jaccard cannot detect."
        ),
        "parameters": {
            "jaccard_low_threshold":  JACCARD_LOW,
            "frechet_thresholds_m":   FRECHET_THRESHOLDS,
            "production_threshold_m": 150,
            "pool_size":              POOL_SIZE,
        },
        "quadrant_definitions": {
            "Q1": "low Jaccard + low Fréchet — parallel corridor (Fréchet catches, Jaccard misses)",
            "Q2": "low Jaccard + high Fréchet — genuinely diverse (both filters agree: accept)",
            "Q3": "high Jaccard + low Fréchet — overlapping + similar (both filters would reject)",
            "Q4": "high Jaccard + high Fréchet — edge overlap but spatially different",
        },
        "origins":  all_results,
        "verdict": {
            "q1_at_production_150m": total_q1_at_150,
            "q1_at_relaxed_500m":    total_q1_at_500,
        },
    }, indent=2))
    print(f"\nFull results saved → {out_path}")


if __name__ == "__main__":
    run()
