from django.contrib.auth.models import User
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from .serializers_auth import (
    UserRegistrationSerializer,
    UserSerializer,
)


@api_view(["POST"])
@permission_classes([AllowAny])
def register(request):
    """
    Register a new user

    POST /api/auth/register
    Body: {
        "username": "johndoe",
        "email": "john@example.com",
        "password": "securepass123",
        "password_confirm": "securepass123",
        "first_name": "John",
        "last_name": "Doe"
    }

    Returns: {
        "user": {...},
        "tokens": {
            "access": "...",
            "refresh": "..."
        }
    }
    """
    serializer = UserRegistrationSerializer(data=request.data)

    if serializer.is_valid():
        user = serializer.save()

        # Generate JWT tokens
        refresh = RefreshToken.for_user(user)

        return Response(
            {
                "user": UserSerializer(user).data,
                "tokens": {
                    "access": str(refresh.access_token),
                    "refresh": str(refresh),
                },
            },
            status=status.HTTP_201_CREATED,
        )

    return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)



@api_view(["POST"])
@permission_classes([IsAuthenticated])
def logout(request):
    """
    Logout user (client should delete tokens)

    POST /api/auth/logout
    Headers: Authorization: Bearer <access_token>

    Returns: {"message": "Logout successful"}
    """
    # In JWT, logout is mainly client-side (delete tokens)
    # We can optionally blacklist the refresh token

    try:
        refresh_token = request.data.get("refresh_token")
        if refresh_token:
            token = RefreshToken(refresh_token)
            token.blacklist()  # Requires token blacklist app
    except Exception:
        pass  # Token already invalid or blacklist not enabled

    return Response({"message": "Logout successful"}, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def get_current_user(request):
    """
    Get current authenticated user info

    GET /api/auth/me
    Headers: Authorization: Bearer <access_token>

    Returns: {
        "id": 1,
        "username": "johndoe",
        "email": "john@example.com",
        ...
    }
    """
    serializer = UserSerializer(request.user)
    return Response(serializer.data)

@api_view(["PATCH"])
@permission_classes([IsAuthenticated])
def update_profile(request):
    """
    Update user profile

    PATCH /api/auth/profile
    Headers: Authorization: Bearer <access_token>
    Body: {
        "first_name": "John",
        "last_name": "Doe",
        "email": "newemail@example.com"
    }

    Returns: Updated user object
    """
    serializer = UserSerializer(request.user, data=request.data, partial=True)

    if serializer.is_valid():
        serializer.save()
        return Response(serializer.data)

    return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)



@api_view(["POST"])
@permission_classes([IsAuthenticated])
def change_password(request):
    """
    Change user password

    POST /api/auth/change-password
    Headers: Authorization: Bearer <access_token>
    Body: {
        "old_password": "...",
        "new_password": "...",
        "new_password_confirm": "..."
    }
    """
    user = request.user

    old_password = request.data.get("old_password")
    new_password = request.data.get("new_password")
    new_password_confirm = request.data.get("new_password_confirm")

    # Validate
    if not user.check_password(old_password):
        return Response(
            {"old_password": ["Incorrect password"]}, status=status.HTTP_400_BAD_REQUEST
        )

    if new_password != new_password_confirm:
        return Response(
            {"new_password": ["Passwords don't match"]},
            status=status.HTTP_400_BAD_REQUEST,
        )

    # Set new password
    user.set_password(new_password)
    user.save()

    return Response(
        {"message": "Password changed successfully"}, status=status.HTTP_200_OK
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def claim_anonymous_routes(request):
    """
    Claim anonymous routes after user registers/logs in

    POST /api/auth/claim-routes
    Headers: Authorization: Bearer <access_token>
    Body: {
        "session_id": "anon_12345..."
    }

    Returns: {
        "claimed_history": 5,
        "claimed_saved": 2
    }
    """
    from .models import RouteHistory, SavedRoute

    session_id = request.data.get("session_id")

    if not session_id:
        return Response(
            {"error": "session_id required"}, status=status.HTTP_400_BAD_REQUEST
        )

    # Transfer history
    history_count = RouteHistory.objects.filter(
        session_id=session_id, user__isnull=True
    ).update(user=request.user, session_id=None)

    # Transfer saved routes
    saved_count = SavedRoute.objects.filter(
        session_id=session_id, user__isnull=True
    ).update(user=request.user, session_id=None)

    return Response(
        {
            "claimed_history": history_count,
            "claimed_saved": saved_count,
            "message": f"Claimed {history_count} history entries and {saved_count} saved routes",
        }
    )
