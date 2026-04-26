"""
views_history.py - COMPLETE UPDATED VERSION
Handles route history and saved routes with authentication
"""

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
from django.conf import settings

from .models import RouteHistory, SavedRoute
from .serializers import RouteHistorySerializer, SavedRouteSerializer


# ============================================
# ROUTE HISTORY ENDPOINTS
# ============================================


@api_view(["GET", "POST"])
@permission_classes([AllowAny])
def route_history_list(request):
    """
    GET: List route history for user/session
    POST: Create route history entry
    """
    if request.method == "GET":
        # Get user or session_id
        user = request.user if request.user.is_authenticated else None
        session_id = request.query_params.get("session_id") if not user else None

        if not user and not session_id:
            return Response(
                {"error": "Authentication or session_id required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Query history
        if user:
            history = RouteHistory.objects.filter(user=user).order_by("-created_at")
        else:
            history = RouteHistory.objects.filter(session_id=session_id).order_by(
                "-created_at"
            )

        # Apply limit
        limit = int(request.query_params.get("limit", 50))
        history = history[:limit]

        serializer = RouteHistorySerializer(history, many=True)
        return Response({"results": serializer.data})

    elif request.method == "POST":
        data = request.data.copy()

        # Get user or session_id
        user = request.user if request.user.is_authenticated else None
        session_id = data.get("session_id") if not user else None

        if not user and not session_id:
            return Response(
                {"error": "Authentication or session_id required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Check limits
        if user:
            count = RouteHistory.objects.filter(user=user).count()
            max_count = getattr(settings, "MAX_ROUTE_HISTORY_PER_USER", 100)
            if count >= max_count:
                return Response(
                    {"error": f"Maximum history limit ({max_count}) reached"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # Create history entry
        data["user"] = user.id if user else None
        data["session_id"] = session_id

        serializer = RouteHistorySerializer(data=data)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data, status=status.HTTP_201_CREATED)

        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


@api_view(["GET", "DELETE"])
@permission_classes([AllowAny])
def route_history_detail(request, pk):
    """
    GET: Retrieve specific history entry
    DELETE: Delete specific history entry
    """
    user = request.user if request.user.is_authenticated else None
    session_id = request.query_params.get("session_id") if not user else None

    if not user and not session_id:
        return Response(
            {"error": "Authentication or session_id required"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        if user:
            history_entry = RouteHistory.objects.get(id=pk, user=user)
        else:
            history_entry = RouteHistory.objects.get(id=pk, session_id=session_id)
    except RouteHistory.DoesNotExist:
        return Response({"error": "Not found"}, status=status.HTTP_404_NOT_FOUND)

    if request.method == "GET":
        serializer = RouteHistorySerializer(history_entry)
        return Response(serializer.data)

    elif request.method == "DELETE":
        history_entry.delete()
        return Response({"deleted": True}, status=status.HTTP_200_OK)


@api_view(["DELETE"])
@permission_classes([AllowAny])
def route_history_clear(request):
    """
    DELETE: Clear all route history for user/session
    """
    user = request.user if request.user.is_authenticated else None
    session_id = request.query_params.get("session_id") if not user else None

    if not user and not session_id:
        return Response(
            {"error": "Authentication or session_id required"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if user:
        deleted_count, _ = RouteHistory.objects.filter(user=user).delete()
    else:
        deleted_count, _ = RouteHistory.objects.filter(session_id=session_id).delete()

    return Response(
        {
            "deleted_count": deleted_count,
            "message": f"Cleared {deleted_count} history entries",
        }
    )


# ============================================
# SAVED ROUTES ENDPOINTS
# ============================================


@api_view(["GET", "POST"])
@permission_classes([AllowAny])
def saved_routes_list(request):
    """
    GET: List saved routes for user/session
    POST: Create saved route (from history OR directly)
    """
    if request.method == "GET":
        # Get user or session_id
        user = request.user if request.user.is_authenticated else None
        session_id = request.query_params.get("session_id") if not user else None

        if not user and not session_id:
            return Response(
                {"error": "Authentication or session_id required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Query saved routes
        if user:
            saved = SavedRoute.objects.filter(user=user).order_by("-created_at")
        else:
            saved = SavedRoute.objects.filter(session_id=session_id).order_by(
                "-created_at"
            )

        # Filter by tags if requested
        tags = request.query_params.get("tags")
        if tags:
            tag_list = [t.strip() for t in tags.split(",")]
            saved = saved.filter(tags__contains=tag_list)

        # Filter by favorite — accept both param names
        favorites_only = (
            request.query_params.get("favorites_only", "").lower() == "true"
            or request.query_params.get("is_favorite", "").lower() == "true"
        )
        if favorites_only:
            saved = saved.filter(is_favorite=True)

        serializer = SavedRouteSerializer(saved, many=True)
        return Response({"results": serializer.data})

    elif request.method == "POST":
        data = request.data.copy()

        # Get user or session_id
        user = request.user if request.user.is_authenticated else None
        session_id = data.get("session_id") if not user else None

        if not user and not session_id:
            return Response(
                {"error": "Authentication or session_id required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Check if saving from history or directly
        history_id = data.get("history_id")

        if history_id:
            # EXISTING PATH: Save from history
            try:
                if user:
                    history_entry = RouteHistory.objects.get(id=history_id, user=user)
                else:
                    history_entry = RouteHistory.objects.get(
                        id=history_id, session_id=session_id
                    )
            except RouteHistory.DoesNotExist:
                return Response(
                    {"error": "History entry not found"},
                    status=status.HTTP_404_NOT_FOUND,
                )

            # Validate name length
            name = data.get("name", "")
            if len(name) > 100:
                return Response(
                    {"name": ["Ensure this field has no more than 100 characters."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # Create saved route from history
            saved_route = SavedRoute.objects.create(
                user=user,
                session_id=session_id,
                history=history_entry,
                start_location=history_entry.start_location,
                target_distance_m=history_entry.target_distance_m,
                is_loop=history_entry.is_loop,
                routes_geojson=history_entry.routes_geojson,
                route_count=history_entry.route_count,
                name=name,
                notes=data.get("notes", ""),
                tags=data.get("tags", []),
                is_favorite=data.get("is_favorite", False),
            )

        else:
            # NEW PATH: Save directly without history
            # Validate required fields
            required_fields = [
                "start_location",
                "target_distance_m",
                "routes_geojson",
                "name",
            ]
            missing_fields = [f for f in required_fields if f not in data]

            if missing_fields:
                return Response(
                    {"error": f'Missing required fields: {", ".join(missing_fields)}'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # Validate name length
            if len(data["name"]) > 100:
                return Response(
                    {"name": ["Ensure this field has no more than 100 characters."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # Check limits
            if user:
                count = SavedRoute.objects.filter(user=user).count()
                max_count = getattr(settings, "MAX_SAVED_ROUTES_PER_USER", 50)
                if count >= max_count:
                    return Response(
                        {"error": f"Maximum saved routes limit ({max_count}) reached"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

            # Create saved route directly
            saved_route = SavedRoute.objects.create(
                user=user,
                session_id=session_id,
                history=None,  # No history entry
                start_location=data["start_location"],
                target_distance_m=data["target_distance_m"],
                is_loop=data.get("is_loop", False),
                routes_geojson=data["routes_geojson"],
                route_count=data.get("route_count", 1),
                name=data["name"],
                notes=data.get("notes", ""),
                tags=data.get("tags", []),
                is_favorite=data.get("is_favorite", False),
            )

        # Serialize and return
        serializer = SavedRouteSerializer(saved_route)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


@api_view(["GET", "PATCH", "DELETE"])
@permission_classes([AllowAny])
def saved_route_detail(request, pk):
    """
    GET: Retrieve specific saved route
    PATCH: Update saved route (name, notes, tags, favorite)
    DELETE: Delete saved route
    """
    user = request.user if request.user.is_authenticated else None
    session_id = request.query_params.get("session_id") if not user else None

    if not user and not session_id:
        return Response(
            {"error": "Authentication or session_id required"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        if user:
            saved_route = SavedRoute.objects.get(id=pk, user=user)
        else:
            saved_route = SavedRoute.objects.get(id=pk, session_id=session_id)
    except SavedRoute.DoesNotExist:
        return Response({"error": "Not found"}, status=status.HTTP_404_NOT_FOUND)

    if request.method == "GET":
        serializer = SavedRouteSerializer(saved_route)
        return Response(serializer.data)

    elif request.method == "PATCH":
        # Only allow updating these fields
        allowed_fields = ["name", "notes", "tags", "is_favorite"]
        update_data = {k: v for k, v in request.data.items() if k in allowed_fields}

        # Validate name length if provided
        if "name" in update_data and len(update_data["name"]) > 100:
            return Response(
                {"name": ["Ensure this field has no more than 100 characters."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = SavedRouteSerializer(saved_route, data=update_data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    elif request.method == "DELETE":
        saved_route.delete()
        return Response({"deleted": True}, status=status.HTTP_200_OK)


@api_view(["DELETE"])
@permission_classes([AllowAny])
def saved_routes_clear(request):
    """
    DELETE: Clear all saved routes for user/session
    """
    user = request.user if request.user.is_authenticated else None
    session_id = request.query_params.get("session_id") if not user else None

    if not user and not session_id:
        return Response(
            {"error": "Authentication or session_id required"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if user:
        deleted_count, _ = SavedRoute.objects.filter(user=user).delete()
    else:
        deleted_count, _ = SavedRoute.objects.filter(session_id=session_id).delete()

    return Response(
        {
            "deleted_count": deleted_count,
            "message": f"Cleared {deleted_count} saved routes",
        }
    )
