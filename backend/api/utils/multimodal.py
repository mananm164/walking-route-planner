"""
Multimodal Route Orchestrator
Combines A* walking with CSA transit routing to produce
end-to-end multi-modal journeys between two coordinates.
"""

import networkx as nx
from datetime import datetime, timedelta
from django.contrib.gis.geos import Point
from django.contrib.gis.measure import D
from django.contrib.gis.db.models.functions import Distance

from transit.models import TransitStop
from pois.models import tiles_for_radius
from api.utils.graph import (
    nearest_node,
    path_length_m,
    path_coords_lonlat,
    astar_heuristic,
)
from api.utils.graph_cache import get_graph_for_region
from api.utils.csa_cache import get_or_build_csa_connections
from api.utils.transit_router import (
    find_transit_route,
    build_connections,
    csa_earliest_arrival,
)

# Walking speed in meters per minute (default pace)
WALK_PACE_M_PER_MIN = 80.0

# Mode-diverse candidate selection constants.
MAX_PER_TYPE = {"bus": 4, "tram": 2, "train": 2}
MAX_TOTAL = 8

# Minimum straight-line distance between two selected stops of the same type.
MIN_SPREAD_M = 150.0

# All stop_type values present in the TransitStop model.
ALL_STOP_TYPES = ("bus", "tram", "train")


def _haversine_m(lat1, lon1, lat2, lon2):
    """Haversine distance in metres between two (lat, lon) points."""
    import math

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


def find_nearby_stops(lat, lon, max_distance_m=500, modes=None, depart_time=None):
    """
    Find transit stops near a coordinate using mode-diverse, geographically
    spread candidate selection.

    Query plan:
      1. tile_id IN (tiles)    — B-tree pre-filter
      2. geom__dwithin         — precise geography check
      3. order by distance     — closest candidates processed first
      4. Type bucketing        — up to MAX_PER_TYPE[type] per mode
      5. Spread filter         — skip stops within MIN_SPREAD_M of an already
                                 selected stop of the same type

    Args:
        lat:            Latitude
        lon:            Longitude
        max_distance_m: Search radius in metres (default 500 m)
        modes:          Optional list of stop_type strings to restrict to.
                        When None, all types are considered.

    Returns:
        List of up to MAX_TOTAL TransitStop objects.
    """
    location = Point(lon, lat, srid=4326)

    tiles = tiles_for_radius(lat, lon, max_distance_m)

    qs = (
        TransitStop.objects.filter(tile_id__in=tiles)
        .filter(geom__dwithin=(location, D(m=max_distance_m)))
        .annotate(distance=Distance("geom", location))
        .order_by("distance")
    )

    # When caller restricts modes, skip spread logic - just return closest N
    if modes:
        qs = qs.filter(stop_type__in=modes)
        return list(qs[:MAX_TOTAL])

    # Fetch generously so the spread filter has enough candidates to work with.
    fetch_limit = MAX_TOTAL * sum(MAX_PER_TYPE.values())
    candidates = list(qs[:fetch_limit])

    def _apply_spread_filter(candidate_list):
        """Run type-bucketing + spread filter on a list of candidates."""
        type_buckets = {t: [] for t in ALL_STOP_TYPES}
        selected_coords = {t: [] for t in ALL_STOP_TYPES}

        for stop in candidate_list:
            stype = stop.stop_type
            bucket = type_buckets.get(stype)
            if bucket is None:
                continue
            cap = MAX_PER_TYPE.get(stype, 2)
            if len(bucket) >= cap:
                continue
            stop_lon, stop_lat = stop.geom.coords
            too_close = any(
                _haversine_m(stop_lat, stop_lon, sel_lat, sel_lon) < MIN_SPREAD_M
                for sel_lat, sel_lon in selected_coords[stype]
            )
            if too_close:
                continue
            bucket.append(stop)
            selected_coords[stype].append((stop_lat, stop_lon))

        return sorted(
            [s for bucket in type_buckets.values() for s in bucket],
            key=lambda s: s.distance,
        )[:MAX_TOTAL]

    diverse = _apply_spread_filter(candidates)

    if depart_time is not None and diverse:
        from transit.models import StopTime
        from datetime import datetime as _dt

        window_start = (
            _dt.combine(_dt.today(), depart_time) - timedelta(hours=1)
        ).time()
        window_end = (_dt.combine(_dt.today(), depart_time) + timedelta(hours=2)).time()

        selected_ids = [s.stop_id for s in diverse]
        active_ids = set(
            StopTime.objects.filter(
                stop_id__in=selected_ids,
                departure_time__gte=window_start,
                departure_time__lte=window_end,
            )
            .values_list("stop_id", flat=True)
            .distinct()
        )

        if len(active_ids) < 2:
            print(
                f"[find_nearby_stops] Only {len(active_ids)} selected stop(s) "
                f"have service near {depart_time} — re-selecting with time filter"
            )
            all_candidate_ids = [s.stop_id for s in candidates]
            active_candidate_ids = set(
                StopTime.objects.filter(
                    stop_id__in=all_candidate_ids,
                    departure_time__gte=window_start,
                    departure_time__lte=window_end,
                )
                .values_list("stop_id", flat=True)
                .distinct()
            )
            time_filtered = [s for s in candidates if s.stop_id in active_candidate_ids]
            if time_filtered:
                diverse = _apply_spread_filter(time_filtered)

    return diverse


def walk_between_coords(from_lat, from_lon, to_lat, to_lon, G):
    """
    Calculate a walking leg between two coordinates using A*.

    Args:
        from_lat, from_lon: Origin coordinates
        to_lat, to_lon:     Destination coordinates
        G:                  Simplified walking graph (DiGraph)

    Returns:
        Dict with walking leg info, or None if no path found.
    """
    try:
        from_node = nearest_node(G, from_lat, from_lon)
        to_node = nearest_node(G, to_lat, to_lon)
    except ValueError:
        return None

    if from_node == to_node:
        return {
            "type": "walk",
            "distance_m": 0,
            "duration_seconds": 0,
            "from": {"lat": from_lat, "lon": from_lon},
            "to": {"lat": to_lat, "lon": to_lon},
            "coordinates": [[from_lon, from_lat]],
        }

    try:
        path = nx.astar_path(
            G,
            from_node,
            to_node,
            heuristic=lambda u, v: astar_heuristic(u, v, G),
            weight="length",
        )
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        return None

    distance_m = path_length_m(G, path)
    duration_seconds = int((distance_m / WALK_PACE_M_PER_MIN) * 60)
    coords = path_coords_lonlat(G, path)

    return {
        "type": "walk",
        "distance_m": round(distance_m, 1),
        "duration_seconds": duration_seconds,
        "from": {"lat": from_lat, "lon": from_lon},
        "to": {"lat": to_lat, "lon": to_lon},
        "coordinates": coords,
    }


def format_transit_leg(connection):
    """
    Format a single CSA connection into a leg dict.
    """
    if connection.connection_type == "transit":
        return {
            "type": "transit",
            "from_stop_id": connection.from_stop_id,
            "to_stop_id": connection.to_stop_id,
            "depart_time": connection.depart_time.strftime("%H:%M"),
            "arrive_time": connection.arrive_time.strftime("%H:%M"),
            "route_short_name": connection.route_short_name,
            "route_long_name": connection.route_long_name,
            "route_color": connection.route_color or "CCCCCC",
            "headsign": connection.headsign,
        }
    else:
        return {
            "type": "transfer_walk",
            "from_stop_id": connection.from_stop_id,
            "to_stop_id": connection.to_stop_id,
            "walk_time_seconds": connection.walk_time_seconds,
            "duration_seconds": connection.walk_time_seconds,
        }


def _merge_transit_legs(legs):
    """
    Merge consecutive transit legs on the same route into a single leg.
    CSA returns one connection per stop pair — this collapses them into
    board/alight legs for cleaner display and accurate transfer counting.
    """
    if not legs:
        return legs

    merged = []
    i = 0
    while i < len(legs):
        leg = legs[i]
        if leg["type"] != "transit":
            merged.append(leg)
            i += 1
            continue

        current_route = leg.get("route_short_name")
        board_stop = leg["from_stop_id"]
        alight_stop = leg["to_stop_id"]
        depart_time = leg.get("depart_time")
        arrive_time = leg.get("arrive_time")

        j = i + 1
        while j < len(legs):
            next_leg = legs[j]
            if (
                next_leg["type"] == "transit"
                and next_leg.get("route_short_name") == current_route
                and next_leg["from_stop_id"] == alight_stop
            ):
                alight_stop = next_leg["to_stop_id"]
                arrive_time = next_leg.get("arrive_time")
                j += 1
            else:
                break

        merged.append(
            {
                "type": "transit",
                "from_stop_id": board_stop,
                "to_stop_id": alight_stop,
                "depart_time": depart_time,
                "arrive_time": arrive_time,
                "route_short_name": current_route,
                "route_long_name": leg.get("route_long_name"),
                "route_color": leg.get("route_color"),
                "headsign": leg.get("headsign"),
            }
        )
        i = j

    return merged


def get_stop_coords(stop_id):
    """
    Return (lat, lon) for a stop_id, or None if not found.
    """
    try:
        stop = TransitStop.objects.get(stop_id=stop_id)
        return stop.geom.y, stop.geom.x
    except TransitStop.DoesNotExist:
        return None



# Core orchestrator  (Optimisation 2: coordinate forwarding)
def build_multimodal_route(
    from_lat,
    from_lon,
    to_lat,
    to_lon,
    depart_time=None,
    max_walk_m=1000,
    max_transfers=2,
    modes=None,
):
    """
    Build a single multi-modal route between two coordinates.

    Args:
        from_lat, from_lon: Origin coordinates
        to_lat, to_lon:     Destination coordinates
        depart_time:        datetime.time, defaults to now
        max_walk_m:         Max walking distance to/from stop in metres
        max_transfers:      Max transit transfers allowed
        modes:              List of transit modes e.g. ['bus', 'tram']

    Returns:
        Dict with full journey details, or None if no route found.
    """
    if depart_time is None:
        depart_time = datetime.now().time()

    origin_graph = get_graph_for_region(from_lat, from_lon)
    dest_graph = get_graph_for_region(to_lat, to_lon)

    origin_stops = find_nearby_stops(
        from_lat, from_lon, max_walk_m, modes, depart_time=depart_time
    )
    dest_stops = find_nearby_stops(
        to_lat, to_lon, max_walk_m, modes, depart_time=depart_time
    )

    if not origin_stops or not dest_stops:
        return None

    origin_stop_ids = [s.stop_id for s in origin_stops]
    dest_stop_ids = [s.stop_id for s in dest_stops]

    target_date = datetime.now().date()

    transit_conns, footpath_conns = get_or_build_csa_connections(
        target_date=target_date,
        depart_after=depart_time,
        origin_lat=from_lat,
        origin_lon=from_lon,
        dest_lat=to_lat,
        dest_lon=to_lon,
    )

    if not transit_conns:
        return None

    csa_result = csa_earliest_arrival(
        start_stop_ids=origin_stop_ids,
        end_stop_ids=dest_stop_ids,
        depart_time=depart_time,
        transit_connections=transit_conns,
        footpath_connections=footpath_conns,
        max_transfers=max_transfers,
    )

    if not csa_result or not csa_result["connections"]:
        return None

    first_conn = csa_result["connections"][0]
    last_conn = csa_result["connections"][-1]

    first_stop_coords = get_stop_coords(first_conn.from_stop_id)
    last_stop_coords = get_stop_coords(last_conn.to_stop_id)

    if not first_stop_coords or not last_stop_coords:
        return None

    first_stop_lat, first_stop_lon = first_stop_coords
    last_stop_lat, last_stop_lon = last_stop_coords

    walk_to_stop = walk_between_coords(
        from_lat, from_lon, first_stop_lat, first_stop_lon, origin_graph
    )
    walk_from_stop = walk_between_coords(
        last_stop_lat, last_stop_lon, to_lat, to_lon, dest_graph
    )

    legs = []
    if walk_to_stop and walk_to_stop["distance_m"] > 0:
        legs.append(walk_to_stop)

    for conn in csa_result["connections"]:
        legs.append(format_transit_leg(conn))

    if walk_from_stop and walk_from_stop["distance_m"] > 0:
        legs.append(walk_from_stop)

    if not legs:
        return None

    legs = _merge_transit_legs(legs)

    def _enrich_transit_legs(legs):
        """Attach from/to stop coordinates to transit legs for map rendering."""
        for leg in legs:
            if leg["type"] != "transit":
                continue
            from_coords = get_stop_coords(leg["from_stop_id"])
            to_coords = get_stop_coords(leg["to_stop_id"])
            if from_coords:
                leg["from"] = {"lat": from_coords[0], "lon": from_coords[1]}
            if to_coords:
                leg["to"] = {"lat": to_coords[0], "lon": to_coords[1]}
        return legs

    legs = _enrich_transit_legs(legs)

    total_walk_m = sum(leg["distance_m"] for leg in legs if leg["type"] == "walk")
    total_walk_seconds = sum(
        leg["duration_seconds"] for leg in legs if leg["type"] == "walk"
    )
    transit_time_seconds = csa_result["total_time_seconds"]
    total_time_seconds = total_walk_seconds + transit_time_seconds
    total_time_minutes = total_time_seconds // 60

    return {
        "total_time_minutes": total_time_minutes,
        "total_walk_m": round(total_walk_m, 1),
        "num_transfers": csa_result["num_transfers"],
        "departure_time": depart_time.strftime("%H:%M"),
        "arrival_time": csa_result["arrival_time"].strftime("%H:%M"),
        "legs": legs,
    }


def find_multimodal_routes(
    from_lat,
    from_lon,
    to_lat,
    to_lon,
    depart_time=None,
    max_walk_m=1000,
    max_transfers=3,
    modes=None,
):
    """
    Find multi-modal routes between two coordinates.
    Falls back to a pure walking route if no transit route is found.
    """
    if depart_time is None:
        depart_time = datetime.now().time()

    routes = []
    errors = []

    try:
        route = build_multimodal_route(
            from_lat=from_lat,
            from_lon=from_lon,
            to_lat=to_lat,
            to_lon=to_lon,
            depart_time=depart_time,
            max_walk_m=max_walk_m,
            max_transfers=max_transfers,
            modes=modes,
        )
        if route:
            routes.append(route)
    except Exception as e:
        import traceback

        print(f"\n[ERROR] Exception in multimodal routing:")
        print(f"Error type: {type(e).__name__}")
        print(f"Error message: {str(e)}")
        traceback.print_exc()
        errors.append(f"Transit routing error: {str(e)}")

    if not routes:
        try:
            G = get_graph_for_region(from_lat, from_lon)
            walk_leg = walk_between_coords(from_lat, from_lon, to_lat, to_lon, G)
            if walk_leg:
                routes.append(
                    {
                        "total_time_minutes": walk_leg["duration_seconds"] // 60,
                        "total_walk_m": walk_leg["distance_m"],
                        "num_transfers": 0,
                        "departure_time": depart_time.strftime("%H:%M"),
                        "arrival_time": (
                            datetime.combine(datetime.today(), depart_time)
                            + timedelta(seconds=walk_leg["duration_seconds"])
                        )
                        .time()
                        .strftime("%H:%M"),
                        "legs": [walk_leg],
                        "fallback": True,
                    }
                )
        except Exception as e:
            errors.append(f"Walking fallback error: {str(e)}")
            print(f"[multimodal] Walking fallback error: {e}")

    return {
        "routes": routes,
        "meta": {
            "origin": {"lat": from_lat, "lon": from_lon},
            "destination": {"lat": to_lat, "lon": to_lon},
            "requested_modes": modes or ["bus", "tram", "train"],
            "routes_found": len(routes),
            "errors": errors,
        },
    }
