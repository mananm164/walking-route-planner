"""
Transit API Serializers
Handles serialization of transit models for API responses
"""

from rest_framework import serializers
from rest_framework_gis.serializers import GeoFeatureModelSerializer
from transit.models import (
    TransitAgency,
    TransitStop,
    TransitRoute,
    TransitTrip,
    StopTime,
    ServiceCalendar,
    TransferConnection,
)


class TransitAgencySerializer(serializers.ModelSerializer):
    # Serializers for Transit Agency
    class Meta:
        model = TransitAgency
        fields = [
            "agency_id",
            "agency_name",
            "agency_url",
            "agency_timezone",
            "agency_phone",
        ]


class TransitStopSerializer(GeoFeatureModelSerializer):
    """
    GeoJSON serializer for transit stops
    Returns stops in GeoJSON format for mapping
    """

    class Meta:
        model = TransitStop
        geo_field = "geom"
        fields = [
            "stop_id",
            "stop_code",
            "stop_name",
            "stop_desc",
            "stop_type",
            "location_type",
            "wheelchair_boarding",
        ]


class TransitStopDetailSerializer(serializers.ModelSerializer):
    """
    Detailed stop serializer (non-GeoJSON)
    Used for single stop details
    """

    latitude = serializers.SerializerMethodField()
    longitude = serializers.SerializerMethodField()

    class Meta:
        model = TransitStop
        fields = [
            "stop_id",
            "stop_code",
            "stop_name",
            "stop_desc",
            "stop_type",
            "location_type",
            "wheelchair_boarding",
            "latitude",
            "longitude",
        ]

    def get_latitude(self, obj):
        return obj.geom.y

    def get_longitude(self, obj):
        return obj.geom.x


class TransitRouteSerializer(serializers.ModelSerializer):
    """Serializer for transit routes"""

    agency_name = serializers.CharField(source="agency.agency_name", read_only=True)
    route_type_display = serializers.SerializerMethodField()

    class Meta:
        model = TransitRoute
        fields = [
            "route_id",
            "route_short_name",
            "route_long_name",
            "route_type",
            "route_type_display",
            "route_color",
            "route_text_color",
            "agency_name",
        ]

    def get_route_type_display(self, obj):
        """Human-readable route type"""
        type_map = {
            0: "Tram",
            1: "Subway",
            2: "Rail",
            3: "Bus",
            4: "Ferry",
        }
        return type_map.get(obj.route_type, "Unknown")


class TransitTripSerializer(serializers.ModelSerializer):
    """Serializer for transit trips"""

    route_short_name = serializers.CharField(
        source="route.route_short_name", read_only=True
    )
    route_long_name = serializers.CharField(
        source="route.route_long_name", read_only=True
    )

    class Meta:
        model = TransitTrip
        fields = [
            "trip_id",
            "route_short_name",
            "route_long_name",
            "trip_headsign",
            "direction_id",
            "wheelchair_accessible",
        ]


class NextDepartureSerializer(serializers.Serializer):
    """
    Serializer for next departure information
    Not tied to a model - used for computed data
    """

    route_short_name = serializers.CharField()
    route_long_name = serializers.CharField()
    route_color = serializers.CharField()
    trip_headsign = serializers.CharField()
    departure_time = serializers.TimeField()
    minutes_until = serializers.IntegerField()
    route_type = serializers.IntegerField()
    route_type_display = serializers.CharField()


class StopWithDeparturesSerializer(serializers.ModelSerializer):
    """
    Stop serializer with next departures included
    """

    latitude = serializers.SerializerMethodField()
    longitude = serializers.SerializerMethodField()
    next_departures = NextDepartureSerializer(many=True, read_only=True)

    class Meta:
        model = TransitStop
        fields = [
            "stop_id",
            "stop_code",
            "stop_name",
            "stop_type",
            "latitude",
            "longitude",
            "next_departures",
        ]

    def get_latitude(self, obj):
        return obj.geom.y

    def get_longitude(self, obj):
        return obj.geom.x


class StopAlongRouteSerializer(serializers.Serializer):
    """
    Serializer for stops along a walking route
    """

    stop_id = serializers.CharField()
    stop_name = serializers.CharField()
    stop_type = serializers.CharField()
    latitude = serializers.FloatField()
    longitude = serializers.FloatField()
    distance_along_route_m = serializers.FloatField()


# ADD THESE TO THE END OF YOUR EXISTING transit/serializers.py


class TransferConnectionSerializer(serializers.ModelSerializer):
    """Serializer for transfer connections"""

    from_stop_name = serializers.CharField(source="from_stop.stop_name", read_only=True)
    to_stop_name = serializers.CharField(source="to_stop.stop_name", read_only=True)
    walk_time_minutes = serializers.FloatField(read_only=True)

    class Meta:
        model = TransferConnection
        fields = [
            "from_stop",
            "from_stop_name",
            "to_stop",
            "to_stop_name",
            "distance_m",
            "walk_time_seconds",
            "walk_time_minutes",
        ]


class TransitRouteRequestSerializer(serializers.Serializer):
    """Serializer for transit route request"""

    from_stop_ids = serializers.ListField(
        child=serializers.CharField(), help_text="List of origin stop IDs"
    )
    to_stop_ids = serializers.ListField(
        child=serializers.CharField(), help_text="List of destination stop IDs"
    )
    depart_time = serializers.TimeField(
        required=False, help_text="Departure time (HH:MM:SS), defaults to now"
    )
    max_transfers = serializers.IntegerField(
        default=3, min_value=0, max_value=5, help_text="Maximum number of transfers"
    )


class TransitRouteResponseSerializer(serializers.Serializer):
    """Serializer for transit route response"""

    departure_time = serializers.TimeField()
    arrival_time = serializers.TimeField()
    total_time_minutes = serializers.IntegerField()
    num_transfers = serializers.IntegerField()
    legs = serializers.ListField()
