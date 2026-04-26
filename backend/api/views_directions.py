# backend/api/views_directions.py
"""
API endpoints for point-to-point walking directions.
Provides turn-by-turn navigation between any two points.
"""

from django.http import JsonResponse
from rest_framework.decorators import api_view
from rest_framework import status
import networkx as nx
import time

from api.utils.graph import (
    load_graph,
    as_simple_digraph,
    nearest_node,
    path_length_m,
    path_coords_lonlat,
    astar_heuristic,
)
from api.utils.graph_cache import (
    get_graph_for_region,
    nearest_node_for_region,
    nearest_node_fast,
)
from api.utils.directions import generate_directions


def _calculate_directions(from_loc, to_loc):
    """
    Internal helper function to calculate directions between two locations.
    Used by both get_walking_directions and get_poi_directions.

    Args:
        from_loc: Dict with {lat, lng, name}
        to_loc: Dict with {lat, lng, name}

    Returns:
        Dict: GeoJSON Feature with directions

    Raises:
        ValueError: If coordinates are out of bounds or no path found
        Exception: For other errors
    """
    t0 = time.time()

    # Parse locations
    from_lat = float(from_loc["lat"])
    from_lng = float(from_loc["lng"])
    from_name = from_loc.get("name", "Start")

    to_lat = float(to_loc["lat"])
    to_lng = float(to_loc["lng"])
    to_name = to_loc.get("name", "Destination")

    # Load graph
    Gs = get_graph_for_region(from_lat, from_lng)

    # Find nearest nodes
    start_node = nearest_node_for_region(from_lat, from_lng)
    end_node = nearest_node_for_region(to_lat, to_lng)

    # Calculate route with A*
    try:
        path = nx.astar_path(
            Gs,
            start_node,
            end_node,
            heuristic=lambda u, v: astar_heuristic(u, v, Gs),
            weight="length",
        )
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        raise ValueError("No walking route found between these locations")

    # Calculate metrics
    length_m = path_length_m(Gs, path)
    coords = path_coords_lonlat(Gs, path)

    # Generate turn-by-turn directions using your existing directions.py
    directions = generate_directions(Gs, path)

    # Calculate totals from directions
    total_distance = sum(d.get("distance_m", 0) for d in directions)
    total_duration = sum(d.get("duration_s", 0) for d in directions)

    # Format display strings
    if total_distance >= 1000:
        formatted_distance = f"{total_distance/1000:.1f} km"
    else:
        formatted_distance = f"{int(total_distance)} m"

    duration_min = total_duration // 60
    duration_sec = total_duration % 60
    if duration_min > 0:
        formatted_duration = f"{duration_min} min"
    else:
        formatted_duration = f"{duration_sec} s"

    # Build response
    route = {
        "type": "Feature",
        "geometry": {"type": "LineString", "coordinates": coords},
        "properties": {
            "from": {"name": from_name, "coordinates": [from_lng, from_lat]},
            "to": {"name": to_name, "coordinates": [to_lng, to_lat]},
            "distance_m": round(total_distance, 1),
            "duration_s": total_duration,
            "formatted_distance": formatted_distance,
            "formatted_duration": formatted_duration,
            "directions": directions,
            "computation_time_s": round(time.time() - t0, 3),
        },
    }

    return route


@api_view(["POST"])
def get_walking_directions(request):
    """
    Calculate walking directions between two points.

    POST /api/routes/directions
    {
      "from": {"lat": 53.48, "lng": -2.24, "name": "Start Location"},
      "to": {"lat": 53.49, "lng": -2.23, "name": "Destination"}
    }

    Returns:
    {
      "type": "Feature",
      "geometry": {"type": "LineString", "coordinates": [...]},
      "properties": {
        "distance_m": 1500,
        "duration_s": 1125,
        "directions": [...],
        "formatted_distance": "1.5 km",
        "formatted_duration": "19 min"
      }
    }
    """
    # Parse request
    try:
        data = request.data
        from_loc = data.get("from")
        to_loc = data.get("to")

        if not from_loc or not to_loc:
            return JsonResponse(
                {"error": "Both 'from' and 'to' locations required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

    except (KeyError, ValueError, TypeError) as e:
        return JsonResponse(
            {"error": f"Invalid request format: {str(e)}"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    # Calculate directions using shared helper function
    try:
        route = _calculate_directions(from_loc, to_loc)
        return JsonResponse(route, status=status.HTTP_200_OK)

    except ValueError as e:
        # No path found or out of bounds (from nearest_node or A*)
        return JsonResponse(
            {"error": str(e), "type": "no_path_found"}, status=status.HTTP_404_NOT_FOUND
        )

    except Exception as e:
        # Unexpected error (graph loading, etc.)
        import traceback

        traceback.print_exc()  # Log full error for debugging
        return JsonResponse(
            {"error": f"Failed to calculate directions: {str(e)}"},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@api_view(["POST"])
def get_poi_directions(request):
    """
    Calculate walking directions to a POI.

    POST /api/routes/poi-directions
    {
      "from": {"lat": 53.48, "lng": -2.24, "name": "Your Location"},
      "poi_id": 123
    }

    Returns: Same format as get_walking_directions
    """
    from pois.models import POI

    try:
        data = request.data
        from_loc = data.get("from")
        poi_id = data.get("poi_id")

        if not from_loc or not poi_id:
            return JsonResponse(
                {"error": "Both 'from' location and 'poi_id' required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Get POI from database
        try:
            poi = POI.objects.get(id=poi_id)
        except POI.DoesNotExist:
            return JsonResponse(
                {"error": f"POI {poi_id} not found"}, status=status.HTTP_404_NOT_FOUND
            )

        # Build to_loc from POI
        to_loc = {
            "lat": poi.geom.y,
            "lng": poi.geom.x,
            "name": poi.name or f"{poi.category.title()}",
        }

        # Calculate directions using shared helper function
        route = _calculate_directions(from_loc, to_loc)
        return JsonResponse(route, status=status.HTTP_200_OK)

    except ValueError as e:
        # No path found or out of bounds
        return JsonResponse(
            {"error": str(e), "type": "no_path_found"}, status=status.HTTP_404_NOT_FOUND
        )

    except Exception as e:
        # Unexpected error
        import traceback

        traceback.print_exc()  # Log full error for debugging
        return JsonResponse(
            {"error": f"Failed to get POI directions: {str(e)}"},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )
