"""
Experiment 01d — Corridor-Constrained Fréchet Contribution
============================================================
Aim: Demonstrate that Fréchet filtering catches geometrically similar
routes on parallel streets when candidates are constrained to a narrow
angular sector — simulating the real-world scenario where angular
sampling has been exhausted in most directions (e.g. due to
seen_poi_ids depletion or POI-constrained mode where all matching
POIs cluster in one direction).

Hypothesis:
  When candidates are restricted to a ±20° bearing window, multiple
  routes target nearby endpoints along parallel streets in the same
  corridor. These routes share few edges (low Jaccard) but trace
  geometrically similar paths (low Fréchet). The Fréchet filter
  should reject these; Jaccard alone should not.

Method:
  For each test origin and bearing direction:
    1. Generate a pool of routes constrained to a narrow angular band
    2. Apply three filter configurations:
       a) JACCARD_ONLY  — Jaccard ≤ 0.5, no Fréchet
       b) FRECHET_ONLY  — Fréchet ≥ 150m, no Jaccard
       c) BOTH          — Jaccard ≤ 0.5 then Fréchet ≥ 150m (production)
    3. For each accepted set, compute all pairwise metrics
    4. Record cases where BOTH ≠ JACCARD_ONLY (Fréchet caught something
       Jaccard missed)

Origins: Dense city centres where parallel streets are 50-150m apart.
Bearings: Chosen per origin to target known parallel-street corridors.

Usage:
  docker compose -f docker-compose.dev.yml exec backend \
      python api/experiments/exp_01d_corridor_constrained.py
"""

import os
import sys
import django
import json
import itertools
import time
import math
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
    path_to_edges,
)
from api.utils.route_diversity import frechet_distance

# ── Configuration ─────────────────────────────────────────────────────────────

RESULTS_DIR = Path(__file__).parent / "results"
EXAMPLES_DIR = RESULTS_DIR / "exp_01d_examples"
RESULTS_DIR.mkdir(exist_ok=True)
EXAMPLES_DIR.mkdir(exist_ok=True)

# Production thresholds (from views_suggest.py)
JACCARD_THRESHOLD = 0.5
FRECHET_THRESHOLD_M = 150.0

# Distance bounds
DISTANCE_MIN_FACTOR = 0.85
DISTANCE_MAX_FACTOR = 1.15

# Corridor constraint: ± this many degrees from target bearing
CORRIDOR_HALF_WIDTH_DEG = 20.0

# Pool generation limits
MAX_CANDIDATES_SCAN = 500
POOL_TARGET = 30

# Test configurations: (label, lat, lon, region, target_m, bearing, rationale)
# Bearings chosen to target known parallel-street corridors
TEST_CONFIGS = [
    # ── Manchester city centre ────────────────────────────────────────────
    # NE corridor: Oldham St / Lever St / Great Ancoats St — parallel N-S streets
    ("mcr_ne_ancoats",    53.4808, -2.2426, "greater_manchester", 2400,  45,
     "NE toward Ancoats: Oldham St / Lever St / Great Ancoats St parallel corridor"),
    # N corridor: Cheetham Hill Rd / Bury New Rd — parallel radials
    ("mcr_n_cheetham",    53.4808, -2.2426, "greater_manchester", 3200,   0,
     "N toward Cheetham Hill: parallel radial roads ~120m apart"),
    # S corridor: Oxford Rd / Wilmslow Rd — classic student corridor
    ("mcr_s_oxford_rd",   53.4808, -2.2426, "greater_manchester", 4800, 190,
     "S toward Fallowfield: Oxford Rd / Wilmslow Rd / Upper Brook St"),
    # E corridor: Ashton Old Rd / Ashton New Rd
    ("mcr_e_ashton",      53.4808, -2.2426, "greater_manchester", 4800,  90,
     "E toward Openshaw: Ashton Old Rd / Ashton New Rd ~200m apart"),
    # Deansgate: W toward Salford — constrained by Irwell
    ("mcr_w_salford",     53.4808, -2.2426, "greater_manchester", 2400, 270,
     "W toward Salford: Deansgate / Liverpool Rd / Chapel St corridor"),

    # ── Liverpool city centre ─────────────────────────────────────────────
    # NE corridor: London Rd / Prescot St — parallel into Kensington
    ("liv_ne_kensington",  53.4084, -2.9916, "merseyside", 3200,  50,
     "NE toward Kensington: London Rd / Prescot St parallel corridor"),
    # S corridor: Park Rd / Aigburth Rd
    ("liv_s_aigburth",     53.4084, -2.9916, "merseyside", 4800, 180,
     "S toward Aigburth: Park Rd / Aigburth Rd ~150m apart"),
    # N corridor: Scotland Rd / Great Homer St
    ("liv_n_everton",      53.4084, -2.9916, "merseyside", 2400,   5,
     "N toward Everton: Scotland Rd / Great Homer St parallel"),

    # ── Chester ───────────────────────────────────────────────────────────
    # E corridor out of walled city: Hoole Rd / Christleton Rd
    ("chester_e_hoole",    53.1905, -2.8910, "cheshire", 3200,  80,
     "E toward Hoole: parallel routes through/around city walls"),
    # S corridor: Handbridge — limited crossings of River Dee
    ("chester_s_handbridge", 53.1905, -2.8910, "cheshire", 2400, 190,
     "S toward Handbridge: river Dee creates corridor constraint"),

    # ── Short-distance city centre (more parallel streets per unit distance) ─
    ("mcr_short_ne",       53.4808, -2.2426, "greater_manchester", 1600,  40,
     "Short NE: tight grid, maximum parallel-street density"),
    ("mcr_short_se",       53.4808, -2.2426, "greater_manchester", 1600, 140,
     "Short SE: Piccadilly / London Rd corridor"),
    ("liv_short_e",        53.4084, -2.9916, "merseyside", 1600,  90,
     "Short E: Liverpool grid, tight street spacing"),
]


# ── Utility ───────────────────────────────────────────────────────────────────

def bearing_in_corridor(bearing, target_bearing, half_width):
    """Check if bearing is within ±half_width of target_bearing (handles wraparound)."""
    diff = abs(bearing - target_bearing)
    if diff > 180:
        diff = 360 - diff
    return diff <= half_width


def generate_corridor_pool(G, start, target_distance, target_bearing):
    """
    Generate routes constrained to a narrow angular corridor.
    No diversity filtering — pure distance + bearing compliance.
    """
    lo = target_distance * DISTANCE_MIN_FACTOR
    hi = target_distance * DISTANCE_MAX_FACTOR

    start_lat = G.nodes[start]["y"]
    start_lon = G.nodes[start]["x"]

    outer = nodes_in_radius(start_lat, start_lon, hi * 1.5)

    # Filter to corridor and sort by distance accuracy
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
        score = abs(h - target_distance)
        candidates.append((score, n, bearing))

    candidates.sort(key=lambda x: x[0])

    pool = []
    for score, end, bearing in candidates[:MAX_CANDIDATES_SCAN]:
        if len(pool) >= POOL_TARGET:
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
        })

    return pool


def greedy_filter(pool, use_jaccard, use_frechet, max_routes=5):
    """
    Greedy sequential filter (same order as production pipeline).
    Returns list of indices into pool of accepted routes.
    """
    accepted_idx = []

    for i, route in enumerate(pool):
        reject = False

        for j in accepted_idx:
            existing = pool[j]

            # Jaccard check
            if use_jaccard:
                jac = calculate_jaccard_similarity(route["path"], existing["path"])
                if jac > JACCARD_THRESHOLD:
                    reject = True
                    break

            # Fréchet check
            if use_frechet:
                coords_i = [(lat, lon) for lon, lat in route["coords"]]
                coords_j = [(lat, lon) for lon, lat in existing["coords"]]
                fd = frechet_distance(coords_i, coords_j)
                if fd < FRECHET_THRESHOLD_M:
                    reject = True
                    break

        if not reject:
            accepted_idx.append(i)
            if len(accepted_idx) >= max_routes:
                break

    return accepted_idx


def compute_pairwise(pool, indices):
    """Compute all pairwise Jaccard + Fréchet for accepted routes."""
    pairs = []
    for a, b in itertools.combinations(indices, 2):
        jac = calculate_jaccard_similarity(pool[a]["path"], pool[b]["path"])
        coords_a = [(lat, lon) for lon, lat in pool[a]["coords"]]
        coords_b = [(lat, lon) for lon, lat in pool[b]["coords"]]
        fd = frechet_distance(coords_a, coords_b)
        pairs.append({
            "i": a, "j": b,
            "jaccard": round(jac, 4),
            "frechet_m": round(fd, 1),
        })
    return pairs


def save_geojson_pair(pool, idx_a, idx_b, label, jac, fd):
    """Save a route pair as GeoJSON for visualisation."""
    features = []
    for idx, color, name in [(idx_a, "#e74c3c", "Route A"), (idx_b, "#3498db", "Route B")]:
        features.append({
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": pool[idx]["coords"]},
            "properties": {
                "label": name,
                "color": color,
                "length_m": pool[idx]["length_m"],
                "bearing_deg": pool[idx]["bearing_deg"],
                "jaccard": jac,
                "frechet_m": fd,
            },
        })
    fc = {"type": "FeatureCollection", "features": features}
    fname = f"{label}.geojson"
    path = EXAMPLES_DIR / fname
    path.write_text(json.dumps(fc, indent=2))
    return str(path)


# ── Main runner ───────────────────────────────────────────────────────────────

def run():
    print("=" * 70)
    print("Experiment 01d — Corridor-Constrained Fréchet Contribution")
    print("=" * 70)

    # Pre-load regions
    for region in ("greater_manchester", "merseyside", "cheshire"):
        print(f"Loading graph: {region}")
        G = _load_region(region)
        _build_spatial_index(region)
        print(f"  {len(G.nodes):,} nodes, {len(G.edges):,} edges")
    print()

    all_results = []
    frechet_caught_total = 0

    for label, lat, lon, region, target_m, bearing, rationale in TEST_CONFIGS:
        print(f"\n── {label} (bearing={bearing}°, {target_m}m) ──")
        print(f"   {rationale}")

        G = get_graph_for_region(lat, lon)
        start = nearest_node_for_region(lat, lon)

        # Generate corridor-constrained pool
        t0 = time.perf_counter()
        pool = generate_corridor_pool(G, start, target_m, bearing)
        pool_time = time.perf_counter() - t0
        print(f"   Pool: {len(pool)} routes in ±{CORRIDOR_HALF_WIDTH_DEG}° corridor ({pool_time:.2f}s)")

        if len(pool) < 2:
            print("   Pool too small — skipping")
            all_results.append({
                "label": label, "region": region, "target_m": target_m,
                "bearing": bearing, "pool_size": len(pool),
                "skipped": True, "rationale": rationale,
            })
            continue

        # Apply three filter configurations
        jac_only_idx     = greedy_filter(pool, use_jaccard=True,  use_frechet=False)
        fre_only_idx     = greedy_filter(pool, use_jaccard=False, use_frechet=True)
        both_idx         = greedy_filter(pool, use_jaccard=True,  use_frechet=True)
        no_filter_idx    = list(range(min(5, len(pool))))

        # Compute pairwise metrics for each
        jac_pairs  = compute_pairwise(pool, jac_only_idx)
        fre_pairs  = compute_pairwise(pool, fre_only_idx)
        both_pairs = compute_pairwise(pool, both_idx)
        nf_pairs   = compute_pairwise(pool, no_filter_idx)

        def summarise(pairs, indices):
            if not pairs:
                return {"n": len(indices), "mean_frechet": None, "min_frechet": None,
                        "mean_jaccard": None, "min_jaccard": None}
            return {
                "n":             len(indices),
                "mean_frechet":  round(sum(p["frechet_m"] for p in pairs) / len(pairs), 1),
                "min_frechet":   round(min(p["frechet_m"] for p in pairs), 1),
                "mean_jaccard":  round(sum(p["jaccard"]   for p in pairs) / len(pairs), 4),
                "max_jaccard":   round(max(p["jaccard"]   for p in pairs), 4),
                "indices":       indices,
                "pairs":         pairs,
            }

        result = {
            "label":       label,
            "region":      region,
            "lat":         lat,
            "lon":         lon,
            "target_m":    target_m,
            "bearing":     bearing,
            "rationale":   rationale,
            "pool_size":   len(pool),
            "corridor_width_deg": CORRIDOR_HALF_WIDTH_DEG * 2,
            "NO_FILTER":    summarise(nf_pairs,   no_filter_idx),
            "JACCARD_ONLY": summarise(jac_pairs,  jac_only_idx),
            "FRECHET_ONLY": summarise(fre_pairs,  fre_only_idx),
            "BOTH":         summarise(both_pairs, both_idx),
        }

        # Detect Fréchet contribution: BOTH accepted fewer than JACCARD_ONLY
        # or BOTH has higher min_frechet than JACCARD_ONLY
        jac_n = result["JACCARD_ONLY"]["n"]
        both_n = result["BOTH"]["n"]
        jac_min_f = result["JACCARD_ONLY"]["min_frechet"]
        both_min_f = result["BOTH"]["min_frechet"]

        frechet_contributed = False

        if both_n < jac_n:
            frechet_contributed = True
            print(f"   ★ FRÉCHET CAUGHT: Jaccard accepted {jac_n}, Both accepted {both_n}")
            print(f"     Fréchet rejected {jac_n - both_n} route(s) Jaccard missed")
        elif both_min_f is not None and jac_min_f is not None and both_min_f > jac_min_f:
            frechet_contributed = True
            print(f"   ★ FRÉCHET IMPROVED: min Fréchet rose from {jac_min_f}m to {both_min_f}m")
        elif set(both_idx) != set(jac_only_idx):
            frechet_contributed = True
            print(f"   ★ FRÉCHET CHANGED SET: different routes accepted")

        result["frechet_contributed"] = frechet_contributed

        if frechet_contributed:
            frechet_caught_total += 1
            # Find a pair that Jaccard accepted but Fréchet rejected
            jac_set = set(jac_only_idx)
            both_set = set(both_idx)
            rejected_by_frechet = jac_set - both_set

            if rejected_by_frechet:
                # Find the rejected route's closest pair (lowest Fréchet with an accepted route)
                for rej_idx in rejected_by_frechet:
                    for acc_idx in both_set:
                        jac = calculate_jaccard_similarity(pool[rej_idx]["path"], pool[acc_idx]["path"])
                        coords_r = [(lat, lon) for lon, lat in pool[rej_idx]["coords"]]
                        coords_a = [(lat, lon) for lon, lat in pool[acc_idx]["coords"]]
                        fd = frechet_distance(coords_r, coords_a)
                        if fd < FRECHET_THRESHOLD_M:
                            geojson_path = save_geojson_pair(
                                pool, acc_idx, rej_idx, f"{label}_frechet_catch",
                                round(jac, 4), round(fd, 1)
                            )
                            result["example_geojson"] = geojson_path
                            print(f"     Example: routes {acc_idx},{rej_idx} "
                                  f"jac={jac:.4f} fd={fd:.1f}m")
                            print(f"     Saved: {Path(geojson_path).name}")
                            break
                    else:
                        continue
                    break

        if not frechet_contributed:
            print(f"   Jaccard={jac_n}, Both={both_n}, min_frechet: jac={jac_min_f} both={both_min_f}")

        # Summary line
        print(f"   NO_FILTER:    n={result['NO_FILTER']['n']}, min_fd={result['NO_FILTER']['min_frechet']}, mean_jac={result['NO_FILTER']['mean_jaccard']}")
        print(f"   JACCARD_ONLY: n={jac_n}, min_fd={jac_min_f}, mean_jac={result['JACCARD_ONLY']['mean_jaccard']}")
        print(f"   FRECHET_ONLY: n={result['FRECHET_ONLY']['n']}, min_fd={result['FRECHET_ONLY']['min_frechet']}, mean_jac={result['FRECHET_ONLY']['mean_jaccard']}")
        print(f"   BOTH:         n={both_n}, min_fd={both_min_f}, mean_jac={result['BOTH']['mean_jaccard']}")

        all_results.append(result)

    # ── Summary ───────────────────────────────────────────────────────────────
    print("\n" + "=" * 70)
    print(f"SUMMARY: Fréchet contributed in {frechet_caught_total}/{len(all_results)} corridor tests")
    print("=" * 70)

    for r in all_results:
        if r.get("skipped"):
            print(f"  {r['label']:<30} SKIPPED (pool={r['pool_size']})")
            continue
        marker = " ★" if r.get("frechet_contributed") else ""
        jac_n = r["JACCARD_ONLY"]["n"]
        both_n = r["BOTH"]["n"]
        jac_min = r["JACCARD_ONLY"]["min_frechet"]
        both_min = r["BOTH"]["min_frechet"]
        print(f"  {r['label']:<30} pool={r['pool_size']:>2}  "
              f"Jac={jac_n} Both={both_n}  "
              f"min_fd: Jac={jac_min}→Both={both_min}{marker}")

    # ── Save results ──────────────────────────────────────────────────────────
    out_path = RESULTS_DIR / "exp_01d_corridor_constrained.json"

    # Clean pairs from results for JSON serialisation (keep summary only)
    for r in all_results:
        for key in ("NO_FILTER", "JACCARD_ONLY", "FRECHET_ONLY", "BOTH"):
            if key in r and isinstance(r[key], dict):
                r[key].pop("indices", None)  # keep pairs for analysis

    out_path.write_text(json.dumps({
        "experiment": "exp_01d_corridor_constrained",
        "description": (
            "Tests Fréchet filter contribution when candidates are constrained "
            "to a narrow angular corridor (±20°), simulating directional depletion "
            "from seen_poi_ids or POI clustering. In this scenario, multiple routes "
            "target nearby endpoints on parallel streets, creating the low-Jaccard "
            "low-Fréchet pairs that the Fréchet filter is designed to catch."
        ),
        "parameters": {
            "jaccard_threshold": JACCARD_THRESHOLD,
            "frechet_threshold_m": FRECHET_THRESHOLD_M,
            "corridor_half_width_deg": CORRIDOR_HALF_WIDTH_DEG,
            "pool_target": POOL_TARGET,
            "distance_factors": [DISTANCE_MIN_FACTOR, DISTANCE_MAX_FACTOR],
        },
        "summary": {
            "total_tests": len(all_results),
            "frechet_contributed": frechet_caught_total,
            "contribution_rate": round(frechet_caught_total / max(1, len(all_results)), 3),
        },
        "results": all_results,
    }, indent=2, default=str))

    print(f"\nResults saved → {out_path}")
    if frechet_caught_total > 0:
        print(f"GeoJSON examples → {EXAMPLES_DIR}")


if __name__ == "__main__":
    run()
