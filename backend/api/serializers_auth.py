from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers
from rest_framework.validators import UniqueValidator
from .models import RouteHistory, SavedRoute


class UserRegistrationSerializer(serializers.ModelSerializer):
    """Serializer for user registration"""

    email = serializers.EmailField(
        required=True, validators=[UniqueValidator(queryset=User.objects.all())]
    )
    password = serializers.CharField(
        write_only=True,
        required=True,
        validators=[validate_password],
        style={"input_type": "password"},
    )
    password_confirm = serializers.CharField(
        write_only=True, required=True, style={"input_type": "password"}
    )

    class Meta:
        model = User
        fields = (
            "username",
            "email",
            "password",
            "password_confirm",
            "first_name",
            "last_name",
        )
        extra_kwargs = {
            "first_name": {"required": False},
            "last_name": {"required": False},
        }

    def validate(self, attrs):
        if attrs["password"] != attrs["password_confirm"]:
            raise serializers.ValidationError({"password": "Passwords don't match"})
        return attrs

    def create(self, validated_data):
        validated_data.pop("password_confirm")
        user = User.objects.create_user(
            username=validated_data["username"],
            email=validated_data["email"],
            password=validated_data["password"],
            first_name=validated_data.get("first_name", ""),
            last_name=validated_data.get("last_name", ""),
        )
        return user


class UserSerializer(serializers.ModelSerializer):
    """Serializer for user profile"""

    class Meta:
        model = User
        fields = ("id", "username", "email", "first_name", "last_name", "date_joined")
        read_only_fields = ("id", "date_joined")


class RouteHistorySerializer(serializers.ModelSerializer):
    """Serializer for route history entries"""

    is_anonymous = serializers.BooleanField(read_only=True)
    username = serializers.CharField(
        source="user.username", read_only=True, allow_null=True
    )

    class Meta:
        model = RouteHistory
        fields = [
            "id",
            "user",
            "username",
            "session_id",
            "is_anonymous",
            "start_lat",
            "start_lng",
            "start_location",
            "target_distance_m",
            "time_min",
            "pace_m_per_min",
            "is_loop",
            "near_poi_kind",
            "near_poi_radius_m",
            "routes_geojson",
            "route_count",
            "computation_time_s",
            "created_at",
        ]
        read_only_fields = ["id", "created_at", "is_anonymous", "username"]

    def validate(self, attrs):
        """Ensure either user or session_id is provided"""
        request = self.context.get("request")

        # If user is authenticated, use user
        if request and request.user and request.user.is_authenticated:
            attrs["user"] = request.user
            attrs["session_id"] = None
        # Otherwise require session_id
        elif not attrs.get("session_id"):
            raise serializers.ValidationError(
                {"session_id": "session_id is required for anonymous users"}
            )

        return attrs


class RouteHistoryListSerializer(serializers.ModelSerializer):
    """Lighter serializer for listing history (without full GeoJSON)"""

    is_anonymous = serializers.BooleanField(read_only=True)
    username = serializers.CharField(
        source="user.username", read_only=True, allow_null=True
    )

    class Meta:
        model = RouteHistory
        fields = [
            "id",
            "username",
            "is_anonymous",
            "start_location",
            "target_distance_m",
            "time_min",
            "is_loop",
            "near_poi_kind",
            "route_count",
            "created_at",
        ]
        read_only_fields = ["id", "created_at", "is_anonymous", "username"]


class SavedRouteSerializer(serializers.ModelSerializer):
    """Serializer for saved routes"""

    is_anonymous = serializers.BooleanField(read_only=True)
    username = serializers.CharField(
        source="user.username", read_only=True, allow_null=True
    )

    class Meta:
        model = SavedRoute
        fields = [
            "id",
            "user",
            "username",
            "session_id",
            "is_anonymous",
            "history",
            "name",
            "notes",
            "tags",
            "is_favorite",
            "start_location",
            "target_distance_m",
            "is_loop",
            "routes_geojson",
            "route_count",
            "created_at",
            "last_accessed",
        ]
        read_only_fields = [
            "id",
            "created_at",
            "last_accessed",
            "is_anonymous",
            "username",
        ]

    def validate(self, attrs):
        """Ensure either user or session_id is provided"""
        request = self.context.get("request")

        # If user is authenticated, use user
        if request and request.user and request.user.is_authenticated:
            attrs["user"] = request.user
            attrs["session_id"] = None
        # Otherwise require session_id
        elif not attrs.get("session_id"):
            raise serializers.ValidationError(
                {"session_id": "session_id is required for anonymous users"}
            )

        return attrs


class SavedRouteListSerializer(serializers.ModelSerializer):
    """Lighter serializer for listing saved routes"""

    is_anonymous = serializers.BooleanField(read_only=True)
    username = serializers.CharField(
        source="user.username", read_only=True, allow_null=True
    )

    class Meta:
        model = SavedRoute
        fields = [
            "id",
            "username",
            "is_anonymous",
            "name",
            "tags",
            "is_favorite",
            "start_location",
            "target_distance_m",
            "is_loop",
            "route_count",
            "created_at",
            "last_accessed",
        ]
        read_only_fields = [
            "id",
            "created_at",
            "last_accessed",
            "is_anonymous",
            "username",
        ]


class SaveRouteFromHistorySerializer(serializers.Serializer):
    """Serializer for saving a route from history"""

    history_id = serializers.IntegerField(required=True)
    name = serializers.CharField(required=True, max_length=100)
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    tags = serializers.ListField(
        child=serializers.CharField(max_length=50), required=False, default=list
    )
    is_favorite = serializers.BooleanField(required=False, default=False)

    def validate_history_id(self, value):
        """Ensure history entry exists and belongs to user"""
        request = self.context.get("request")

        try:
            if request.user.is_authenticated:
                history = RouteHistory.objects.get(id=value, user=request.user)
            else:
                session_id = request.data.get("session_id")
                if not session_id:
                    raise serializers.ValidationError(
                        "session_id required for anonymous users"
                    )
                history = RouteHistory.objects.get(id=value, session_id=session_id)
        except RouteHistory.DoesNotExist:
            raise serializers.ValidationError("Route history entry not found")

        return value
