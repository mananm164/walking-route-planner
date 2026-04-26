"""
Transit API Views
ViewSets for querying transit data
"""

from datetime import datetime, timedelta
from django.contrib.gis.geos import Point, LineString, Polygon
from django.contrib.gis.measure import D
from django.contrib.gis.db.models.functions import Distance
from django.db.models import Q
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView
from api.utils.transit_router import find_transit_route
from api.utils.multimodal import find_multimodal_routes
from transit.serializers import (
    TransitRouteRequestSerializer,
    TransitRouteResponseSerializer,
    TransferConnectionSerializer,
)

from transit.models import (
    TransitAgency,
    TransitStop,
    TransitRoute,
    TransitTrip,
    StopTime,
    ServiceCalendar,
    TransferConnection,
)
from transit.serializers import (
    TransitAgencySerializer,
    TransitStopSerializer,
    TransitStopDetailSerializer,
    TransitRouteSerializer,
    NextDepartureSerializer,
    StopWithDeparturesSerializer,
    StopAlongRouteSerializer,
    TransitRouteRequestSerializer,
    TransferConnectionSerializer,
    TransitRouteResponseSerializer,
)


class TransitAgencyViewSet(viewsets.ReadOnlyModelViewSet):
    """
    API endpoint for transit agencies

    list: Get all transit agencies
    retrieve: Get a specific agency by ID
    """

    queryset = TransitAgency.objects.all()
    serializer_class = TransitAgencySerializer


class TransitStopViewSet(viewsets.ReadOnlyModelViewSet):
    """
    API endpoint for transit stops

    list: Get all stops (with filtering)
    retrieve: Get a specific stop by ID
    nearby: Find stops near a location
    next: Get next departures from a stop
    """

    queryset = TransitStop.objects.all()
    serializer_class = TransitStopSerializer

    def get_queryset(self):
        """
        Filter stops by type and bounding box
        """
        queryset = TransitStop.objects.all()

        # Filter by stop type
        stop_type = self.request.query_params.get("type", None)
        if stop_type:
            queryset = queryset.filter(stop_type=stop_type)

        # Filter by bounding box (for map viewport)
        bbox = self.request.query_params.get("bbox", None)
        if bbox:
            try:
                # bbox format: min_lon,min_lat,max_lon,max_lat
                min_lon, min_lat, max_lon, max_lat = map(float, bbox.split(","))

                # Create a bounding box polygon
                bbox_polygon = Polygon.from_bbox((min_lon, min_lat, max_lon, max_lat))

                # Filter stops that fall within the bounding box
                queryset = queryset.filter(geom__within=bbox_polygon)
            except (ValueError, TypeError):
                pass

        # Limit results for performance
        limit = self.request.query_params.get("limit", 500)
        try:
            limit = min(int(limit), 1000)  # Max 1000 stops
            queryset = queryset[:limit]
        except (ValueError, TypeError):
            queryset = queryset[:500]

        return queryset

    @action(detail=False, methods=["get"])
    def nearby(self, request):
        """
        Find stops near a location

        Query params:
        - lat: Latitude
        - lon: Longitude
        - radius_m: Radius in meters (default: 500)
        - type: Stop type filter (bus/tram/train)
        - limit: Max results (default: 50)

        Example: GET /api/transit/stops/nearby/?lat=53.4808&lon=-2.2426&radius_m=500
        """
        try:
            lat = float(request.query_params.get("lat"))
            lon = float(request.query_params.get("lon"))
        except (ValueError, TypeError):
            return Response(
                {"error": "lat and lon parameters are required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        radius_m = int(request.query_params.get("radius_m", 500))
        stop_type = request.query_params.get("type", None)
        limit = int(request.query_params.get("limit", 50))

        # Create point
        location = Point(lon, lat, srid=4326)

        # Query stops within radius
        queryset = (
            TransitStop.objects.filter(geom__dwithin=(location, D(m=radius_m)))
            .annotate(distance=Distance("geom", location))
            .order_by("distance")
        )

        # Filter by type if specified
        if stop_type:
            queryset = queryset.filter(stop_type=stop_type)

        # Limit results
        queryset = queryset[:limit]

        # Serialize
        serializer = TransitStopSerializer(queryset, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=["get"])
    def next(self, request, pk=None):
        """
        Get next departures from a stop

        Query params:
        - count: Number of departures to return (default: 10)
        - lookahead_hours: How far ahead to look (default: 2)

        Example: GET /api/transit/stops/1800REBS0M1/next/?count=10
        """
        stop = self.get_object()
        count = int(request.query_params.get("count", 10))
        lookahead_hours = int(request.query_params.get("lookahead_hours", 2))

        # Get next departures
        departures = get_next_departures(stop.stop_id, count, lookahead_hours)

        # Serialize
        serializer = NextDepartureSerializer(departures, many=True)

        # Include stop info
        stop_serializer = TransitStopDetailSerializer(stop)

        return Response({"stop": stop_serializer.data, "departures": serializer.data})


class TransitRouteViewSet(viewsets.ReadOnlyModelViewSet):
    """
    API endpoint for transit routes

    list: Get all routes (with filtering)
    retrieve: Get a specific route by ID
    stops: Get all stops served by a route
    """

    queryset = TransitRoute.objects.all()
    serializer_class = TransitRouteSerializer

    def get_queryset(self):
        """
        Filter routes by type
        """
        queryset = TransitRoute.objects.select_related("agency")

        # Filter by route type
        route_type = self.request.query_params.get("type", None)
        if route_type:
            type_map = {"tram": 0, "subway": 1, "rail": 2, "bus": 3, "ferry": 4}
            if route_type.lower() in type_map:
                queryset = queryset.filter(route_type=type_map[route_type.lower()])

        return queryset.order_by("route_sort_order", "route_short_name")

    @action(detail=True, methods=["get"])
    def stops(self, request, pk=None):
        """
        Get all stops served by a route

        Example: GET /api/transit/routes/ROUTE_ID/stops/
        """
        route = self.get_object()

        # Get unique stops served by this route's trips
        stop_ids = (
            StopTime.objects.filter(trip__route=route)
            .values_list("stop_id", flat=True)
            .distinct()
        )

        stops = TransitStop.objects.filter(stop_id__in=stop_ids)
        serializer = TransitStopSerializer(stops, many=True)

        return Response(
            {"route": TransitRouteSerializer(route).data, "stops": serializer.data}
        )


class StopsAlongRouteView(APIView):
    """
    Find transit stops along a walking route

    POST body:
    {
        "coordinates": [[lon, lat], [lon, lat], ...],
        "buffer_m": 200,
        "stop_types": ["bus", "tram"]
    }

    Returns stops within buffer distance of the route line
    """

    def post(self, request):
        try:
            coordinates = request.data.get("coordinates", [])
            buffer_m = request.data.get("buffer_m", 200)
            stop_types = request.data.get("stop_types", ["bus", "tram", "train"])

            if len(coordinates) < 2:
                return Response(
                    {"error": "At least 2 coordinates required"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # Create LineString from coordinates
            # Coordinates are [lon, lat] pairs
            points = [Point(coord[0], coord[1], srid=4326) for coord in coordinates]
            route_line = LineString(points, srid=4326)

            # Find stops within buffer
            stops = (
                TransitStop.objects.filter(
                    geom__dwithin=(route_line, D(m=buffer_m)), stop_type__in=stop_types
                )
                .annotate(distance=Distance("geom", route_line))
                .order_by("distance")[:50]
            )

            # Calculate distance along route for each stop
            results = []
            for stop in stops:
                results.append(
                    {
                        "stop_id": stop.stop_id,
                        "stop_name": stop.stop_name,
                        "stop_type": stop.stop_type,
                        "latitude": stop.geom.y,
                        "longitude": stop.geom.x,
                        "distance_along_route_m": stop.distance.m,
                    }
                )

            serializer = StopAlongRouteSerializer(results, many=True)
            return Response(serializer.data)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)


# Utility Functions


def get_next_departures(stop_id, count=10, lookahead_hours=2):
    """
    Get next departures from a stop

    Args:
        stop_id: Stop ID to get departures for
        count: Number of departures to return
        lookahead_hours: How far ahead to look

    Returns:
        List of departure dictionaries
    """
    now = datetime.now()
    current_time = now.time()
    current_date = now.date()
    lookahead_time = (now + timedelta(hours=lookahead_hours)).time()

    # Get current day of week
    weekday = now.strftime("%A").lower()

    # Find services operating today
    service_filter = {weekday: True}
    services = ServiceCalendar.objects.filter(
        **service_filter, start_date__lte=current_date, end_date__gte=current_date
    ).values_list("service_id", flat=True)

    if not services:
        return []

    # Get upcoming departures
    departures = (
        StopTime.objects.filter(
            stop_id=stop_id,
            trip__service_id__in=services,
            departure_time__gte=current_time,
            departure_time__lte=lookahead_time,
        )
        .select_related("trip__route")
        .order_by("departure_time")[:count]
    )

    # Format results
    results = []
    for departure in departures:
        # Calculate minutes until departure
        departure_dt = datetime.combine(current_date, departure.departure_time)
        minutes_until = int((departure_dt - now).total_seconds() / 60)

        # Get route type display
        type_map = {
            0: "Tram",
            1: "Subway",
            2: "Rail",
            3: "Bus",
            4: "Ferry",
        }

        results.append(
            {
                "route_short_name": departure.trip.route.route_short_name,
                "route_long_name": departure.trip.route.route_long_name,
                "route_color": departure.trip.route.route_color or "FFFFFF",
                "trip_headsign": departure.trip.trip_headsign,
                "departure_time": departure.departure_time,
                "minutes_until": minutes_until,
                "route_type": departure.trip.route.route_type,
                "route_type_display": type_map.get(
                    departure.trip.route.route_type, "Unknown"
                ),
            }
        )

    return results


class TransitRouteView(APIView):
    """
    Find transit route using CSA algorithm

    POST body:
    {
        "from_stop_ids": ["1800REBS0M1"],
        "to_stop_ids": ["1800SB01331"],
        "depart_time": "09:00:00",  // optional
        "max_transfers": 3  // optional
    }
    """

    def post(self, request):
        serializer = TransitRouteRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        from_stops = serializer.validated_data["from_stop_ids"]
        to_stops = serializer.validated_data["to_stop_ids"]
        depart_time = serializer.validated_data.get("depart_time")
        max_transfers = serializer.validated_data.get("max_transfers", 3)

        print(f"\n[DEBUG TransitRouteView]")
        print(f"  from_stops: {from_stops}")
        print(f"  to_stops: {to_stops}")
        print(f"  depart_time: {depart_time} (type: {type(depart_time)})")
        print(f"  max_transfers: {max_transfers}")

        from api.utils.transit_router import find_transit_route

        route = find_transit_route(
            from_stop_ids=from_stops,
            to_stop_ids=to_stops,
            depart_time=depart_time,
            max_transfers=max_transfers,
        )

        print(f"  route result: {route}")

        if not route:
            return Response(
                {"error": "No route found"}, status=status.HTTP_404_NOT_FOUND
            )

        legs = []
        for conn in route["connections"]:
            if conn.connection_type == "transit":
                legs.append(
                    {
                        "type": "transit",
                        "from_stop_id": conn.from_stop_id,
                        "to_stop_id": conn.to_stop_id,
                        "depart_time": conn.depart_time.strftime("%H:%M:%S"),
                        "arrive_time": conn.arrive_time.strftime("%H:%M:%S"),
                        "route_short_name": conn.route_short_name,
                        "route_long_name": conn.route_long_name,
                        "route_color": conn.route_color,
                        "headsign": conn.headsign,
                    }
                )
            else:
                legs.append(
                    {
                        "type": "walk",
                        "from_stop_id": conn.from_stop_id,
                        "to_stop_id": conn.to_stop_id,
                        "walk_time_seconds": conn.walk_time_seconds,
                    }
                )

        return Response(
            {
                "departure_time": route["departure_time"].strftime("%H:%M:%S"),
                "arrival_time": route["arrival_time"].strftime("%H:%M:%S"),
                "total_time_minutes": route["total_time_seconds"] // 60,
                "num_transfers": route["num_transfers"],
                "legs": legs,
            }
        )


class TransferConnectionViewSet(viewsets.ReadOnlyModelViewSet):
    """
    API endpoint for transfer connections

    list: Get all transfer connections
    retrieve: Get a specific transfer by ID
    from_stop: Get all transfers from a specific stop
    """

    queryset = TransferConnection.objects.all()
    serializer_class = TransferConnectionSerializer

    @action(detail=False, methods=["get"])
    def from_stop(self, request):
        """
        Get all transfers from a specific stop

        Query params:
        - stop_id: Stop ID to get transfers from (required)
        - max_time: Maximum walking time in seconds (optional)

        Example: GET /api/transit/transfers/from_stop/?stop_id=1800REBS0M1&max_time=300
        """
        stop_id = request.query_params.get("stop_id")
        if not stop_id:
            return Response(
                {"error": "stop_id parameter required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        transfers = TransferConnection.objects.filter(from_stop_id=stop_id)

        max_time = request.query_params.get("max_time")
        if max_time:
            try:
                transfers = transfers.filter(walk_time_seconds__lte=int(max_time))
            except ValueError:
                pass

        transfers = transfers.select_related("from_stop", "to_stop")[:50]
        serializer = TransferConnectionSerializer(transfers, many=True)

        return Response(serializer.data)


class MultimodalRouteView(APIView):
    """
    Find a multi-modal route (walk + transit + walk) between two coordinates.

    POST body:
    {
        "from_lat": 53.4808,
        "from_lon": -2.2374,
        "to_lat": 53.4835,
        "to_lon": -2.2311,
        "depart_time": "09:00:00",   // optional, defaults to now
        "max_walk_m": 600,            // optional, default 600m
        "max_transfers": 2,           // optional, default 3
        "modes": ["bus", "tram"]      // optional, defaults to all modes
    }

    Returns:
    {
        "routes": [
            {
                "total_time_minutes": 18,
                "total_walk_m": 450,
                "num_transfers": 0,
                "departure_time": "09:00",
                "arrival_time": "09:18",
                "legs": [...]
            }
        ],
        "meta": { ... }
    }
    """

    def post(self, request):
        # Validate required fields
        try:
            from_lat = float(request.data.get("from_lat"))
            from_lon = float(request.data.get("from_lon"))
            to_lat = float(request.data.get("to_lat"))
            to_lon = float(request.data.get("to_lon"))
        except (TypeError, ValueError):
            return Response(
                {"error": "from_lat, from_lon, to_lat, to_lon are all required floats"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Parse optional fields
        depart_time = None
        depart_time_str = request.data.get("depart_time")
        if depart_time_str:
            try:
                depart_time = datetime.strptime(depart_time_str, "%H:%M:%S").time()
            except ValueError:
                try:
                    depart_time = datetime.strptime(depart_time_str, "%H:%M").time()
                except ValueError:
                    return Response(
                        {"error": "depart_time must be HH:MM:SS or HH:MM"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

        max_walk_m = int(request.data.get("max_walk_m", 500))
        max_transfers = int(request.data.get("max_transfers", 2))
        modes = request.data.get("modes", None)

        # Validate modes if provided
        valid_modes = {"bus", "tram", "train"}
        if modes:
            modes = [m for m in modes if m in valid_modes]
            if not modes:
                modes = None

        # Run orchestrator

        result = find_multimodal_routes(
            from_lat=from_lat,
            from_lon=from_lon,
            to_lat=to_lat,
            to_lon=to_lon,
            depart_time=depart_time,
            max_walk_m=max_walk_m,
            max_transfers=max_transfers,
            modes=modes,
        )

        if not result["routes"]:
            return Response(
                {
                    "error": "No route found between these coordinates",
                    "meta": result["meta"],
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        return Response(result)
