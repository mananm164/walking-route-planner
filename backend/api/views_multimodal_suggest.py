"""
Multi-Modal Route Suggestion View
Endpoint for suggesting mixed walking + transit routes
"""

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from datetime import datetime

from api.utils.multimodal_suggestions import suggest_mixed_routes


class MultiModalSuggestView(APIView):
    """
    Suggest mixed routes (walking + transit-assisted + circular) from a single origin.

    POST /api/routes/multimodal-suggest/

    Request body:
    {
        "lat": 53.4808,
        "lon": -2.2374,
        "time_min": 60,
        "pace": 80,
        "max_walk_m": 600,
        "include_transit": true,
        "include_circular": true,
        "modes": ["bus", "tram"],
        "k": 3
    }

    Returns:
    {
        "routes": [
            {
                "type": "walking",
                "route_type": "loop",
                "length_m": 4500,
                ...
            },
            {
                "type": "circular-multimodal",
                "route_type": "transit-loop-transit",
                "total_time_minutes": 58,
                "legs": [
                    {"type": "walk", ...},
                    {"type": "transit", ...},
                    {"type": "walk_loop", ...},
                    {"type": "transit", ...},
                    {"type": "walk", ...}
                ]
            }
        ],
        "meta": {
            "origin": {"lat": 53.4808, "lon": -2.2374},
            "time_budget_minutes": 60,
            "walking_routes": 3,
            "multimodal_routes": 2,
            "circular_routes": 2
        }
    }
    """

    def post(self, request):
        # Parse required parameters
        try:
            lat = float(request.data.get("lat"))
            lon = float(request.data.get("lon"))
        except (TypeError, ValueError):
            return Response(
                {"error": "lat and lon are required floats"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Parse optional parameters
        time_min = int(request.data.get("time_min", 60))
        pace = float(request.data.get("pace", 80.0))
        max_walk_m = int(request.data.get("max_walk_m", 600))
        include_transit = request.data.get("include_transit", True)
        include_circular = request.data.get("include_circular", True)
        is_loop = request.data.get("is_loop", True)
        k = int(request.data.get("k", 3))

        seen_poi_ids = list(request.data.get("seen_poi_ids", []))
        seen_destination_stops = list(request.data.get("seen_destination_stops", []))

        # Parse modes
        modes = request.data.get("modes", ["bus", "tram", "train"])
        valid_modes = {"bus", "tram", "train"}
        if modes:
            modes = [m for m in modes if m in valid_modes]
            if not modes:
                modes = None

        # Validate ranges
        if not (10 <= time_min <= 180):
            return Response(
                {"error": "time_min must be between 10 and 180"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not (100 <= max_walk_m <= 2000):
            return Response(
                {"error": "max_walk_m must be between 100 and 2000"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not (1 <= k <= 5):
            return Response(
                {"error": "k must be between 1 and 5"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        print(f"\n{'='*60}")
        print(f"Multi-Modal Suggest Request:")
        print(f"  Origin: ({lat}, {lon})")
        print(f"  Time: {time_min} min")
        print(f"  Include transit: {include_transit}")
        print(f"  Include circular: {include_circular}")
        print(f"  Modes: {modes}")
        print(f"  Max walk: {max_walk_m}m")
        print(f"{'='*60}\n")

        # Generate suggestions
        try:
            result = suggest_mixed_routes(
                lat=lat,
                lon=lon,
                time_min=time_min,
                pace=pace,
                max_walk_m=max_walk_m,
                include_transit=include_transit,
                include_circular=include_circular,
                is_loop=is_loop,
                modes=modes,
                k=k,
                seen_poi_ids=seen_poi_ids,
                seen_destination_stops=seen_destination_stops,
            )

            if not result["routes"]:
                return Response(
                    {
                        "error": "No routes found",
                        "suggestion": "Try increasing time budget or max walking distance",
                        "meta": result["meta"],
                    },
                    status=status.HTTP_404_NOT_FOUND,
                )

            return Response(result)

        except Exception as e:
            print(f"Error in multimodal suggest: {e}")
            import traceback

            traceback.print_exc()

            return Response(
                {"error": f"Internal error: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
