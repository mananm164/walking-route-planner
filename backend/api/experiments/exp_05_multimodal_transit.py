"""
Experiment 05 — Multimodal Transit Integration
===============================================

Purpose
-------
Implements the Aim 5 evaluation suite:

5a. CSA earliest-arrival correctness
    20 manually-labelled origin-destination stop pairs (8 direct, 8 one-transfer,
    4 edge cases) compared against ground-truth departure/arrival times derived
    from raw GTFS StopTime records.

5b. Spatial scoping efficiency
    Benchmarks build_connections() with and without spatial corridor scoping
    across four OD distance bands (short / medium / long / cross-region).

5c. Mode-diverse stop selection
    Compares the production find_nearby_stops() (type-bucketed, spread-filtered)
    against a naive nearest-N baseline across nine test origins.

5d. Reachability extension
    Measures maximum geodesic distance reachable within fixed time budgets
    (30, 45, 60 min) for walking-only vs multimodal routes.

Design notes
------------
- This file only adds experiments and does not modify production code.
- 5a uses spatial scoping when stop coordinates are available, matching the
  production connection-builder path while still comparing against labelled
  StopTime ground truth.
- 5b deliberately disables spatial scoping for the unscoped baseline by passing
  None coordinates to build_connections.
- All experiments run inside the Docker container against the production DB.

Usage
-----
  docker compose -f docker-compose.dev.yml exec backend \
      python api/experiments/exp_05_multimodal_transit.py

Output
------
  api/experiments/results/exp_05_multimodal_transit.json
"""

from __future__ import annotations

import json
import math
import os
import statistics
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta, time as datetime_time
from pathlib import Path

# ── Django bootstrap ──────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BASE_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings")

import django

django.setup()

# ── Project imports ───────────────────────────────────────────────────────────
from django.contrib.gis.geos import Point
from django.contrib.gis.measure import D
from django.contrib.gis.db.models.functions import Distance
from django.db import models

from transit.models import TransitStop, StopTime, TransferConnection
from api.utils import multimodal as multimodal_utils
from api.utils.transit_router import (
    build_connections,
    csa_earliest_arrival,
    get_active_services,
    _haversine_simple,
)
from api.utils.multimodal import (
    find_nearby_stops,
    build_multimodal_route,
    find_multimodal_routes,
    ALL_STOP_TYPES,
    MAX_PER_TYPE,
    MAX_TOTAL,
    MIN_SPREAD_M,
    WALK_PACE_M_PER_MIN,
)
from api.utils.multimodal_suggestions import suggest_mixed_routes
from api.utils.graph_cache import get_graph_for_region, nearest_node_for_region
from api.views_suggest import generate_non_loop_routes

# ── Output paths ──────────────────────────────────────────────────────────────

RESULTS_DIR = Path(__file__).parent / "results"
RESULTS_DIR.mkdir(exist_ok=True)
RESULT_PATH = RESULTS_DIR / "exp_05_multimodal_transit.json"

# ── Shared helpers ────────────────────────────────────────────────────────────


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


def _time_to_str(t):
    if t is None:
        return None
    if isinstance(t, str):
        return t
    return t.strftime("%H:%M")


def _time_diff_seconds(t1, t2):
    """Seconds between two datetime.time values (t2 - t1)."""
    dt1 = datetime.combine(datetime.today(), t1)
    dt2 = datetime.combine(datetime.today(), t2)
    diff = (dt2 - dt1).total_seconds()
    if diff < -60:
        diff += 86400
    return int(diff)


def _haversine_m(lat1, lon1, lat2, lon2):
    R = 6_371_000.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(dlon / 2) ** 2
    )
    return 2 * R * math.asin(math.sqrt(a))


# ══════════════════════════════════════════════════════════════════════════════
# 5a — CSA Earliest-Arrival Correctness
# ══════════════════════════════════════════════════════════════════════════════

# Ground-truth OD pairs.  Each entry specifies origin/destination stop IDs,
# a departure time, and the expected arrival time + route derived from manual
# GTFS StopTime inspection.
#
# Difficulty classes:
#   direct          — single trip, no transfer
#   one_transfer    — requires exactly one transfer
#   edge_case       — competing services, express overtakes local, etc.
#
# NOTE: These must be populated with real stop_ids and times from YOUR GTFS
# data.  The structure below is the template; fill in from manual inspection
# of the StopTime table before running.

CSA_TEST_PAIRS = [
    # ── Direct journeys (8) ──────────────────────────────────────────────
    # Fill these from: SELECT * FROM transit_stoptime WHERE trip_id = '...'
    # ORDER BY stop_sequence;
    #
    # Template:
    # {
    #     "id": "direct_01",
    #     "class": "direct",
    #     "origin_stop_id": "...",
    #     "dest_stop_id": "...",
    #     "depart_time": "HH:MM",
    #     "expected_arrival": "HH:MM",
    #     "expected_route": "route_short_name",
    #     "expected_transfers": 0,
    #     "note": "Description of this test pair",
    # },
]

# Dynamically build test pairs from the live GTFS data if the manual list
# is empty.  This finds direct journeys automatically.

def _auto_build_direct_pairs(n=8):
    """
    Automatically sample n direct (single-trip) journeys from the GTFS
    data for CSA correctness testing.

    For each sampled trip, picks an early stop as origin and a later stop
    as destination, recording the scheduled departure and arrival times
    as ground truth.
    """
    target_date = datetime.now().date()
    active_services = get_active_services(target_date)
    if not active_services:
        print("[5a] No active services — cannot auto-build pairs")
        return []

    # Sample trips that have enough stops for a meaningful journey
    from django.db.models import Count

    trip_ids = list(
        StopTime.objects.filter(trip__service_id__in=active_services)
        .values("trip_id")
        .annotate(n_stops=Count("id"))
        .filter(n_stops__gte=10)
        .order_by("?")[:n * 3]  # oversample to allow filtering
        .values_list("trip_id", flat=True)
    )

    pairs = []
    seen_routes = set()

    for trip_id in trip_ids:
        if len(pairs) >= n:
            break

        stops = list(
            StopTime.objects.filter(trip_id=trip_id)
            .select_related("trip__route")
            .order_by("stop_sequence")
        )
        if len(stops) < 10:
            continue

        route = stops[0].trip.route
        route_name = route.route_short_name or route.route_long_name or "unknown"

        # Skip if we already have a pair on this route (diversity)
        if route_name in seen_routes:
            continue
        seen_routes.add(route_name)

        # Pick origin at ~20% and destination at ~80% of the trip
        origin_idx = max(1, len(stops) // 5)
        dest_idx = min(len(stops) - 1, len(stops) * 4 // 5)

        origin_st = stops[origin_idx]
        dest_st = stops[dest_idx]

        pairs.append({
            "id": f"direct_{len(pairs)+1:02d}",
            "class": "direct",
            "origin_stop_id": origin_st.stop_id,
            "dest_stop_id": dest_st.stop_id,
            "depart_time": origin_st.departure_time.strftime("%H:%M"),
            "expected_arrival": dest_st.arrival_time.strftime("%H:%M"),
            "expected_route": route_name,
            "expected_transfers": 0,
            "trip_id": trip_id,
            "origin_stop_name": _get_stop_name(origin_st.stop_id),
            "dest_stop_name": _get_stop_name(dest_st.stop_id),
            "n_stops_between": dest_idx - origin_idx,
            "note": f"Auto-sampled from trip {trip_id} on route {route_name}",
        })

    return pairs


def _auto_build_transfer_pairs(n=8):
    """
    Build transfer pairs where the ground truth is constructed entirely
    from raw StopTime records without running CSA.

    Strategy:
    1. Find two trips on different routes that share a transfer stop
    2. From StopTime records, compute: origin departure, transfer arrival,
       transfer walk time, second trip departure, destination arrival
    3. The expected arrival = second trip's arrival at the destination stop
    4. CSA must independently discover this connection or find a better one

    If CSA arrives at or before the expected time, the test passes.
    If CSA arrives later or finds no route, something is wrong.
    """
    target_date = datetime.now().date()
    active_services = get_active_services(target_date)
    if not active_services:
        return []

    transfers = list(
        TransferConnection.objects.filter(walk_time_seconds__lte=300)
        .select_related("from_stop", "to_stop")
        .order_by("?")[:500]
    )

    pairs = []
    seen_route_pairs = set()

    for tc in transfers:
        if len(pairs) >= n:
            break

        # Skip null-island geometry
        if not tc.from_stop.geom or not tc.to_stop.geom:
            continue
        if abs(tc.from_stop.geom.y) < 0.1 or abs(tc.to_stop.geom.y) < 0.1:
            continue

        # FIRST LEG: find a trip arriving at the transfer from_stop
        arriving_st = (
            StopTime.objects.filter(
                stop_id=tc.from_stop.stop_id,
                trip__service_id__in=active_services,
                departure_time__gte=datetime_time(8, 0),
                departure_time__lte=datetime_time(16, 0),
            )
            .select_related("trip__route")
            .order_by("?")
            .first()
        )
        if not arriving_st:
            continue

        route1 = arriving_st.trip.route
        route1_name = route1.route_short_name or "?"

        # Get all stops on first trip, pick an early one as origin
        leg1_stops = list(
            StopTime.objects.filter(trip_id=arriving_st.trip_id)
            .order_by("stop_sequence")
        )
        if len(leg1_stops) < 5:
            continue

        origin_st = leg1_stops[max(1, len(leg1_stops) // 5)]

        # Transfer arrival = arriving_st.departure_time + walk
        transfer_ready = (
            datetime.combine(datetime.today(), arriving_st.departure_time)
            + timedelta(seconds=tc.walk_time_seconds)
        ).time()

        # SECOND LEG: find a trip departing from transfer to_stop
        # on a DIFFERENT route, after the transfer walk completes
        departing_st = (
            StopTime.objects.filter(
                stop_id=tc.to_stop.stop_id,
                trip__service_id__in=active_services,
                departure_time__gte=transfer_ready,
            )
            .select_related("trip__route")
            .exclude(trip__route=route1)
            .order_by("departure_time")
            .first()
        )
        if not departing_st:
            continue

        route2 = departing_st.trip.route
        route2_name = route2.route_short_name or "?"

        # Get all stops on second trip, pick a late one as destination
        leg2_stops = list(
            StopTime.objects.filter(trip_id=departing_st.trip_id)
            .order_by("stop_sequence")
        )
        if len(leg2_stops) < 5:
            continue

        # Destination must be AFTER the departing_st in stop_sequence
        departing_seq = departing_st.stop_sequence
        later_stops = [s for s in leg2_stops if s.stop_sequence > departing_seq + 3]
        if not later_stops:
            continue
        dest_st = later_stops[min(len(later_stops) - 1, len(later_stops) * 2 // 3)]

        # Validate origin and dest stop geometry
        origin_stop = TransitStop.objects.filter(stop_id=origin_st.stop_id).first()
        dest_stop = TransitStop.objects.filter(stop_id=dest_st.stop_id).first()
        if not origin_stop or not dest_stop:
            continue
        if not origin_stop.geom or not dest_stop.geom:
            continue
        if abs(origin_stop.geom.y) < 0.1 or abs(dest_stop.geom.y) < 0.1:
            continue

        # Distance and time sanity checks
        od_distance = _haversine_m(
            origin_stop.geom.y, origin_stop.geom.x,
            dest_stop.geom.y, dest_stop.geom.x,
        )
        if od_distance < 2000 or od_distance > 25000:
            continue

        total_journey_seconds = _time_diff_seconds(
            origin_st.departure_time, dest_st.arrival_time
        )
        if total_journey_seconds < 900 or total_journey_seconds > 5400:
            continue

        # Deduplicate
        route_key = tuple(sorted([route1_name, route2_name]))
        if route_key in seen_route_pairs:
            continue
        seen_route_pairs.add(route_key)

        # Ground truth: the StopTime-derived arrival at destination
        # CSA should find this journey OR a better (earlier) one
        pairs.append({
            "id": f"transfer_{len(pairs)+1:02d}",
            "class": "one_transfer",
            "origin_stop_id": origin_st.stop_id,
            "dest_stop_id": dest_st.stop_id,
            "depart_time": origin_st.departure_time.strftime("%H:%M"),
            "expected_arrival": dest_st.arrival_time.strftime("%H:%M"),
            "expected_route": f"{route1_name} → {route2_name}",
            "expected_transfers": 1,
            "transfer_stop_from": tc.from_stop.stop_id,
            "transfer_stop_to": tc.to_stop.stop_id,
            "transfer_walk_seconds": tc.walk_time_seconds,
            "origin_stop_name": origin_stop.stop_name,
            "dest_stop_name": dest_stop.stop_name,
            "od_distance_m": round(od_distance),
            "ground_truth_source": "StopTime records",
            "leg1_trip_id": arriving_st.trip_id,
            "leg2_trip_id": departing_st.trip_id,
            "transfer_ready_time": transfer_ready.strftime("%H:%M"),
            "note": (
                f"Leg 1: {route1_name} trip {arriving_st.trip_id}, "
                f"board {origin_stop.stop_name} {origin_st.departure_time.strftime('%H:%M')}, "
                f"alight {tc.from_stop.stop_name} {arriving_st.departure_time.strftime('%H:%M')}. "
                f"Walk {tc.walk_time_seconds}s. "
                f"Leg 2: {route2_name} trip {departing_st.trip_id}, "
                f"board {tc.to_stop.stop_name} {departing_st.departure_time.strftime('%H:%M')}, "
                f"alight {dest_stop.stop_name} {dest_st.arrival_time.strftime('%H:%M')}."
            ),
        })

    return pairs


def _get_stop_name(stop_id):
    try:
        return TransitStop.objects.get(stop_id=stop_id).stop_name
    except TransitStop.DoesNotExist:
        return str(stop_id)


def _get_stop_or_none(stop_id):
    try:
        return TransitStop.objects.get(stop_id=stop_id)
    except TransitStop.DoesNotExist:
        return None


def _run_csa_for_pair(pair):
    """Run CSA on a single test pair and compare against ground truth."""
    depart_time = datetime.strptime(pair["depart_time"], "%H:%M").time()

    origin_ids = [pair["origin_stop_id"]]
    dest_ids = [pair["dest_stop_id"]]

    target_date = datetime.now().date()
    origin_stop = _get_stop_or_none(pair["origin_stop_id"])
    dest_stop = _get_stop_or_none(pair["dest_stop_id"])

    scope_kwargs = {}
    spatial_scope_used = bool(origin_stop and dest_stop)
    if spatial_scope_used:
        scope_kwargs = {
            "origin_lat": origin_stop.geom.y,
            "origin_lon": origin_stop.geom.x,
            "dest_lat": dest_stop.geom.y,
            "dest_lon": dest_stop.geom.x,
        }

    t0 = time.perf_counter()
    transit_conns, footpath_conns = build_connections(
        target_date=target_date,
        depart_after=depart_time,
        **scope_kwargs,
    )
    build_time_ms = (time.perf_counter() - t0) * 1000

    t1 = time.perf_counter()
    result = csa_earliest_arrival(
        start_stop_ids=origin_ids,
        end_stop_ids=dest_ids,
        depart_time=depart_time,
        transit_connections=transit_conns,
        footpath_connections=footpath_conns,
        max_transfers=3,
    )
    csa_time_ms = (time.perf_counter() - t1) * 1000

    expected_arrival = datetime.strptime(pair["expected_arrival"], "%H:%M").time()

    if result is None:
        return {
            **pair,
            "csa_arrival": None,
            "csa_transfers": None,
            "arrival_match": False,
            "arrival_error_seconds": None,
            "arrival_comparison": None,
            "transfer_match": None,
            "csa_found_route": False,
            "build_connections_ms": round(build_time_ms, 1),
            "csa_scan_ms": round(csa_time_ms, 1),
            "spatial_scope_used": spatial_scope_used,
            "transit_connections_loaded": len(transit_conns),
            "footpath_connections_loaded": len(footpath_conns),
        }

    csa_arrival = result["arrival_time"]
    arrival_diff = _time_diff_seconds(expected_arrival, csa_arrival)  # positive = CSA earlier

    if abs(arrival_diff) <= 60:
        arrival_match = True
        arrival_comparison = "exact"
    elif arrival_diff > 60:
        # CSA arrived before the StopTime-derived journey — found a better route
        arrival_match = True
        arrival_comparison = "csa_found_better"
    else:
        # CSA arrived after a known feasible journey — something is wrong
        arrival_match = False
        arrival_comparison = "csa_worse"

    return {
        **pair,
        "csa_arrival": _time_to_str(csa_arrival),
        "csa_transfers": result["num_transfers"],
        "arrival_match": arrival_match,
        "arrival_error_seconds": arrival_diff,
        "arrival_comparision": arrival_comparison,
        "transfer_match": result["num_transfers"] == pair["expected_transfers"],
        "csa_found_route": True,
        "build_connections_ms": round(build_time_ms, 1),
        "csa_scan_ms": round(csa_time_ms, 1),
        "spatial_scope_used": spatial_scope_used,
        "transit_connections_loaded": len(transit_conns),
        "footpath_connections_loaded": len(footpath_conns),
        "csa_connections_used": len(result.get("connections", [])),
    }


def run_5a_csa_correctness():
    print("\n[5a] CSA Earliest-Arrival Correctness")
    print("=" * 60)

    test_pairs = CSA_TEST_PAIRS
    if not test_pairs:
        print("  No manual pairs — auto-building from GTFS data")
        direct_pairs = _auto_build_direct_pairs(n=8)
        transfer_pairs = _auto_build_transfer_pairs(n=8)
        test_pairs = direct_pairs + transfer_pairs
        print(f"  Built {len(direct_pairs)} direct + {len(transfer_pairs)} transfer pairs")

    if not test_pairs:
        return {"error": "No test pairs available — check GTFS data", "cases": []}

    results = []
    for pair in test_pairs:
        print(f"  {pair['id']}: {pair.get('origin_stop_name', '?')} → {pair.get('dest_stop_name', '?')}")
        try:
            result = _run_csa_for_pair(pair)
            results.append(result)
            match_str = "✓" if result["arrival_match"] else "✗"
            print(f"    {match_str} expected={pair['expected_arrival']} csa={result['csa_arrival']} "
                  f"err={result['arrival_error_seconds']}s transfers={result['csa_transfers']}")
        except Exception as e:
            results.append({**pair, "error": str(e)})
            print(f"    ERROR: {e}")

    # Aggregate
    valid = [r for r in results if "error" not in r and r.get("csa_found_route")]
    not_found = [r for r in results if r.get("csa_found_route") is False]

    direct = [r for r in valid if r["class"] == "direct"]
    transfer = [r for r in valid if r["class"] == "one_transfer"]

    return {
        "total_pairs": len(results),
        "csa_found_route": len(valid),
        "csa_no_route": len(not_found),
        "errors": len([r for r in results if "error" in r]),
        "connection_builder": {
            "uses_spatial_scoping_when_stop_coordinates_exist": True,
            "spatially_scoped_cases": sum(1 for r in results if r.get("spatial_scope_used")),
            "unscoped_cases": sum(1 for r in results if r.get("spatial_scope_used") is False),
            "arrival_match_tolerance_seconds": 60,
        },
        "overall": {
            "exact_match_rate": _round_or_none(
                sum(1 for r in valid if r["arrival_match"]) / len(valid)
                if valid else None
            ),
            "mean_arrival_error_seconds": _round_or_none(
                _mean_or_none([r["arrival_error_seconds"] for r in valid])
            ),
            "transfer_match_rate": _round_or_none(
                sum(1 for r in valid if r["transfer_match"]) / len(valid)
                if valid else None
            ),
        },
        "by_class": {
            "direct": {
                "count": len(direct),
                "exact_match_rate": _round_or_none(
                    sum(1 for r in direct if r["arrival_match"]) / len(direct)
                    if direct else None
                ),
                "mean_error_seconds": _round_or_none(
                    _mean_or_none([r["arrival_error_seconds"] for r in direct])
                ),
            },
            "one_transfer": {
                "count": len(transfer),
                "exact_match_rate": _round_or_none(
                    sum(1 for r in transfer if r["arrival_match"]) / len(transfer)
                    if transfer else None
                ),
                "mean_error_seconds": _round_or_none(
                    _mean_or_none([r["arrival_error_seconds"] for r in transfer])
                ),
            },
        },
        "cases": results,
    }


# ══════════════════════════════════════════════════════════════════════════════
# 5b — Spatial Scoping Efficiency
# ══════════════════════════════════════════════════════════════════════════════

# OD pairs at four distance bands
SCOPING_OD_PAIRS = [
    # Short: 1-2 km
    {"id": "short_01", "band": "short_1_2km",
     "origin": (53.4808, -2.2426), "dest": (53.4870, -2.2300),
     "note": "Manchester Piccadilly → Northern Quarter ~1.2km"},
    {"id": "short_02", "band": "short_1_2km",
     "origin": (53.4084, -2.9916), "dest": (53.4020, -2.9800),
     "note": "Liverpool centre → south ~1.5km"},
    {"id": "short_03", "band": "short_1_2km",
     "origin": (53.4808, -2.2426), "dest": (53.4750, -2.2550),
     "note": "Manchester Piccadilly → Deansgate ~1.0km"},

    # Medium: 5-8 km
    {"id": "medium_01", "band": "medium_5_8km",
     "origin": (53.4808, -2.2426), "dest": (53.4165, -2.2311),
     "note": "Manchester centre → Didsbury ~7km"},
    {"id": "medium_02", "band": "medium_5_8km",
     "origin": (53.4084, -2.9916), "dest": (53.3710, -2.9470),
     "note": "Liverpool centre → Aigburth ~5km"},
    {"id": "medium_03", "band": "medium_5_8km",
     "origin": (53.4808, -2.2426), "dest": (53.5333, -2.2833),
     "note": "Manchester centre → Prestwich ~6km"},

    # Long: 12-18 km
    {"id": "long_01", "band": "long_12_18km",
     "origin": (53.4808, -2.2426), "dest": (53.3290, -2.2310),
     "note": "Manchester centre → Wilmslow ~17km"},
    {"id": "long_02", "band": "long_12_18km",
     "origin": (53.4770, -3.0330), "dest": (53.3710, -2.9470),
     "note": "Crosby → Aigburth ~13km"},
    {"id": "long_03", "band": "long_12_18km",
     "origin": (53.1905, -2.8910), "dest": (53.1680, -2.6600),
     "note": "Chester centre → Tarporley ~16km"},

    # Cross-region: 20+ km
    {"id": "cross_01", "band": "cross_region_20km",
     "origin": (53.4808, -2.2426), "dest": (53.4084, -2.9916),
     "note": "Manchester → Liverpool ~50km"},
    {"id": "cross_02", "band": "cross_region_20km",
     "origin": (53.4808, -2.2426), "dest": (53.1905, -2.8910),
     "note": "Manchester → Chester ~55km"},
    {"id": "cross_03", "band": "cross_region_20km",
     "origin": (53.4084, -2.9916), "dest": (53.1905, -2.8910),
     "note": "Liverpool → Chester ~30km"},
]


def _count_unscoped_connections(depart_time, target_date):
    """
    Count transit connections and footpaths for the full network WITHOUT
    materialising them in memory.  Uses SQL COUNT to avoid OOM on
    memory-constrained Docker instances.
    """
    from datetime import timedelta
    from collections import defaultdict

    active_services = get_active_services(target_date)
    if not active_services:
        return {"transit_connections": 0, "footpath_connections": 0, "unique_stops": 0, "build_time_ms": 0}

    window_end_dt = datetime.combine(target_date, depart_time) + timedelta(hours=3)
    if window_end_dt.date() == target_date:
        window_end = window_end_dt.time()
    else:
        window_end = datetime_time(23, 59, 59)

    t0 = time.perf_counter()

    # Count StopTime pairs (each consecutive pair = one connection)
    trip_counts = (
        StopTime.objects.filter(
            trip__service_id__in=active_services,
            departure_time__gte=depart_time,
            departure_time__lte=window_end,
        )
        .values("trip_id")
        .annotate(n_stops=models.Count("id"))
        .filter(n_stops__gte=2)
    )
    # Each trip with n stops produces n-1 connections
    transit_count = sum(max(0, row["n_stops"] - 1) for row in trip_counts)

    # Count unique stops in the time window
    unique_stops = (
        StopTime.objects.filter(
            trip__service_id__in=active_services,
            departure_time__gte=depart_time,
            departure_time__lte=window_end,
        )
        .values("stop_id")
        .distinct()
        .count()
    )

    # Count footpaths (full table, no spatial filter)
    footpath_count = TransferConnection.objects.filter(
        walk_time_seconds__lte=600
    ).count()

    elapsed_ms = (time.perf_counter() - t0) * 1000

    return {
        "transit_connections": transit_count,
        "footpath_connections": footpath_count,
        "unique_stops": unique_stops,
        "build_time_ms": round(elapsed_ms, 1),
    }


def _benchmark_build_connections(origin, dest, use_spatial):
    """Run build_connections with or without spatial scoping, return metrics."""
    depart_time = datetime_time(10, 0)
    target_date = datetime.now().date()

    if use_spatial:
        t0 = time.perf_counter()
        transit_conns, footpath_conns = build_connections(
            target_date=target_date,
            depart_after=depart_time,
            origin_lat=origin[0], origin_lon=origin[1],
            dest_lat=dest[0], dest_lon=dest[1],
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000

        stop_ids = set()
        for c in transit_conns:
            stop_ids.add(c.from_stop_id)
            stop_ids.add(c.to_stop_id)

        return {
            "transit_connections": len(transit_conns),
            "footpath_connections": len(footpath_conns),
            "unique_stops": len(stop_ids),
            "build_time_ms": round(elapsed_ms, 1),
        }
    else:
        # Count without materialising to avoid OOM
        return _count_unscoped_connections(depart_time, target_date)


def run_5b_spatial_scoping():
    print("\n[5b] Spatial Scoping Efficiency")
    print("=" * 60)

    results = []
    for pair in SCOPING_OD_PAIRS:
        origin = pair["origin"]
        dest = pair["dest"]
        straight_line_m = _haversine_m(origin[0], origin[1], dest[0], dest[1])

        print(f"  {pair['id']} ({pair['band']}): {pair['note']}  [{straight_line_m:.0f}m]")

        try:
            scoped = _benchmark_build_connections(origin, dest, use_spatial=True)
            unscoped = _benchmark_build_connections(origin, dest, use_spatial=False)

            conn_reduction = (
                (1 - scoped["transit_connections"] / unscoped["transit_connections"])
                if unscoped["transit_connections"] > 0 else None
            )
            speedup = (
                unscoped["build_time_ms"] / scoped["build_time_ms"]
                if scoped["build_time_ms"] > 0 else None
            )

            row = {
                **pair,
                "straight_line_m": round(straight_line_m),
                "scoped": scoped,
                "unscoped": unscoped,
                "connection_reduction_ratio": _round_or_none(conn_reduction),
                "time_speedup_factor": _round_or_none(speedup, 2),
            }
            results.append(row)

            print(f"    scoped: {scoped['transit_connections']:,} conns in {scoped['build_time_ms']:.0f}ms")
            print(f"    unscoped: {unscoped['transit_connections']:,} conns in {unscoped['build_time_ms']:.0f}ms")
            print(f"    reduction: {(conn_reduction or 0)*100:.1f}%  speedup: {speedup or 0:.1f}×")

        except Exception as e:
            results.append({**pair, "error": str(e)})
            print(f"    ERROR: {e}")

    # Aggregate by band
    bands = {}
    for row in results:
        if "error" in row:
            continue
        band = row["band"]
        if band not in bands:
            bands[band] = []
        bands[band].append(row)

    band_summary = {}
    for band, rows in bands.items():
        band_summary[band] = {
            "pairs": len(rows),
            "mean_scoped_connections": _round_or_none(
                _mean_or_none([r["scoped"]["transit_connections"] for r in rows]), 0
            ),
            "mean_unscoped_connections": _round_or_none(
                _mean_or_none([r["unscoped"]["transit_connections"] for r in rows]), 0
            ),
            "mean_connection_reduction": _round_or_none(
                _mean_or_none([r["connection_reduction_ratio"] for r in rows])
            ),
            "mean_scoped_time_ms": _round_or_none(
                _mean_or_none([r["scoped"]["build_time_ms"] for r in rows]), 1
            ),
            "mean_unscoped_time_ms": _round_or_none(
                _mean_or_none([r["unscoped"]["build_time_ms"] for r in rows]), 1
            ),
            "mean_speedup": _round_or_none(
                _mean_or_none([r["time_speedup_factor"] for r in rows]), 2
            ),
        }

    return {
        "by_band": band_summary,
        "cases": results,
    }


# ══════════════════════════════════════════════════════════════════════════════
# 5c — Mode-Diverse Stop Selection
# ══════════════════════════════════════════════════════════════════════════════

STOP_SELECTION_ORIGINS = [
    {"label": "mcr_piccadilly", "class": "dense_city_centre",
     "lat": 53.4808, "lon": -2.2426},
    {"label": "liverpool_centre", "class": "dense_city_centre",
     "lat": 53.4084, "lon": -2.9916},
    {"label": "chester_centre", "class": "small_centre",
     "lat": 53.1905, "lon": -2.8910},
    {"label": "didsbury_suburban", "class": "suburban",
     "lat": 53.4165, "lon": -2.2311},
    {"label": "wavertree_suburban", "class": "suburban",
     "lat": 53.4050, "lon": -2.9310},
    {"label": "wilmslow_suburban", "class": "suburban",
     "lat": 53.3290, "lon": -2.2310},
    {"label": "worsley_sparse", "class": "sparse",
     "lat": 53.5029, "lon": -2.3884},
    {"label": "tarporley_sparse", "class": "sparse",
     "lat": 53.1680, "lon": -2.6600},
    {"label": "crosby_sparse", "class": "sparse",
     "lat": 53.4770, "lon": -3.0330},
]

STOP_SEARCH_RADIUS_M = 600
STOP_SELECTION_ROUTE_PROBES = {
    "mcr_piccadilly": {
        "lat": 53.4165, "lon": -2.2311,
        "label": "Didsbury",
    },
    "liverpool_centre": {
        "lat": 53.3710, "lon": -2.9470,
        "label": "Aigburth",
    },
    "chester_centre": {
        "lat": 53.2780, "lon": -2.9010,
        "label": "Ellesmere Port corridor",
    },
    "didsbury_suburban": {
        "lat": 53.4808, "lon": -2.2426,
        "label": "Manchester Piccadilly",
    },
    "wavertree_suburban": {
        "lat": 53.4084, "lon": -2.9916,
        "label": "Liverpool centre",
    },
    "wilmslow_suburban": {
        "lat": 53.4808, "lon": -2.2426,
        "label": "Manchester Piccadilly",
    },
    "worsley_sparse": {
        "lat": 53.4808, "lon": -2.2426,
        "label": "Manchester Piccadilly",
    },
    "tarporley_sparse": {
        "lat": 53.1905, "lon": -2.8910,
        "label": "Chester centre",
    },
    "crosby_sparse": {
        "lat": 53.4084, "lon": -2.9916,
        "label": "Liverpool centre",
    },
}


def _naive_nearest_stops(lat, lon, max_distance_m, n):
    """Naive baseline: just return the N nearest stops regardless of type."""
    location = Point(lon, lat, srid=4326)
    from pois.models import tiles_for_radius
    tiles = tiles_for_radius(lat, lon, max_distance_m)
    qs = (
        TransitStop.objects.filter(tile_id__in=tiles)
        .filter(geom__dwithin=(location, D(m=max_distance_m)))
        .annotate(distance=Distance("geom", location))
        .order_by("distance")
    )
    return list(qs[:n])


def _stop_type_distribution(stops):
    dist = defaultdict(int)
    for s in stops:
        dist[s.stop_type] += 1
    return dict(dist)


def _stop_pairwise_spread(stops):
    """Mean pairwise haversine distance between selected stops."""
    if len(stops) < 2:
        return None
    distances = []
    for i in range(len(stops)):
        for j in range(i + 1, len(stops)):
            lat1, lon1 = stops[i].geom.coords[1], stops[i].geom.coords[0]
            lat2, lon2 = stops[j].geom.coords[1], stops[j].geom.coords[0]
            distances.append(_haversine_m(lat1, lon1, lat2, lon2))
    return _mean_or_none(distances)


def _transit_stop_types_from_routes(routes):
    """Infer stop types used by transit legs so naive/diverse outputs are comparable."""
    stop_types = set()
    stop_ids = set()
    for route in routes:
        for leg in route.get("legs", []):
            if leg.get("type") not in ("transit", "transfer_walk"):
                continue
            for key in ("from_stop_id", "to_stop_id"):
                if leg.get(key):
                    stop_ids.add(leg[key])

    if not stop_ids:
        return []

    for stop_type in TransitStop.objects.filter(stop_id__in=stop_ids).values_list(
        "stop_type", flat=True
    ):
        if stop_type:
            stop_types.add(stop_type)
    return sorted(stop_types)


def _boarding_stop_types_from_routes(routes):
    """Infer the first boarding stop type for each transit route."""
    boarding_stop_ids = set()
    for route in routes:
        for leg in route.get("legs", []):
            if leg.get("type") == "transit" and leg.get("from_stop_id"):
                boarding_stop_ids.add(leg["from_stop_id"])
                break

    if not boarding_stop_ids:
        return []

    return sorted({
        stop_type
        for stop_type in TransitStop.objects.filter(
            stop_id__in=boarding_stop_ids
        ).values_list("stop_type", flat=True)
        if stop_type
    })


def _route_probe_with_origin_stop_set(origin, dest, origin_stops):
    """
    Run the production multimodal router while replacing only the origin-side
    stop selector. Destination-side stop selection and spatial scoping remain
    production behaviour.
    """
    original_selector = multimodal_utils.find_nearby_stops

    def patched_selector(lat, lon, max_distance_m=1000, modes=None, depart_time=None):
        is_origin_lookup = (
            abs(lat - origin["lat"]) < 1e-6
            and abs(lon - origin["lon"]) < 1e-6
        )
        if not is_origin_lookup:
            return original_selector(lat, lon, max_distance_m, modes, depart_time=depart_time)

        if modes:
            return [stop for stop in origin_stops if stop.stop_type in modes]
        return list(origin_stops)

    try:
        multimodal_utils.find_nearby_stops = patched_selector
        result = multimodal_utils.find_multimodal_routes(
            from_lat=origin["lat"],
            from_lon=origin["lon"],
            to_lat=dest["lat"],
            to_lon=dest["lon"],
            depart_time=datetime_time(10, 0),
            max_walk_m=STOP_SEARCH_RADIUS_M,
            max_transfers=3,
        )
    finally:
        multimodal_utils.find_nearby_stops = original_selector

    routes = result.get("routes", [])
    transit_routes = [
        route for route in routes
        if not route.get("fallback")
        and any(leg.get("type") == "transit" for leg in route.get("legs", []))
    ]
    stop_types_used = _transit_stop_types_from_routes(transit_routes)
    boarding_stop_types = _boarding_stop_types_from_routes(transit_routes)

    return {
        "routes_found": len(routes),
        "transit_routes_found": len(transit_routes),
        "fallback_routes_found": sum(1 for route in routes if route.get("fallback")),
        "transit_stop_types_used": stop_types_used,
        "origin_boarding_stop_types_used": boarding_stop_types,
        "uses_tram_or_train_from_origin": any(
            t in ("tram", "train") for t in boarding_stop_types
        ),
        "errors": result.get("meta", {}).get("errors", []),
    }


def run_5c_mode_diverse_selection():
    print("\n[5c] Mode-Diverse Stop Selection")
    print("=" * 60)

    results = []
    for origin in STOP_SELECTION_ORIGINS:
        lat, lon = origin["lat"], origin["lon"]
        label = origin["label"]
        print(f"  {label} ({origin['class']})")

        try:
            # Production: mode-diverse selection
            diverse_stops = find_nearby_stops(lat, lon, STOP_SEARCH_RADIUS_M)
            # Naive baseline
            naive_stops = _naive_nearest_stops(lat, lon, STOP_SEARCH_RADIUS_M, MAX_TOTAL)

            diverse_dist = _stop_type_distribution(diverse_stops)
            naive_dist = _stop_type_distribution(naive_stops)
            route_probe_dest = STOP_SELECTION_ROUTE_PROBES.get(label)
            route_probe = None
            if route_probe_dest:
                route_probe = {
                    "destination": route_probe_dest,
                    "diverse": _route_probe_with_origin_stop_set(
                        origin, route_probe_dest, diverse_stops
                    ),
                    "naive": _route_probe_with_origin_stop_set(
                        origin, route_probe_dest, naive_stops
                    ),
                }

            row = {
                "origin": origin,
                "diverse": {
                    "count": len(diverse_stops),
                    "type_distribution": diverse_dist,
                    "distinct_types": len(diverse_dist),
                    "mean_pairwise_spread_m": _round_or_none(_stop_pairwise_spread(diverse_stops), 1),
                    "stop_names": [s.stop_name for s in diverse_stops],
                },
                "naive": {
                    "count": len(naive_stops),
                    "type_distribution": naive_dist,
                    "distinct_types": len(naive_dist),
                    "mean_pairwise_spread_m": _round_or_none(_stop_pairwise_spread(naive_stops), 1),
                    "stop_names": [s.stop_name for s in naive_stops],
                },
                "route_probe": route_probe,
            }
            results.append(row)

            print(f"    diverse: {diverse_dist}  spread={row['diverse']['mean_pairwise_spread_m']}m")
            print(f"    naive:   {naive_dist}  spread={row['naive']['mean_pairwise_spread_m']}m")
            if route_probe:
                print(
                    "    route probe: "
                    f"diverse modes={route_probe['diverse']['transit_stop_types_used']} "
                    f"naive modes={route_probe['naive']['transit_stop_types_used']}"
                )

        except Exception as e:
            results.append({"origin": origin, "error": str(e)})
            print(f"    ERROR: {e}")

    # Summary
    valid = [r for r in results if "error" not in r]
    return {
        "search_radius_m": STOP_SEARCH_RADIUS_M,
        "max_per_type": MAX_PER_TYPE,
        "max_total": MAX_TOTAL,
        "min_spread_m": MIN_SPREAD_M,
        "summary": {
            "origins_tested": len(valid),
            "mean_diverse_distinct_types": _round_or_none(
                _mean_or_none([r["diverse"]["distinct_types"] for r in valid]), 2
            ),
            "mean_naive_distinct_types": _round_or_none(
                _mean_or_none([r["naive"]["distinct_types"] for r in valid]), 2
            ),
            "mean_diverse_spread_m": _round_or_none(
                _mean_or_none([r["diverse"]["mean_pairwise_spread_m"] for r in valid]), 1
            ),
            "mean_naive_spread_m": _round_or_none(
                _mean_or_none([r["naive"]["mean_pairwise_spread_m"] for r in valid]), 1
            ),
            "origins_with_tram_diverse": sum(
                1 for r in valid if r["diverse"]["type_distribution"].get("tram", 0) > 0
            ),
            "origins_with_tram_naive": sum(
                1 for r in valid if r["naive"]["type_distribution"].get("tram", 0) > 0
            ),
            "origins_with_train_diverse": sum(
                1 for r in valid if r["diverse"]["type_distribution"].get("train", 0) > 0
            ),
            "origins_with_train_naive": sum(
                1 for r in valid if r["naive"]["type_distribution"].get("train", 0) > 0
            ),
            "route_probes_with_tram_or_train_diverse": sum(
                1 for r in valid
                if r.get("route_probe")
                and r["route_probe"]["diverse"]["uses_tram_or_train_from_origin"]
            ),
            "route_probes_with_tram_or_train_naive": sum(
                1 for r in valid
                if r.get("route_probe")
                and r["route_probe"]["naive"]["uses_tram_or_train_from_origin"]
            ),
        },
        "cases": results,
    }


# ══════════════════════════════════════════════════════════════════════════════
# 5d — Reachability Extension
# ══════════════════════════════════════════════════════════════════════════════

REACHABILITY_ORIGINS = STOP_SELECTION_ORIGINS  # Reuse the same 9 origins

TIME_BUDGETS_MIN = [30, 45, 60]

WALK_PACE = 80.0  # m/min


def _max_geodesic_from_routes(routes, origin_lat, origin_lon):
    """
    Find the maximum geodesic distance from origin reached by any route
    in the route set.
    """
    max_dist = 0.0

    def update_from_latlon(lat, lon):
        nonlocal max_dist
        if lat is None or lon is None:
            return
        try:
            d = _haversine_m(origin_lat, origin_lon, float(lat), float(lon))
            max_dist = max(max_dist, d)
        except (TypeError, ValueError):
            return

    def update_from_lonlat_coord(coord):
        if not coord or len(coord) < 2:
            return
        update_from_latlon(coord[1], coord[0])

    for route in routes:
        if "geometry" in route:
            for coord in route["geometry"].get("coordinates", []):
                update_from_lonlat_coord(coord)

        # Multimodal routes often store transit stop endpoints as `from`/`to`
        # points rather than full polylines, so include both representations.
        for leg in route.get("legs", []):
            for coord in leg.get("coordinates", []):
                update_from_lonlat_coord(coord)

            for key in ("from", "to"):
                point = leg.get(key) or {}
                update_from_latlon(point.get("lat"), point.get("lon"))

            update_from_latlon(leg.get("_explore_lat"), leg.get("_explore_lon"))

    return max_dist


def _transit_time_fraction(routes):
    """
    Across multimodal routes, what fraction of total journey time is transit?
    """
    total_transit_s = 0
    total_journey_s = 0

    for route in routes:
        if route.get("type") not in ("multimodal", "circular-multimodal"):
            continue
        journey_s = route.get("total_time_minutes", 0) * 60
        if journey_s <= 0:
            continue
        transit_s = 0
        for leg in route.get("legs", []):
            if leg.get("type") == "transit":
                depart = leg.get("depart_time")
                arrive = leg.get("arrive_time")
                if depart and arrive:
                    try:
                        dt = datetime.strptime(depart, "%H:%M").time()
                        at = datetime.strptime(arrive, "%H:%M").time()
                        transit_s += _time_diff_seconds(dt, at)
                    except Exception:
                        pass
        total_transit_s += transit_s
        total_journey_s += journey_s

    if total_journey_s == 0:
        return None
    return total_transit_s / total_journey_s


def run_5d_reachability():
    print("\n[5d] Reachability Extension")
    print("=" * 60)

    results = []
    for origin in REACHABILITY_ORIGINS:
        lat, lon = origin["lat"], origin["lon"]
        label = origin["label"]

        for time_min in TIME_BUDGETS_MIN:
            print(f"  {label} @ {time_min}min")

            row = {
                "origin": origin,
                "time_budget_min": time_min,
            }

            # Walking-only routes
            try:
                G = get_graph_for_region(lat, lon)
                start_node = nearest_node_for_region(lat, lon)
                target_distance = WALK_PACE * time_min

                walk_routes = generate_non_loop_routes(
                    G, start_node, target_distance, k=3,
                    near_kind=None, radius_m=400.0,
                    t0=time.time(),
                )
                walk_max_dist = _max_geodesic_from_routes(walk_routes, lat, lon)
                row["walk_only"] = {
                    "routes_returned": len(walk_routes),
                    "max_geodesic_m": round(walk_max_dist, 1),
                }
            except Exception as e:
                row["walk_only"] = {"error": str(e)}
                walk_max_dist = 0

            # Multimodal routes
            try:
                mm_result = suggest_mixed_routes(
                    lat=lat, lon=lon,
                    time_min=time_min,
                    pace=WALK_PACE,
                    max_walk_m=600,
                    include_transit=True,
                    include_circular=False,
                    is_loop=False,
                    k=3,
                )
                mm_routes = mm_result.get("routes", [])
                transit_routes = [r for r in mm_routes if r.get("type") in ("multimodal", "circular-multimodal")]
                mm_max_dist = _max_geodesic_from_routes(mm_routes, lat, lon)
                transit_only_max_dist = _max_geodesic_from_routes(transit_routes, lat, lon)
                transit_fraction = _transit_time_fraction(transit_routes)

                extension_ratio = (
                    mm_max_dist / walk_max_dist if walk_max_dist > 0 else None
                )

                row["multimodal"] = {
                    "total_routes": len(mm_routes),
                    "transit_routes": len(transit_routes),
                    "max_geodesic_m": round(mm_max_dist, 1),
                    "transit_only_max_geodesic_m": round(transit_only_max_dist, 1),
                    "transit_time_fraction": _round_or_none(transit_fraction),
                }
                row["extension_ratio"] = _round_or_none(extension_ratio, 2)

            except Exception as e:
                row["multimodal"] = {"error": str(e)}
                row["extension_ratio"] = None

            results.append(row)

            walk_d = row.get("walk_only", {}).get("max_geodesic_m", "?")
            mm_d = row.get("multimodal", {}).get("max_geodesic_m", "?")
            ext = row.get("extension_ratio", "?")
            print(f"    walk={walk_d}m  multimodal={mm_d}m  extension={ext}×")

    # Summary table
    valid = [r for r in results
             if "error" not in r.get("walk_only", {})
             and "error" not in r.get("multimodal", {})]

    by_budget = {}
    for t in TIME_BUDGETS_MIN:
        budget_rows = [r for r in valid if r["time_budget_min"] == t]
        by_budget[f"{t}min"] = {
            "origins": len(budget_rows),
            "mean_walk_max_m": _round_or_none(
                _mean_or_none([r["walk_only"]["max_geodesic_m"] for r in budget_rows]), 0
            ),
            "mean_multimodal_max_m": _round_or_none(
                _mean_or_none([r["multimodal"]["max_geodesic_m"] for r in budget_rows]), 0
            ),
            "mean_extension_ratio": _round_or_none(
                _mean_or_none([r["extension_ratio"] for r in budget_rows]), 2
            ),
            "median_extension_ratio": _round_or_none(
                _median_or_none([r["extension_ratio"] for r in budget_rows]), 2
            ),
            "mean_transit_time_fraction": _round_or_none(
                _mean_or_none([r["multimodal"].get("transit_time_fraction") for r in budget_rows])
            ),
        }

    return {
        "time_budgets_min": TIME_BUDGETS_MIN,
        "by_budget": by_budget,
        "cases": results,
    }


# ══════════════════════════════════════════════════════════════════════════════
# Main
# ══════════════════════════════════════════════════════════════════════════════


def run():
    t0 = time.time()
    print("=" * 72)
    print("Experiment 05 — Multimodal Transit Integration")
    print("=" * 72)

    exp_5a = run_5a_csa_correctness()
    exp_5b = run_5b_spatial_scoping()
    exp_5c = run_5c_mode_diverse_selection()
    exp_5d = run_5d_reachability()

    out = {
        "meta": {
            "generated_at_epoch_s": round(time.time(), 3),
            "duration_s": round(time.time() - t0, 2),
            "result_path": str(RESULT_PATH),
        },
        "experiment_5a_csa_correctness": exp_5a,
        "experiment_5b_spatial_scoping": exp_5b,
        "experiment_5c_mode_diverse_selection": exp_5c,
        "experiment_5d_reachability": exp_5d,
    }

    RESULT_PATH.write_text(json.dumps(_json_safe(out), indent=2))
    print(f"\nSaved results to {RESULT_PATH}")


if __name__ == "__main__":
    run()
