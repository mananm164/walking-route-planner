"""
Multi-Modal Route Suggestions
Combines walking routes with transit-assisted routes to suggest interesting journeys

OPTIMIZATIONS:
1. CSA connection caching
2. Graph precomputation via graph_cache (KD-tree nearest node)
"""

import math
import random
import traceback
from math import radians, sin, cos, sqrt, atan2
from datetime import datetime, timedelta
from django.contrib.gis.geos import Point
from django.contrib.gis.measure import D
from django.contrib.gis.db.models.functions import Distance
from django.db.models import Q

from api.views_suggest import generate_non_loop_routes, generate_loop_routes
from api.utils.graph import load_graph, as_simple_digraph, nearest_node
from api.utils.graph_cache import (
    get_graph_for_region,
    nearest_node_fast,
    nearest_node_for_region,
)
from api.utils.csa_cache import get_or_build_csa_connections

from transit.models import TransitStop, TransitTrip, StopTime, ServiceCalendar
from api.utils.multimodal import (
    find_nearby_stops,
    build_multimodal_route,
    walk_between_coords,
)
from pois.models import POI


def sample_destinations_on_route(
    departure_stop_id, route_id, trip_id, min_stops=5, max_stops=20
):
    # Get all stops on this trip after departure stop
    departure_stop_time = StopTime.objects.filter(
        trip_id=trip_id,
        stop_id=departure_stop_id,
    ).first()

    if not departure_stop_time:
        return []

    # Get further stops on the route
    future_stops = (
        StopTime.objects.filter(
            trip_id=trip_id,
            stop_sequence__gt=departure_stop_time.stop_sequence,
            stop_sequence__lte=departure_stop_time.stop_sequence + max_stops,
        )
        .select_related("stop")
        .order_by("stop_sequence")
    )

    # Filter to minimum distance
    future_stops = list(future_stops)
    if len(future_stops) < min_stops:
        return []

    # Take stops at 25%, 50%, 75% and 100% of the route to sample routes
    destinations = []
    total = len(future_stops)

    if total >= min_stops:
        indices = [
            min_stops - 1,  # Min distance
            total // 3,  # 1/3rd of route
            (2 * total) // 3,  # 2/3rd of route
            total - 1,  # End
        ]

        for idx in indices:
            if 0 <= idx < total:
                st = future_stops[idx]
                destinations.append(
                    {
                        "stop_id": st.stop_id,
                        "stop_name": st.stop.stop_name,
                        "lat": st.stop.geom.y,
                        "lon": st.stop.geom.x,
                        "arrival_time": st.arrival_time,
                        "stop_sequence": st.stop_sequence,
                    }
                )

    return destinations


def get_active_services():
    """
    Return active service IDs for today.
    Separated so it can be called once and shared across batch queries.
    """
    now = datetime.now()
    current_date = now.date()
    weekday = now.strftime("%A").lower()
    date_str = current_date.strftime("%Y-%m-%d")

    filter_kwargs = {
        weekday: True,
        "start_date__lte": date_str,
        "end_date__gte": date_str,
    }
    return list(
        ServiceCalendar.objects.filter(**filter_kwargs).values_list(
            "service_id", flat=True
        )
    )


def get_upcoming_departures(stop_id, next_hours=2, limit=10, active_services=None):
    """
    Get upcoming departures from a single stop.
    Pass active_services to avoid re-querying ServiceCalendar on each call.
    """
    now = datetime.now()
    current_time = now.time()
    end_time = (now + timedelta(hours=next_hours)).time()

    if active_services is None:
        active_services = get_active_services()

    if not active_services:
        return []

    if end_time >= current_time:
        time_filter = Q(departure_time__gte=current_time, departure_time__lte=end_time)
    else:
        time_filter = Q(departure_time__gte=current_time) | Q(
            departure_time__lte=end_time
        )

    departures = (
        StopTime.objects.filter(
            Q(stop_id=stop_id) & Q(trip__service_id__in=active_services) & time_filter
        )
        .select_related("trip__route")
        .order_by("departure_time")[:limit]
    )

    results = []
    for dep in departures:
        results.append(
            {
                "stop_id": stop_id,
                "trip_id": dep.trip_id,
                "route_id": dep.trip.route_id,
                "route_short_name": dep.trip.route.route_short_name,
                "route_long_name": dep.trip.route.route_long_name,
                "route_color": dep.trip.route.route_color or "CCCCCC",
                "headsign": dep.trip.trip_headsign,
                "departure_time": dep.departure_time,
            }
        )
    return results


def get_upcoming_departures_batch(stop_ids, next_hours=2, limit_per_stop=5):
    """
    Fetch departures for multiple stops in a single database query.

    Args:
        stop_ids: List of stop ID strings
        next_hours: How many hours ahead to look
        limit_per_stop: Max departures per stop

    Returns:
        Dict mapping stop_id -> list of departure dicts
    """
    if not stop_ids:
        return {}

    now = datetime.now()
    current_time = now.time()
    end_time = (now + timedelta(hours=next_hours)).time()

    # Single service calendar query shared across all stops
    active_services = get_active_services()
    if not active_services:
        return {sid: [] for sid in stop_ids}

    # Handle midnight boundary: if end_time < current_time the window crosses
    # midnight and needs two separate range queries joined with OR.
    if end_time >= current_time:
        time_filter = Q(departure_time__gte=current_time, departure_time__lte=end_time)
    else:
        # Window crosses midnight: departures from now until 23:59:59
        # OR from 00:00:00 until end_time
        time_filter = Q(departure_time__gte=current_time) | Q(
            departure_time__lte=end_time
        )

    # One DB query for all stops combined
    all_departures = (
        StopTime.objects.filter(
            Q(stop_id__in=stop_ids)
            & Q(trip__service_id__in=active_services)
            & time_filter
        )
        .select_related("trip__route")
        .order_by("stop_id", "departure_time")
    )

    # Group by stop_id in Python, enforcing limit_per_stop
    results = {sid: [] for sid in stop_ids}
    for dep in all_departures:
        sid = dep.stop_id
        if len(results[sid]) >= limit_per_stop:
            continue
        results[sid].append(
            {
                "stop_id": sid,
                "trip_id": dep.trip_id,
                "route_id": dep.trip.route_id,
                "route_short_name": dep.trip.route.route_short_name,
                "route_long_name": dep.trip.route.route_long_name,
                "route_color": dep.trip.route.route_color or "CCCCCC",
                "headsign": dep.trip.trip_headsign,
                "departure_time": dep.departure_time,
            }
        )

    return results


def _bearing(lat1, lon1, lat2, lon2):
    """Compass bearing in degrees (0=N, 90=E, 180=S, 270=W) from point 1 to point 2."""
    lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
    dlon = lon2 - lon1
    x = math.sin(dlon) * math.cos(lat2)
    y = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(
        dlon
    )
    return (math.degrees(math.atan2(x, y)) + 360) % 360


def _bearing_diff(a, b):
    """Smallest angle between two bearings (0-180)."""
    diff = abs(a - b) % 360
    return diff if diff <= 180 else 360 - diff


def generate_transit_assisted_routes(
    lat,
    lon,
    time_min=60,
    max_walk_m=500,
    modes=None,
    max_routes=5,
    dest_lat=None,
    dest_lon=None,
    categories=None,
    seen_poi_ids=None,
    seen_destination_stops=None,
):
    """
    Generate routes that use transit to reach interesting walking destinations.

    Args:
        lat, lon: Starting coordinates
        time_min: Total time budget in minutes
        max_walk_m: Max walking distance to/from transit stops
        modes: List of transit modes to use
        max_routes: Maximum number of routes to return
        seen_poi_ids: POI IDs already shown
        seen_destination_stops: Stop names shown in previous requests

    Returns:
        List of multi-modal route dicts
    """
    results = []
    # Minimum stops on the bus — anything less is not worth taking transit for
    MIN_TRANSIT_STOPS = 8
    # After alighting, leave at least this many minutes to walk around the area
    MIN_EXPLORE_TIME_MIN = 10
    # Walking pace m/min
    PACE = 80.0

    try:
        G = get_graph_for_region(lat, lon)
    except Exception:
        G = None

    nearby_stops = find_nearby_stops(lat, lon, max_walk_m, modes)

    if not nearby_stops:
        print(f"No stops found within {max_walk_m}m")
        return []

    print(f"Found {len(nearby_stops)} stops")

    # If a destination was provided, compute the bearing to it so we can
    # filter transit destinations to those heading in roughly the right direction.
    target_bearing = None
    if dest_lat is not None and dest_lon is not None:
        target_bearing = _bearing(lat, lon, dest_lat, dest_lon)
        print(
            f"[transit] Directional filter active — target bearing {target_bearing:.0f}°"
        )

    # Batch query: one DB hit for all stops instead of N separate queries
    stop_ids = [s.stop_id for s in nearby_stops[:10]]
    departures_by_stop = get_upcoming_departures_batch(
        stop_ids, next_hours=2, limit_per_stop=10
    )

    seen_combos = set()  # (route_short_name, headsign) — one result per route/direction

    for stop in nearby_stops[:10]:
        departures = departures_by_stop.get(stop.stop_id, [])

        if not departures:
            continue

        print(f"Stop {stop.stop_name}: {len(departures)} departures")

        for departure in departures:
            destinations = sample_destinations_on_route(
                departure_stop_id=departure["stop_id"],
                route_id=departure["route_id"],
                trip_id=departure["trip_id"],
                min_stops=MIN_TRANSIT_STOPS,
                max_stops=40,  # Allow longer journeys
            )

            if not destinations:
                continue

            # Skip the first sampled stop (= min_stops index, still too close).
            # Use only the 1/3, 2/3, and end-of-route stops.
            destinations = destinations[1:]
            if not destinations:
                continue

            print(
                f" Route {departure['route_short_name']}: {len(destinations)} destinations"
            )

            for dest in destinations[:4]:
                try:
                    combo = (departure["route_short_name"], dest["stop_name"])
                    if combo in seen_combos:
                        continue
                    if (
                        seen_destination_stops
                        and dest["stop_name"] in seen_destination_stops
                    ):
                        continue
                    seen_combos.add(combo)

                    # Directional filter: skip this destination if it's heading
                    # more than 90° away from our target bearing.
                    if target_bearing is not None:
                        dest_bearing = _bearing(lat, lon, dest["lat"], dest["lon"])
                        angle_diff = _bearing_diff(target_bearing, dest_bearing)
                        if angle_diff > 60:
                            print(
                                f"{dest['stop_name']} bearing {dest_bearing:.0f}° "
                                f"(diff {angle_diff:.0f}° > 60°, skipping)"
                            )
                            continue

                    transit_time = time_diff_minutes(
                        departure["departure_time"], dest["arrival_time"]
                    )

                    # Enforce a meaningful bus journey: 8–60 min
                    if transit_time < 8 or transit_time > 60:
                        continue

                    walk_to_stop_min = (
                        stop.distance.m / PACE
                    )  # PACE is m/min, result is minutes

                    # Remaining time after walking to stop + riding bus
                    remaining_min = time_min - walk_to_stop_min - transit_time

                    # Must have enough time to walk around on arrival
                    if remaining_min < MIN_EXPLORE_TIME_MIN:
                        continue

                    dest_poi_name = None
                    poi_score = 0
                    if categories:
                        dest_point = Point(dest["lon"], dest["lat"], srid=4326)
                        poi_qs = (
                            POI.objects.filter(
                                category__in=categories,
                                geom__dwithin=(dest_point, D(m=800)),
                            )
                            .exclude(name__isnull=True)
                            .exclude(name="")
                        )
                        if seen_poi_ids:
                            poi_qs = poi_qs.exclude(id__in=seen_poi_ids)
                        nearby_pois = list(
                            poi_qs.annotate(_d=Distance("geom", dest_point))
                            .order_by("_d")
                            .values("id", "name")[:10]
                        )
                        if not nearby_pois:
                            print(
                                f"{dest['stop_name']} — no {categories} POIs within 800m, skipping"
                            )
                            continue

                        named_pois = [
                            p
                            for p in nearby_pois
                            if p["name"] and "unnamed" not in p["name"].lower()
                        ]
                        poi_score = (
                            len(named_pois) + (len(nearby_pois) - len(named_pois)) * 0.3
                        )
                        if named_pois:
                            dest_poi_name = named_pois[0]["name"]

                        print(
                            f" {dest['stop_name']} — {len(nearby_pois)} POIs "
                            f"({len(named_pois)} named), score={poi_score:.1f}, "
                            f"best='{dest_poi_name or '(unnamed)'}'"
                        )

                    # Cap explore time at 45 min
                    explore_walk_min = min(max(MIN_EXPLORE_TIME_MIN, remaining_min), 45)
                    explore_walk_m = explore_walk_min * PACE

                    total_time_minutes = int(
                        walk_to_stop_min + transit_time + explore_walk_min
                    )
                    explore_leg = {
                        "type": "walk",
                        "distance_m": round(explore_walk_m, 1),
                        "duration_seconds": int(explore_walk_min * 60),
                        "from": {"lat": dest["lat"], "lon": dest["lon"]},
                        "to": {"lat": dest["lat"], "lon": dest["lon"]},
                        "label": f"Explore {dest_poi_name or dest['stop_name']} area",
                        "_explore_lat": dest["lat"],
                        "_explore_lon": dest["lon"],
                        "_explore_walk_m": explore_walk_m,
                    }

                    _walk_to_stop = (
                        G and walk_between_coords(lat, lon, stop.geom.y, stop.geom.x, G)
                    ) or {
                        "type": "walk",
                        "distance_m": round(stop.distance.m, 1),
                        "duration_seconds": int(walk_to_stop_min * 60),
                        "from": {"lat": lat, "lon": lon},
                        "to": {"lat": stop.geom.y, "lon": stop.geom.x},
                    }
                    _walk_to_stop["label"] = "Walk to stop"

                    legs = [
                        _walk_to_stop,
                        {
                            "type": "transit",
                            "from_stop_id": departure["stop_id"],
                            "to_stop_id": dest["stop_id"],
                            "from": {"lat": stop.geom.y, "lon": stop.geom.x},
                            "to": {"lat": dest["lat"], "lon": dest["lon"]},
                            "from_stop_name": stop.stop_name,
                            "to_stop_name": dest["stop_name"],
                            "route_short_name": departure["route_short_name"],
                            "route_long_name": departure["route_long_name"],
                            "route_color": departure["route_color"],
                            "headsign": departure["headsign"],
                            "depart_time": format_time_hhmm(
                                departure["departure_time"]
                            ),
                            "arrive_time": format_time_hhmm(dest["arrival_time"]),
                        },
                        explore_leg,
                    ]

                    route = {
                        "type": "multimodal",
                        "total_time_minutes": total_time_minutes,
                        "total_walk_m": round(stop.distance.m + explore_walk_m, 1),
                        "num_transfers": 0,
                        "departure_time": format_time_hhmm(departure["departure_time"]),
                        "arrival_time": format_time_hhmm(dest["arrival_time"]),
                        "destination_name": dest_poi_name or dest["stop_name"],
                        "destination_stop_name": dest["stop_name"],
                        "dest_stop_id": dest["stop_id"],
                        "uses_route": departure["route_short_name"],
                        "_poi_score": poi_score,
                        "legs": legs,
                    }

                    results.append(route)
                    print(
                        f" {departure['route_short_name']} -> {dest['stop_name']} "
                        f"({transit_time:.0f} min bus, {explore_walk_min:.0f} min explore)"
                    )

                    if not categories and len(results) >= max_routes:
                        return results

                    if len(results) >= max_routes * 6:
                        break

                except Exception as e:
                    print(f"Error building route to {dest['stop_name']}: {e}")

            if len(results) >= max_routes * 6:
                break
        if len(results) >= max_routes * 6:
            break

    # Rank by POI score: named POIs near the stop win
    if categories:
        results.sort(key=lambda r: (-r.get("_poi_score", 0), r["total_time_minutes"]))

    # Angular diversity
    MIN_BEARING_DIFF = 45.0
    diverse_results = []
    accepted_bearings = []

    for route in results:
        dest_legs = [l for l in route.get("legs", []) if l["type"] == "transit"]
        if not dest_legs:
            diverse_results.append(route)
            continue
        transit_leg = dest_legs[0]
        to = transit_leg.get("to")
        if not to:
            diverse_results.append(route)
            continue
        bearing = _bearing(lat, lon, to["lat"], to["lon"])
        too_similar = any(
            _bearing_diff(bearing, b) < MIN_BEARING_DIFF for b in accepted_bearings
        )
        if not too_similar:
            diverse_results.append(route)
            accepted_bearings.append(bearing)
        if len(diverse_results) >= max_routes:
            break

    # If angular diversity was too strict and filtered everything, fall back
    if not diverse_results:
        diverse_results = results[:max_routes]

    if categories:
        print(
            f"[transit] Angular diversity: {len(diverse_results)} routes selected "
            f"from {len(results)} candidates (min {MIN_BEARING_DIFF}° separation)"
        )
        for r in diverse_results:
            print(
                f" {r['uses_route']} -> {r['destination_name']}: "
                f"sc ore={r.get('_poi_score', 0):.1f}"
            )

    # Generate explore loops only for the final selected routes.
    # Runs at most max_routes times (2-3) instead of once per candidate (10-20).
    for route in diverse_results:
        for leg in route.get("legs", []):
            if leg.get("type") == "walk" and "_explore_lat" in leg:
                exp_lat = leg.pop("_explore_lat")
                exp_lon = leg.pop("_explore_lon")
                exp_walk_m = leg.pop("_explore_walk_m")
                try:
                    dest_G = get_graph_for_region(exp_lat, exp_lon)
                    dest_start_node = nearest_node_for_region(exp_lat, exp_lon)
                    explore_loops = generate_loop_routes(
                        dest_G,
                        dest_start_node,
                        target_distance=exp_walk_m,
                        k=3,
                    )
                    if explore_loops:
                        loop = explore_loops[0]
                        leg["distance_m"] = round(
                            loop["properties"]["total_length_m"], 1
                        )
                        leg["duration_seconds"] = loop["properties"]["duration_s"]
                        leg["coordinates"] = loop["geometry"]["coordinates"]
                except Exception:
                    pass  # Leave as straight-line fallback

    # Clean up internal scoring fields
    for route in diverse_results:
        route.pop("_poi_score", None)

    return diverse_results


def rank_routes_by_diversity(routes, max_results=5):
    """
    Rank and filter routes to ensure diversity.

    Args:
        routes: List of route dicts (both walking and multimodal)
        max_results: Maximum routes to return

    Returns:
        Filtered and ranked list
    """

    if len(routes) <= max_results:
        return routes

    # Seperate by type
    walking = [r for r in routes if r.get("type") == "walking"]
    multimodal = [r for r in routes if r.get("type") == "multimodal"]

    # Keep top walking routes by score
    walking = sorted(
        walking, key=lambda r: r.get("properties", {}).get("score", 0), reverse=True
    )[: max_results // 2]

    # Keep diverse multi-modal routes (different routes)
    multimodal_diverse = []
    used_routes = set()

    for route in multimodal:
        route_name = route.get("uses_route")
        if route_name not in used_routes:
            multimodal_diverse.append(route)
            used_routes.add(route_name)

            if len(multimodal_diverse) >= max_results // 2:
                break

    # Combine + return
    result = walking + multimodal_diverse
    return result[:max_results]


def suggest_mixed_routes(
    lat,
    lon,
    time_min=60,
    pace=80.0,
    max_walk_m=600,
    include_transit=True,
    is_loop=True,
    include_circular=False,
    modes=None,
    k=3,
    seen_poi_ids=None,
    seen_destination_stops=None,
):
    """
    Generate mixed route suggestions: walking + transit-assisted.

    Args:
        lat, lon: Starting coordinates
        time_min: Time budget in minutes
        pace: Walking pace in m/min
        max_walk_m: Max walk to transit stops
        include_transit: Whether to include transit routes
        modes: Transit modes to use
        k: Number of walking routes to generate

    Returns:
        Dict with routes list
    """

    all_routes = []

    # 1. Generate pure walking routes
    print(f"\n=== Generating walking routes ===")

    try:
        G = get_graph_for_region(lat, lon)
        start_node = nearest_node_for_region(lat, lon)
        target_distance = pace * time_min

        if is_loop:
            walking_routes = generate_loop_routes(
                G, start_node, target_distance, k, near_kind=None, radius_m=400.0
            )
        else:
            walking_routes = generate_non_loop_routes(
                G, start_node, target_distance, k, near_kind=None, radius_m=400.0
            )

        # Add type marker
        for route in walking_routes:
            route["type"] = "walking"
            route["route_type"] = "loop" if is_loop else "non-loop"

        all_routes.extend(walking_routes)
        print(f"Generated {len(walking_routes)} walking routes")

    except Exception as e:
        print(f"Error generating walking routes: {e}")

    # 2. Generate transit-assisted routes
    if include_transit:
        print(f"\n=== Generating transit-assisted routes ===")
        try:
            transit_routes = generate_transit_assisted_routes(
                lat,
                lon,
                time_min=time_min,
                max_walk_m=max_walk_m,
                modes=modes,
                max_routes=5,
                seen_poi_ids=seen_poi_ids,
                seen_destination_stops=seen_destination_stops,
            )

            all_routes.extend(transit_routes)
            print(f"Generated {len(transit_routes)} transit routes")

        except Exception as e:
            print(f"Error generating transit routes: {e}")

    if include_circular:
        try:
            circular_routes = generate_circular_transit_loop_routes(
                lat,
                lon,
                time_min=time_min,
                max_walk_m=max_walk_m,
                modes=modes,
                pace=pace,
                max_routes=3,
                seen_destination_stops=seen_destination_stops or []
            )
            all_routes.extend(circular_routes)
            print(f"Generated {len(circular_routes)} circular routes")
        except Exception as e:
            print(f"Error generating circular routes: {e}")

    # 4. Rank by diversity
    final_routes = rank_routes_by_diversity(all_routes, max_results=10)

    print(f"\n=== Final: {len(final_routes)} total routes ===")

    shown_poi_ids = list({
        r.get("destination_poi_id") or r.get("end_poi_id")
        for r in final_routes
        if r.get("destination_poi_id") or r.get("end_poi_id")
    })
    shown_destination_stops = list({
        r.get("destination_stop_name") or r.get("destination_name")
        for r in final_routes
        if r.get("destination_stop_name") or r.get("destination_name")
    })

    return {
        "routes": final_routes,
        "shown_poi_ids": shown_poi_ids,
        "shown_destination_stops": shown_destination_stops,
        "meta": {
            "origin": {"lat": lat, "lon": lon},
            "time_budget_minutes": time_min,
            "walking_routes": len(
                [r for r in final_routes if r.get("type") == "walking"]
            ),
            "multimodal_routes": len(
                [r for r in final_routes if r.get("type") == "multimodal"]
            ),
            "circular_routes": len(
                [r for r in final_routes if r.get("type") == "circular-multimodal"]
            ),
        },
    }


def generate_loop_at_location(lat, lon, time_min, pace=80.0):
    """
    Generate a walking loop starting and ending at a specific location.

    Args:
        lat, lon: Center point for the loop
        time_min: Time available for walking (minutes)
        pace: Walking pace in m/min

    Returns:
        Dict with loop route info, or None if no loop found
    """
    try:
        # Load walking graph
        G = get_graph_for_region(lat, lon)
        start_node = nearest_node_for_region(lat, lon)

        # Calculate target distance
        target_distance = pace * time_min

        # Use existing loop generation algorithm
        loops = generate_loop_routes(
            G=G,
            start=start_node,
            target_distance=target_distance,
            k=3,  # k=3 gives enough candidates to survive length-bound rejections
            near_kind=None,
            radius_m=400.0,
        )

        if loops:
            return loops[0]

        return None

    except Exception as e:
        print(f"Error generating loop at ({lat}, {lon}): {e}")
        return None


def find_return_routes(
    from_stop, target_lat, target_lon, after_time, max_stops_back=15
):
    """
    Find transit routes from a stop that go back toward a target location.

    Args:
        from_stop: TransitStop object (where we are)
        target_lat, target_lon: Where we want to go back to
        after_time: Earliest departure time (datetime.time)
        max_stops_back: Maximum stops to search for getting back

    Returns:
        List of return route options
    """
    # Get all departures from this stop after the given time
    now = datetime.now()
    current_date = now.date()
    end_time = (datetime.combine(current_date, after_time) + timedelta(hours=2)).time()

    # Get current weekday
    weekday = now.strftime("%A").lower()

    # Find active services
    date_str = current_date.strftime("%Y-%m-%d")

    filter_kwargs = {
        weekday: True,
        "start_date__lte": date_str,
        "end_date__gte": date_str,
    }

    active_services = list(
        ServiceCalendar.objects.filter(**filter_kwargs).values_list(
            "service_id", flat=True
        )
    )

    if not active_services:
        return []

    # Get departures
    departures = (
        StopTime.objects.filter(
            stop_id=from_stop.stop_id,
            trip__service_id__in=active_services,
            departure_time__gte=after_time,
            departure_time__lte=end_time,
        )
        .select_related("trip__route")
        .order_by("departure_time")[:20]  # Check more routes for returns
    )

    return_options = []

    for dep in departures:
        # Get future stops on this trip
        future_stops = (
            StopTime.objects.filter(
                trip_id=dep.trip_id,
                stop_sequence__gt=dep.stop_sequence,
                stop_sequence__lte=dep.stop_sequence + max_stops_back,
            )
            .select_related("stop")
            .order_by("stop_sequence")
        )

        # Find stops that are closer to target than current location
        from_distance = haversine_distance(
            from_stop.geom.y, from_stop.geom.x, target_lat, target_lon
        )

        for future_st in future_stops:
            to_distance = haversine_distance(
                future_st.stop.geom.y, future_st.stop.geom.x, target_lat, target_lon
            )

            # This stop is closer to target
            if to_distance < from_distance * 0.7:  # At least 30% closer
                return_options.append(
                    {
                        "from_stop_id": dep.stop_id,
                        "to_stop_id": future_st.stop_id,
                        "to_stop_name": future_st.stop.stop_name,
                        "to_lat": future_st.stop.geom.y,
                        "to_lon": future_st.stop.geom.x,
                        "route_id": dep.trip.route_id,
                        "route_short_name": dep.trip.route.route_short_name,
                        "route_long_name": dep.trip.route.route_long_name,
                        "route_color": dep.trip.route.route_color or "CCCCCC",
                        "headsign": dep.trip.trip_headsign,
                        "departure_time": dep.departure_time,
                        "arrival_time": future_st.arrival_time,
                        "distance_to_target": to_distance,
                    }
                )

    # Sort by closest to target
    return_options.sort(key=lambda x: x["distance_to_target"])

    return return_options[:5]  # Top 5 return options


def haversine_distance(lat1, lon1, lat2, lon2):
    """
    Calculate haversine distance between two points in meters.
    """

    R = 6371000  # Earth radius in meters

    lat1, lon1, lat2, lon2 = map(radians, [lat1, lon1, lat2, lon2])
    dlat = lat2 - lat1
    dlon = lon2 - lon1

    a = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlon / 2) ** 2
    c = 2 * atan2(sqrt(a), sqrt(1 - a))

    return R * c


def _to_time(t):
    """Convert a time value to datetime.time, handling HH:MM:SS strings."""
    if isinstance(t, str):
        parts = t.split(":")
        h, m, s = int(parts[0]), int(parts[1]), int(parts[2]) if len(parts) > 2 else 0
        # GTFS allows hours >= 24 for trips past midnight
        h = h % 24
        from datetime import time as dt_time

        return dt_time(h, m, s)
    return t  # already a datetime.time


def time_diff_minutes(time1, time2):
    """Calculate difference between two times in minutes. Handles string times and midnight crossover."""
    t1 = _to_time(time1)
    t2 = _to_time(time2)
    dt1 = datetime.combine(datetime.today(), t1)
    dt2 = datetime.combine(datetime.today(), t2)
    diff = (dt2 - dt1).total_seconds() / 60
    # Handle midnight crossover (e.g. depart 23:50, arrive 00:10)
    if diff < -60:
        diff += 24 * 60
    return diff


def format_time_hhmm(t):
    """Format a time value (string or datetime.time) as HH:MM."""
    if isinstance(t, str):
        parts = t.split(":")
        h = int(parts[0]) % 24
        return f"{h:02d}:{parts[1]}"
    return t.strftime("%H:%M")


def generate_circular_transit_loop_routes(
    lat, lon, time_min=60, max_walk_m=600, modes=None, pace=80.0, max_routes=5, seen_destination_stops=None
):
    """
    Generate circular routes: Transit -> Loop at destination -> Transit back.

    Args:
        lat, lon: Starting coordinates
        time_min: Total time budget in minutes
        max_walk_m: Max walking distance to/from transit stops
        modes: List of transit modes to use
        pace: Walking pace in m/min
        max_routes: Maximum number of routes to return

    Returns:
        List of circular multi-modal route dicts
    """
    results = []

    print(f"\n=== Generating Circular Transit-Loop-Transit Routes ===")
    print(f"Origin: ({lat}, {lon}), Time: {time_min} min")

    try:
        G = get_graph_for_region(lat, lon)
    except Exception:
        G = None

    # Find nearby transit stops
    nearby_stops = find_nearby_stops(lat, lon, max_walk_m, modes)
    if not nearby_stops:
        print(f"No transit stops found within {max_walk_m}m")
        return []

    print(f"Found {len(nearby_stops)} nearby stops")

    # Batch query all stops at once
    stop_ids = [s.stop_id for s in nearby_stops[:2]]
    departures_by_stop = get_upcoming_departures_batch(
        stop_ids, next_hours=1, limit_per_stop=5
    )

    # For each nearby stop, get departures
    for origin_stop in nearby_stops[:2]:  # Top 2 nearest stops
        print(f"\nChecking stop: {origin_stop.stop_name}")

        departures = departures_by_stop.get(origin_stop.stop_id, [])

        if not departures:
            continue

        print(f"Found {len(departures)} departures")

        # For each departure, sample destinations
        for departure in departures:
            destinations = sample_destinations_on_route(
                departure_stop_id=departure["stop_id"],
                route_id=departure["route_id"],
                trip_id=departure["trip_id"],
                min_stops=4,  # At least 4 stops away
                max_stops=12,  # Not more than 12 stops
            )

            if not destinations:
                continue

            print(
                f"Route {departure['route_short_name']}: {len(destinations)} destinations"
            )

            # For each destination, try to build circular route
            for dest in destinations[:2]:  # Top 2 destinations per route
                if seen_destination_stops and dest["stop_name"] in seen_destination_stops:
                    print(f"Skipping already-seen destination: {dest['stop_name']}")
                    continue
                try:
                    # Calculate times
                    walk_to_origin_stop = (
                        origin_stop.distance.m / pace
                    )  # pace is m/min, result is minutes
                    outbound_transit_time = time_diff_minutes(
                        departure["departure_time"], dest["arrival_time"]
                    )

                    print(f"Destination: {dest['stop_name']}")
                    print(f"Walk to stop: {walk_to_origin_stop:.1f} min")
                    print(f"Outbound transit: {outbound_transit_time:.1f} min")

                    # Find return transit options
                    # Assume we need to be at destination stop at least 30 min after arrival for loop
                    min_loop_time = 20  # Minimum loop time
                    estimated_return_time = datetime.combine(
                        datetime.today(), _to_time(dest["arrival_time"])
                    ) + timedelta(minutes=min_loop_time)

                    return_routes = find_return_routes(
                        from_stop=TransitStop.objects.get(stop_id=dest["stop_id"]),
                        target_lat=lat,
                        target_lon=lon,
                        after_time=estimated_return_time.time(),
                        max_stops_back=12,
                    )

                    if not return_routes:
                        print("No return routes found")
                        continue

                    print(f"Found {len(return_routes)} return options")

                    # Try each return option
                    for return_route in return_routes[:2]:  # Top 2 return options
                        return_transit_time = time_diff_minutes(
                            return_route["departure_time"], return_route["arrival_time"]
                        )

                        # Calculate walking distance from return stop to home
                        walk_home_distance = (
                            haversine_distance(
                                return_route["to_lat"], return_route["to_lon"], lat, lon
                            )
                            * 1.3
                        )  # Road factor
                        walk_home_time = walk_home_distance / pace  # pace is m/min

                        # Calculate available time for loop
                        wait_time = time_diff_minutes(
                            dest["arrival_time"], return_route["departure_time"]
                        )

                        # Need at least 5 min to walk between stops if different
                        if dest["stop_id"] != return_route["from_stop_id"]:
                            transfer_walk_distance = haversine_distance(
                                dest["lat"],
                                dest["lon"],
                                return_route["to_lat"],
                                return_route["to_lon"],
                            )
                            if transfer_walk_distance > max_walk_m:
                                continue  # Too far to walk between stops
                            transfer_walk_time = (
                                transfer_walk_distance / pace
                            )  # pace is m/min
                        else:
                            transfer_walk_time = 0

                        # Total time calculation
                        total_transit_and_walks = (
                            walk_to_origin_stop
                            + outbound_transit_time
                            + transfer_walk_time
                            + return_transit_time
                            + walk_home_time
                            + 5  # Buffer for waiting/boarding
                        )

                        available_loop_time = time_min - total_transit_and_walks

                        print(
                            f"          Return via {return_route['route_short_name']}: {return_transit_time:.1f} min"
                        )
                        print(
                            f"          Available loop time: {available_loop_time:.1f} min"
                        )

                        # Need at least 15 minutes for a meaningful loop
                        if available_loop_time < 15:
                            print(f"          Not enough time for loop")
                            continue

                        # Generate walking loop at destination
                        loop = generate_loop_at_location(
                            lat=dest["lat"],
                            lon=dest["lon"],
                            time_min=available_loop_time,
                            pace=pace,
                        )

                        if not loop:
                            print(f"          Could not generate loop")
                            continue

                        # Loop is a GeoJSON Feature - extract properties
                        loop_props = loop.get("properties", loop)
                        loop_length_m = loop_props["total_length_m"]
                        loop_duration_s = loop_props["duration_s"]
                        loop_geometry = loop.get("geometry")
                        loop_route_type = loop_props.get("route_type", "loop")

                        print(f"           Generated loop: {loop_length_m:.0f}m")

                        # Build complete circular route
                        legs = []

                        # Leg 1: Walk to origin stop
                        legs.append(
                            walk_between_coords(
                                lat, lon, origin_stop.geom.y, origin_stop.geom.x, G
                            )
                            or {
                                "type": "walk",
                                "distance_m": origin_stop.distance.m,
                                "duration_seconds": int(walk_to_origin_stop * 60),
                                "from": {"lat": lat, "lon": lon},
                                "to": {
                                    "lat": origin_stop.geom.y,
                                    "lon": origin_stop.geom.x,
                                },
                            }
                        )

                        # Leg 2: Outbound transit
                        legs.append(
                            {
                                "type": "transit",
                                "from_stop_id": departure["stop_id"],
                                "to_stop_id": dest["stop_id"],
                                "from": {
                                    "lat": origin_stop.geom.y,
                                    "lon": origin_stop.geom.x,
                                },
                                "to": {"lat": dest["lat"], "lon": dest["lon"]},
                                "from_stop_name": origin_stop.stop_name,
                                "to_stop_name": dest["stop_name"],
                                "route_short_name": departure["route_short_name"],
                                "route_long_name": departure["route_long_name"],
                                "route_color": departure["route_color"],
                                "headsign": departure["headsign"],
                                "depart_time": format_time_hhmm(
                                    departure["departure_time"]
                                ),
                                "arrive_time": format_time_hhmm(dest["arrival_time"]),
                            }
                        )

                        # Leg 3: Walking loop at destination
                        legs.append(
                            {
                                "type": "walk_loop",
                                "distance_m": loop_length_m,
                                "duration_seconds": loop_duration_s,
                                "from": {"lat": dest["lat"], "lon": dest["lon"]},
                                "to": {"lat": dest["lat"], "lon": dest["lon"]},
                                "geometry": loop_geometry,
                                "route_type": loop_route_type,
                            }
                        )

                        # Leg 4: Return transit
                        legs.append(
                            {
                                "type": "transit",
                                "from_stop_id": return_route["from_stop_id"],
                                "to_stop_id": return_route["to_stop_id"],
                                # Leg 4: Return transit — check if from_lat/to_lat exist in return_route
                                "from": {
                                    "lat": return_route.get("from_lat") or dest["lat"],
                                    "lon": return_route.get("from_lon") or dest["lon"],
                                },
                                "to": {
                                    "lat": return_route["to_lat"],
                                    "lon": return_route["to_lon"],
                                },
                                "from_stop_name": dest["stop_name"],
                                "to_stop_name": return_route["to_stop_name"],
                                "route_short_name": return_route["route_short_name"],
                                "route_long_name": return_route["route_long_name"],
                                "route_color": return_route["route_color"],
                                "headsign": return_route["headsign"],
                                "depart_time": format_time_hhmm(
                                    return_route["departure_time"]
                                ),
                                "arrive_time": format_time_hhmm(
                                    return_route["arrival_time"]
                                ),
                            }
                        )

                        # Leg 5: Walk home
                        legs.append(
                            walk_between_coords(
                                return_route["to_lat"],
                                return_route["to_lon"],
                                lat,
                                lon,
                                G,
                            )
                            or {
                                "type": "walk",
                                "distance_m": walk_home_distance,
                                "duration_seconds": int(walk_home_time * 60),
                                "from": {
                                    "lat": return_route["to_lat"],
                                    "lon": return_route["to_lon"],
                                },
                                "to": {"lat": lat, "lon": lon},
                            }
                        )

                        # Calculate totals
                        total_walk_m = (
                            origin_stop.distance.m + loop_length_m + walk_home_distance
                        )

                        total_time_minutes = int(
                            walk_to_origin_stop
                            + outbound_transit_time
                            + (loop_duration_s / 60)
                            + return_transit_time
                            + walk_home_time
                            + 5  # Waiting/boarding buffer
                        )

                        # Create route dict
                        route = {
                            "type": "circular-multimodal",
                            "route_type": "transit-loop-transit",
                            "total_time_minutes": total_time_minutes,
                            "total_walk_m": round(total_walk_m, 1),
                            "loop_walk_m": loop.get("properties", loop).get(
                                "total_length_m", 0
                            ),
                            "num_transfers": 1,  # One transfer for return
                            "departure_time": format_time_hhmm(
                                departure["departure_time"]
                            ),
                            "arrival_time": format_time_hhmm(
                                return_route["arrival_time"]
                            ),
                            "destination_name": dest["stop_name"],
                            "uses_routes": f"{departure['route_short_name']}, {return_route['route_short_name']}",
                            "legs": legs,
                            "properties": {
                                "score": loop.get("properties", {}).get("score", 0.5),
                                "outbound_route": departure["route_short_name"],
                                "return_route": return_route["route_short_name"],
                                "loop_location": dest["stop_name"],
                            },
                        }

                        results.append(route)
                        print(f"Created circular route!")

                        if len(results) >= max_routes:
                            return results

                except Exception as e:
                    print(f"Error: {e}")
                    traceback.print_exc()
                    continue

    print(f"\n=== Generated {len(results)} circular routes ===\n")
    return results
