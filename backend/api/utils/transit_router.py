"""
Transit Router - Connection Scan Algorithm (CSA)
Finds optimal transit routes using timetables.
"""

import bisect
import math
from datetime import datetime, timedelta, time as datetime_time
from collections import defaultdict

from transit.models import (
    StopTime,
    TransitTrip,
    ServiceCalendar,
    TransferConnection,
    TransitStop,
)
from pois.models import tiles_for_radius, TILE_SIZE_LAT, TILE_SIZE_LON

# Default time window: load connections up to this many hours ahead of
# the requested departure.
DEFAULT_WINDOW_HOURS = 3

# Minimum spatial buffer in metres added around the origin-destination
# bounding box when computing relevant tile_ids.
SPATIAL_BUFFER_MIN_M = 3_000  # minimum 3 km buffer regardless of distance
SPATIAL_BUFFER_SCALE = 0.5  # 50% of straight-line distance added each side


class TransitConnection:
    """One transit leg: a single trip between two consecutive stops."""

    __slots__ = (
        "from_stop_id",
        "to_stop_id",
        "depart_time",
        "arrive_time",
        "trip_id",
        "route_short_name",
        "route_long_name",
        "route_color",
        "headsign",
        "connection_type",
        "_depart_seconds",
    )

    def __init__(
        self,
        from_stop_id,
        to_stop_id,
        depart_time,
        arrive_time,
        trip_id,
        route_short_name,
        route_long_name,
        route_color,
        headsign,
    ):
        self.from_stop_id = from_stop_id
        self.to_stop_id = to_stop_id
        self.depart_time = depart_time
        self.arrive_time = arrive_time
        self.trip_id = trip_id
        self.route_short_name = route_short_name
        self.route_long_name = route_long_name
        self.route_color = route_color
        self.headsign = headsign
        self.connection_type = "transit"
        # Pre-compute seconds-since-midnight for O(1) bisect comparison
        self._depart_seconds = _time_to_seconds(depart_time)

    def __repr__(self):
        return (
            f"Transit({self.from_stop_id} → {self.to_stop_id}, "
            f"{self.depart_time}-{self.arrive_time}, {self.route_short_name})"
        )


class FootpathConnection:
    """A walking transfer between two stops."""

    __slots__ = ("from_stop_id", "to_stop_id", "walk_time_seconds", "connection_type")

    def __init__(self, from_stop_id, to_stop_id, walk_time_seconds):
        self.from_stop_id = from_stop_id
        self.to_stop_id = to_stop_id
        self.walk_time_seconds = walk_time_seconds
        self.connection_type = "footpath"

    def __repr__(self):
        return (
            f"Walk({self.from_stop_id} → {self.to_stop_id}, {self.walk_time_seconds}s)"
        )


def _time_to_seconds(t):
    """Convert a datetime.time to seconds since midnight (integer)."""
    return t.hour * 3600 + t.minute * 60 + t.second


def _bbox_for_corridor(origin_lat, origin_lon, dest_lat, dest_lon, buffer_m):
    """
    Return (min_lat, min_lon, max_lat, max_lon) for the bounding box that
    encloses both endpoints, expanded by buffer_m on all sides.
    """
    lat_delta = buffer_m / 111_320.0
    # Use the midpoint latitude for the longitude conversion to reduce distortion
    mid_lat = (origin_lat + dest_lat) / 2.0
    lon_delta = buffer_m / (111_320.0 * math.cos(math.radians(mid_lat)) or 1e-9)

    min_lat = min(origin_lat, dest_lat) - lat_delta
    max_lat = max(origin_lat, dest_lat) + lat_delta
    min_lon = min(origin_lon, dest_lon) - lon_delta
    max_lon = max(origin_lon, dest_lon) + lon_delta

    return min_lat, min_lon, max_lat, max_lon


def _tiles_for_corridor(origin_lat, origin_lon, dest_lat, dest_lon, buffer_m):
    """
    Return the set of tile_id strings that cover the origin-destination
    corridor.  Uses the same tile scheme as pois.models.tiles_for_radius
    but operates on a rectangular bounding box rather than a circle.
    """
    min_lat, min_lon, max_lat, max_lon = _bbox_for_corridor(
        origin_lat, origin_lon, dest_lat, dest_lon, buffer_m
    )

    tile_ids = []
    t_lat = math.floor(min_lat / TILE_SIZE_LAT) * TILE_SIZE_LAT
    while t_lat <= max_lat:
        t_lon = math.floor(min_lon / TILE_SIZE_LON) * TILE_SIZE_LON
        while t_lon <= max_lon:
            tile_ids.append(f"{t_lat:.2f}_{t_lon:.2f}")
            t_lon += TILE_SIZE_LON
        t_lat += TILE_SIZE_LAT

    return tile_ids


def _haversine_simple(lat1, lon1, lat2, lon2):
    """Straight-line haversine distance in metres between two points."""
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


def _relevant_stop_ids(origin_lat, origin_lon, dest_lat, dest_lon, buffer_m=None):
    """
    Return the set of stop_ids whose tile_id falls within the
    origin-destination corridor.

    Uses the B-tree index on TransitStop.tile_id - O(log N) lookup.
    """
    if buffer_m is None:
        straight_line = _haversine_simple(origin_lat, origin_lon, dest_lat, dest_lon)
        buffer_m = max(SPATIAL_BUFFER_MIN_M, straight_line * SPATIAL_BUFFER_SCALE)

    tiles = _tiles_for_corridor(origin_lat, origin_lon, dest_lat, dest_lon, buffer_m)
    if not tiles:
        return None

    stop_ids = set(
        TransitStop.objects.filter(tile_id__in=tiles).values_list("stop_id", flat=True)
    )
    return stop_ids, buffer_m


def get_active_services(target_date=None):
    """
    Return the list of service_id strings active on target_date.
    """
    if target_date is None:
        target_date = datetime.now().date()

    if isinstance(target_date, datetime):
        target_date = target_date.date()

    weekday = target_date.strftime("%A").lower()
    date_str = target_date.strftime("%Y-%m-%d")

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



def build_connections(
    target_date=None,
    depart_after=None,
    arrive_before=None,
    origin_lat=None,
    origin_lon=None,
    dest_lat=None,
    dest_lon=None,
):
    """
    Build the list of TransitConnection and FootpathConnection objects for
    a given date and optional spatiotemporal window.

    Args:
        target_date:      datetime.date — date to build connections for.
        depart_after:     datetime.time — lower bound on departure time.
        arrive_before:    datetime.time — upper bound on departure time.
                          If None and depart_after is set, defaults to
                          depart_after + DEFAULT_WINDOW_HOURS.
        origin_lat/lon:   float — origin coordinates for spatial scoping.
        dest_lat/lon:     float — destination coordinates for spatial scoping.
        spatial_buffer_m: float — corridor expansion in metres (default 25 km).

    Returns:
        Tuple of (transit_connections, footpath_connections).
    """
    if target_date is None:
        target_date = datetime.now().date()

    active_services = get_active_services(target_date)
    if not active_services:
        print(f"[CSA] No active services for {target_date}")
        return [], []

   
    # Derive time window
    time_filters = {}

    if depart_after is not None:
        time_filters["departure_time__gte"] = depart_after

    if arrive_before is not None:
        time_filters["departure_time__lte"] = arrive_before
    elif depart_after is not None:
        # Infer upper bound from the default window
        window_end_dt = datetime.combine(target_date, depart_after) + timedelta(
            hours=DEFAULT_WINDOW_HOURS
        )
        # Cap at midnight to avoid wrapping past 23:59:59
        if window_end_dt.date() == target_date:
            time_filters["departure_time__lte"] = window_end_dt.time()
        else:
            time_filters["departure_time__lte"] = datetime_time(23, 59, 59)

    # Derive spatial scope
    relevant_stop_ids = None
    spatial_active = (
        origin_lat is not None
        and origin_lon is not None
        and dest_lat is not None
        and dest_lon is not None
    )

    if spatial_active:
        result = _relevant_stop_ids(origin_lat, origin_lon, dest_lat, dest_lon)
        if result:
            relevant_stop_ids, used_buffer_m = result
            if relevant_stop_ids:
                print(
                    f"[CSA] Spatial scope: {len(relevant_stop_ids)} stops in corridor "
                    f"({origin_lat:.3f},{origin_lon:.3f}) → ({dest_lat:.3f},{dest_lon:.3f}) "
                    f"buffer={used_buffer_m/1000:.1f}km"
                )
            else:
                print(
                    "[CSA] Spatial scope resolved 0 stops — falling back to full network"
                )
                relevant_stop_ids = None
        else:
            print("[CSA] Spatial scope resolved 0 stops — falling back to full network")
            relevant_stop_ids = None

    # Query StopTimes
    qs = (
        StopTime.objects.filter(
            trip__service_id__in=active_services,
            **time_filters,
        )
        .select_related("trip__route")
        .order_by("trip_id", "stop_sequence")
    )

    if relevant_stop_ids:
        qs = qs.filter(stop_id__in=relevant_stop_ids)

    print(
        f"[CSA] Building connections for {target_date} "
        f"| services={len(active_services)} "
        f"| time_window={time_filters} "
        f"| spatial={'yes' if relevant_stop_ids else 'no'}"
    )

    trips_stops = defaultdict(list)
    for st in qs:
        trips_stops[st.trip_id].append(st)

    transit_connections = []
    for trip_id, stop_times_list in trips_stops.items():
        if len(stop_times_list) < 2:
            continue

        first_st = stop_times_list[0]
        route = first_st.trip.route

        for i in range(len(stop_times_list) - 1):
            from_st = stop_times_list[i]
            to_st = stop_times_list[i + 1]

            transit_connections.append(
                TransitConnection(
                    from_stop_id=from_st.stop_id,
                    to_stop_id=to_st.stop_id,
                    depart_time=from_st.departure_time,
                    arrive_time=to_st.arrival_time,
                    trip_id=trip_id,
                    route_short_name=route.route_short_name,
                    route_long_name=route.route_long_name,
                    route_color=route.route_color or "FFFFFF",
                    headsign=first_st.trip.trip_headsign,
                )
            )

    # Must be sorted by departure time for CSA and bisect to work correctly
    transit_connections.sort(key=lambda c: c._depart_seconds)

    MAX_TRANSFER_WALK_SECONDS = 600  # 10 minutes

    footpath_qs = TransferConnection.objects.filter(
        walk_time_seconds__lte=MAX_TRANSFER_WALK_SECONDS
    )
    if relevant_stop_ids:
        footpath_qs = footpath_qs.filter(
            from_stop_id__in=relevant_stop_ids,
            to_stop_id__in=relevant_stop_ids,
        )

    footpath_connections = [
        FootpathConnection(
            from_stop_id=t.from_stop_id,
            to_stop_id=t.to_stop_id,
            walk_time_seconds=t.walk_time_seconds,
        )
        for t in footpath_qs
    ]

    print(
        f"[CSA] Built {len(transit_connections):,} transit connections "
        f"and {len(footpath_connections):,} footpaths"
    )
    return transit_connections, footpath_connections



def csa_earliest_arrival(
    start_stop_ids,
    end_stop_ids,
    depart_time,
    transit_connections,
    footpath_connections,
    max_transfers=3,
):
    """
    Connection Scan Algorithm — earliest-arrival variant.

    Args:
        start_stop_ids:       List of origin stop IDs.
        end_stop_ids:         List of destination stop IDs.
        depart_time:          datetime.time — earliest permitted departure.
        transit_connections:  List of TransitConnection, sorted by depart_time.
        footpath_connections: List of FootpathConnection.
        max_transfers:        Maximum transfers allowed.

    Returns:
        Dict with route information, or None if no route found.
    """
    INFINITY = datetime_time(23, 59, 59)
    earliest = defaultdict(lambda: INFINITY)
    in_trip = {}
    parent_connection = {}
    transfers_taken = defaultdict(int)

    depart_seconds = _time_to_seconds(depart_time)

    # Seed starting stops
    for stop_id in start_stop_ids:
        earliest[stop_id] = depart_time

    # Allows CSA to reach TIPLOC-format rail stops co-located with NaPTAN
    # bus/tram stops returned by find_nearby_stops (e.g. 48363 -> MNCRPIC).
    for fp in footpath_connections:
        if fp.from_stop_id not in start_stop_ids:
            continue
        arrive_dt = datetime.combine(datetime.today(), depart_time) + timedelta(
            seconds=fp.walk_time_seconds
        )
        arrive_time = arrive_dt.time()
        if arrive_time < earliest[fp.to_stop_id]:
            earliest[fp.to_stop_id] = arrive_time
            transfers_taken[fp.to_stop_id] = 0

    # Bisect: skip connections that depart before depart_time 
    start_idx = bisect.bisect_left(
        transit_connections,
        depart_seconds,
        key=lambda c: c._depart_seconds,
    )

    # Main CSA scan 
    for conn in transit_connections[start_idx:]:
        from_earliest = earliest[conn.from_stop_id]

        # Connection not reachable from this stop yet
        if from_earliest == INFINITY:
            continue

        # Connection departs before we arrive at its stop
        if conn.depart_time < from_earliest:
            continue

        # Transfer cap
        if transfers_taken[conn.from_stop_id] >= max_transfers:
            continue

        # Improve arrival at destination stop
        if conn.arrive_time < earliest[conn.to_stop_id]:
            earliest[conn.to_stop_id] = conn.arrive_time
            parent_connection[conn.to_stop_id] = conn

            if (
                conn.from_stop_id in in_trip
                and in_trip[conn.from_stop_id] != conn.trip_id
            ):
                transfers_taken[conn.to_stop_id] = (
                    transfers_taken[conn.from_stop_id] + 1
                )
            else:
                transfers_taken[conn.to_stop_id] = transfers_taken[conn.from_stop_id]

            in_trip[conn.to_stop_id] = conn.trip_id

    # Apply footpaths after transit 
    # Pre-compute the set of stops actually reached during the transit scan.
    # The footpath loop only needs to process footpaths from reachable stops —
    # footpaths from unreachable stops can never improve any arrival time.
    # This turns O(F) over all footpaths into O(R) where R is the number of
    # reachable stops, which for short local journeys is typically a few
    # hundred rather than tens of thousands.
    reachable = {sid for sid, arr in earliest.items() if arr != INFINITY}

    for fp in footpath_connections:
        if fp.from_stop_id not in reachable:
            continue

        from_time = earliest[fp.from_stop_id]
        arrive_dt = datetime.combine(datetime.today(), from_time) + timedelta(
            seconds=fp.walk_time_seconds
        )
        arrive_time = arrive_dt.time()

        if arrive_time < earliest[fp.to_stop_id]:
            earliest[fp.to_stop_id] = arrive_time
            parent_connection[fp.to_stop_id] = fp
            transfers_taken[fp.to_stop_id] = transfers_taken[fp.from_stop_id]

    # Find best destination stop 
    best_stop = None
    best_time = INFINITY

    for stop_id in end_stop_ids:
        if earliest[stop_id] < best_time:
            best_time = earliest[stop_id]
            best_stop = stop_id

    if best_stop is None or best_time == INFINITY:
        return None

    # Reconstruct path 
    path = []
    current = best_stop
    while current in parent_connection:
        conn = parent_connection[current]
        path.insert(0, conn)
        current = conn.from_stop_id

    return {
        "arrival_stop_id": best_stop,
        "arrival_time": best_time,
        "departure_time": depart_time,
        "num_transfers": transfers_taken[best_stop],
        "connections": path,
        "total_time_seconds": time_diff_seconds(depart_time, best_time),
    }



# Utilities
def time_diff_seconds(time1, time2):
    dt1 = datetime.combine(datetime.today(), time1)
    dt2 = datetime.combine(datetime.today(), time2)
    return int((dt2 - dt1).total_seconds())


def find_transit_route(
    from_stop_ids,
    to_stop_ids,
    depart_time=None,
    target_date=None,
    max_transfers=3,
    origin_lat=None,
    origin_lon=None,
    dest_lat=None,
    dest_lon=None,
):
    """
    High-level convenience wrapper: build connections then run CSA.

    Accepts optional origin/destination coordinates for spatial scoping.
    """
    if depart_time is None:
        depart_time = datetime.now().time()
    if target_date is None:
        target_date = datetime.now().date()

    transit_conns, footpath_conns = build_connections(
        target_date=target_date,
        depart_after=depart_time,
        origin_lat=origin_lat,
        origin_lon=origin_lon,
        dest_lat=dest_lat,
        dest_lon=dest_lon,
    )

    if not transit_conns:
        print("[CSA] No transit connections available")
        return None

    return csa_earliest_arrival(
        start_stop_ids=from_stop_ids,
        end_stop_ids=to_stop_ids,
        depart_time=depart_time,
        transit_connections=transit_conns,
        footpath_connections=footpath_conns,
        max_transfers=max_transfers,
    )
