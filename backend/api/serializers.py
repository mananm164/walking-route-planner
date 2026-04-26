from rest_framework_gis.serializers import GeoFeatureModelSerializer
from rest_framework import serializers
from .models import POI, Route, RouteHistory, SavedRoute


class GeocodeSearchQuerySerializer(serializers.Serializer):
    query = serializers.CharField(min_length=2, max_length=300)


class GeocodeReverseQuerySerializer(serializers.Serializer):
    lat = serializers.FloatField()
    lng = serializers.FloatField()


class SuggestParamsSerializer(serializers.Serializer):
    # Optional start point provided by the client (search or live location)
    start_lat = serializers.FloatField(required=False)
    start_lng = serializers.FloatField(required=False)


class POISerializer(GeoFeatureModelSerializer):
    class Meta:
        model = POI
        geo_field = "geom"
        fields = ("id", "name", "kind")


class RouteSerializer(GeoFeatureModelSerializer):
    class Meta:
        model = Route
        geo_field = "geom"
        fields = ("id", "name", "length_m", "is_loop", "source", "osm_id")


class RouteHistorySerializer(serializers.ModelSerializer):
    """Serializer for RouteHistory model"""

    class Meta:
        model = RouteHistory
        fields = [
            "id",
            "user",
            "session_id",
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
        read_only_fields = ["id", "created_at"]


class SavedRouteSerializer(serializers.ModelSerializer):
    """Serializer for SavedRoute model"""

    class Meta:
        model = SavedRoute
        fields = [
            "id",
            "user",
            "session_id",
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
        read_only_fields = ["id", "created_at", "last_accessed"]
