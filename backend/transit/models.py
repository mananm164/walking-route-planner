"""
Transit Models for Public Transport Data
Supports GTFS (General Transit Feed Specification) format
"""

from django.contrib.gis.db import models
from django.utils import timezone

from pois.models import compute_tile_id, compute_region


class TransitAgency(models.Model):
    """
    Transit operators (TfGM, Stagecoach, First Bus, etc.)
    Maps to: agency.txt in GTFS
    """

    agency_id = models.CharField(max_length=50, primary_key=True)
    agency_name = models.CharField(max_length=200)
    agency_url = models.URLField(blank=True)
    agency_timezone = models.CharField(max_length=50, default="Europe/London")
    agency_lang = models.CharField(max_length=10, blank=True)
    agency_phone = models.CharField(max_length=50, blank=True)

    class Meta:
        db_table = "transit_agencies"
        verbose_name_plural = "Transit Agencies"
        ordering = ["agency_name"]

    def __str__(self):
        return self.agency_name


class TransitStop(models.Model):
    """
    Bus stops and tram stations with geographic locations.
    Maps to: stops.txt in GTFS.
    """

    LOCATION_TYPE_CHOICES = [
        (0, "Stop/Platform"),
        (1, "Station"),
        (2, "Entrance/Exit"),
        (3, "Generic Node"),
        (4, "Boarding Area"),
    ]

    WHEELCHAIR_CHOICES = [
        (0, "No information"),
        (1, "Accessible"),
        (2, "Not accessible"),
    ]

    stop_id = models.CharField(max_length=50, primary_key=True)
    stop_code = models.CharField(max_length=50, blank=True, db_index=True)
    stop_name = models.CharField(max_length=200, db_index=True)
    stop_desc = models.TextField(blank=True)
    geom = models.PointField(srid=4326, geography=True)

    location_type = models.IntegerField(choices=LOCATION_TYPE_CHOICES, default=0)
    parent_station = models.CharField(max_length=50, blank=True)
    stop_timezone = models.CharField(max_length=50, blank=True)
    wheelchair_boarding = models.IntegerField(choices=WHEELCHAIR_CHOICES, default=0)

    stop_type = models.CharField(
        max_length=20,
        choices=[
            ("bus", "Bus Stop"),
            ("tram", "Tram Station"),
            ("train", "Train Station"),
        ],
        default="bus",
        db_index=True,
    )

    tile_id = models.CharField(
        max_length=20,
        db_index=True,
        blank=True,
        null=True,
        help_text="Spatial tile bucket matching pois.POI.tile_id scheme",
    )
    region = models.CharField(
        max_length=50,
        db_index=True,
        blank=True,
        null=True,
        help_text="Named region (manchester_city, greater_manchester, …)",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "transit_stops"
        indexes = [
            models.Index(fields=["stop_type"]),
            models.Index(fields=["stop_name"]),
            models.Index(fields=["location_type"]),
            # Tile-based pre-filter indexes
            models.Index(fields=["tile_id"]),
            models.Index(fields=["tile_id", "stop_type"]),
        ]
        ordering = ["stop_name"]

    def save(self, *args, **kwargs):
        """Auto-assign tile_id and region from geometry on every save."""
        if self.geom:
            lat, lon = self.geom.y, self.geom.x
            self.tile_id = compute_tile_id(lat, lon)
            self.region = compute_region(lat, lon)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.stop_name} ({self.stop_type})"


class TransitRoute(models.Model):
    """
    Bus and tram route definitions
    Maps to: routes.txt in GTFS
    """

    ROUTE_TYPE_CHOICES = [
        (0, "Tram/Light Rail"),
        (1, "Subway/Metro"),
        (2, "Rail"),
        (3, "Bus"),
        (4, "Ferry"),
        (5, "Cable Tram"),
        (6, "Aerial Lift"),
        (7, "Funicular"),
        (11, "Trolleybus"),
        (12, "Monorail"),
    ]

    route_id = models.CharField(max_length=50, primary_key=True)
    agency = models.ForeignKey(
        TransitAgency, on_delete=models.CASCADE, related_name="routes"
    )
    route_short_name = models.CharField(max_length=50, db_index=True)
    route_long_name = models.CharField(max_length=200)
    route_desc = models.TextField(blank=True)
    route_type = models.IntegerField(choices=ROUTE_TYPE_CHOICES)
    route_url = models.URLField(blank=True)
    route_color = models.CharField(max_length=6, blank=True)
    route_text_color = models.CharField(max_length=6, blank=True)
    route_sort_order = models.IntegerField(null=True, blank=True)

    class Meta:
        db_table = "transit_routes"
        indexes = [
            models.Index(fields=["route_short_name"]),
            models.Index(fields=["route_type"]),
            models.Index(fields=["agency", "route_type"]),
        ]
        ordering = ["route_sort_order", "route_short_name"]

    def __str__(self):
        return f"{self.route_short_name}: {self.route_long_name}"

    @property
    def is_tram(self):
        return self.route_type == 0

    @property
    def is_bus(self):
        return self.route_type == 3

    @property
    def is_train(self):
        return self.route_type == 2


class TransitTrip(models.Model):
    """
    Individual service trips (specific bus/tram journeys)
    Maps to: trips.txt in GTFS
    """

    DIRECTION_CHOICES = [
        (0, "Outbound"),
        (1, "Inbound"),
    ]

    WHEELCHAIR_CHOICES = [
        (0, "No information"),
        (1, "Accessible"),
        (2, "Not accessible"),
    ]

    BIKES_CHOICES = [
        (0, "No information"),
        (1, "Allowed"),
        (2, "Not allowed"),
    ]

    trip_id = models.CharField(max_length=50, primary_key=True)
    route = models.ForeignKey(
        TransitRoute, on_delete=models.CASCADE, related_name="trips"
    )
    service_id = models.CharField(max_length=50, db_index=True)
    trip_headsign = models.CharField(max_length=200)
    trip_short_name = models.CharField(max_length=50, blank=True)
    direction_id = models.IntegerField(choices=DIRECTION_CHOICES, default=0)
    block_id = models.CharField(max_length=50, blank=True)
    shape_id = models.CharField(max_length=50, blank=True)
    wheelchair_accessible = models.IntegerField(choices=WHEELCHAIR_CHOICES, default=0)
    bikes_allowed = models.IntegerField(choices=BIKES_CHOICES, default=0)

    class Meta:
        db_table = "transit_trips"
        indexes = [
            models.Index(fields=["service_id"]),
            models.Index(fields=["route", "direction_id"]),
            models.Index(fields=["shape_id"]),
        ]

    def __str__(self):
        return f"{self.route.route_short_name} → {self.trip_headsign}"


class StopTime(models.Model):
    """
    Schedule: when each trip stops at each stop.
    Maps to: stop_times.txt in GTFS.

    StopTime is NOT spatially partitioned — it is queried by stop_id or
    trip_id, never by geometry.  The existing (stop, departure_time) and
    (trip, stop_sequence) indexes are already optimal for the CSA and
    multimodal_suggestions.py query patterns.
    """

    PICKUP_CHOICES = [
        (0, "Regular pickup"),
        (1, "No pickup"),
        (2, "Must phone"),
        (3, "Must coordinate"),
    ]

    DROPOFF_CHOICES = [
        (0, "Regular dropoff"),
        (1, "No dropoff"),
        (2, "Must phone"),
        (3, "Must coordinate"),
    ]

    TIMEPOINT_CHOICES = [
        (0, "Approximate"),
        (1, "Exact"),
    ]

    id = models.BigAutoField(primary_key=True)
    trip = models.ForeignKey(
        TransitTrip, on_delete=models.CASCADE, related_name="stop_times"
    )
    stop = models.ForeignKey(
        TransitStop, on_delete=models.CASCADE, related_name="stop_times"
    )
    arrival_time = models.TimeField()
    departure_time = models.TimeField()
    stop_sequence = models.IntegerField()
    stop_headsign = models.CharField(max_length=200, blank=True)
    pickup_type = models.IntegerField(choices=PICKUP_CHOICES, default=0)
    drop_off_type = models.IntegerField(choices=DROPOFF_CHOICES, default=0)
    shape_dist_traveled = models.FloatField(null=True, blank=True)
    timepoint = models.IntegerField(choices=TIMEPOINT_CHOICES, default=1)

    class Meta:
        db_table = "transit_stop_times"
        ordering = ["stop_sequence"]
        indexes = [
            models.Index(fields=["trip", "stop_sequence"]),
            models.Index(fields=["stop", "departure_time"]),
            models.Index(fields=["arrival_time"]),
        ]
        unique_together = [["trip", "stop_sequence"]]

    def __str__(self):
        return f"{self.trip.route.route_short_name} @ {self.stop.stop_name} {self.departure_time}"


class ServiceCalendar(models.Model):
    """
    Service operating days (which days services run)
    Maps to: calendar.txt in GTFS
    """

    service_id = models.CharField(max_length=50, primary_key=True)
    monday = models.BooleanField(default=False)
    tuesday = models.BooleanField(default=False)
    wednesday = models.BooleanField(default=False)
    thursday = models.BooleanField(default=False)
    friday = models.BooleanField(default=False)
    saturday = models.BooleanField(default=False)
    sunday = models.BooleanField(default=False)
    start_date = models.DateField()
    end_date = models.DateField()

    class Meta:
        db_table = "transit_service_calendar"
        indexes = [
            models.Index(fields=["start_date", "end_date"]),
        ]
        ordering = ["service_id"]

    def operates_on(self, date):
        if not (self.start_date <= date <= self.end_date):
            return False
        weekday = date.strftime("%A").lower()
        return getattr(self, weekday, False)

    def get_operating_days(self):
        days = []
        for day in [
            "monday",
            "tuesday",
            "wednesday",
            "thursday",
            "friday",
            "saturday",
            "sunday",
        ]:
            if getattr(self, day):
                days.append(day[:3].upper())
        return days

    def __str__(self):
        days = ",".join(self.get_operating_days())
        return f"{self.service_id} ({days})"


class ServiceCalendarDate(models.Model):
    """
    Service exceptions (holidays, special dates)
    Maps to: calendar_dates.txt in GTFS
    """

    EXCEPTION_TYPE_CHOICES = [
        (1, "Service added"),
        (2, "Service removed"),
    ]

    id = models.BigAutoField(primary_key=True)
    service_id = models.CharField(max_length=50, db_index=True)
    date = models.DateField()
    exception_type = models.IntegerField(choices=EXCEPTION_TYPE_CHOICES)

    class Meta:
        db_table = "transit_service_calendar_dates"
        indexes = [
            models.Index(fields=["service_id", "date"]),
            models.Index(fields=["date"]),
        ]
        unique_together = [["service_id", "date"]]
        ordering = ["date"]

    def __str__(self):
        exception = "Added" if self.exception_type == 1 else "Removed"
        return f"{self.service_id} on {self.date} ({exception})"


class RouteShape(models.Model):
    """
    Geographic path that routes follow (for visualization)
    Maps to: shapes.txt in GTFS
    """

    id = models.BigAutoField(primary_key=True)
    shape_id = models.CharField(max_length=50, db_index=True)
    shape_pt_lat = models.FloatField()
    shape_pt_lon = models.FloatField()
    shape_pt_sequence = models.IntegerField()
    shape_dist_traveled = models.FloatField(null=True, blank=True)

    class Meta:
        db_table = "transit_route_shapes"
        ordering = ["shape_id", "shape_pt_sequence"]
        indexes = [
            models.Index(fields=["shape_id", "shape_pt_sequence"]),
        ]
        unique_together = [["shape_id", "shape_pt_sequence"]]

    def __str__(self):
        return f"Shape {self.shape_id} point {self.shape_pt_sequence}"


class TransferConnection(models.Model):
    """
    Walking connections between nearby transit stops (for transfers).
    Used by CSA algorithm to enable multi-hop transit journeys.
    """

    id = models.BigAutoField(primary_key=True)
    from_stop = models.ForeignKey(
        TransitStop,
        on_delete=models.CASCADE,
        related_name="transfers_from",
        db_column="from_stop_id",
    )
    to_stop = models.ForeignKey(
        TransitStop,
        on_delete=models.CASCADE,
        related_name="transfers_to",
        db_column="to_stop_id",
    )

    distance_m = models.FloatField(help_text="Walking distance in meters")
    walk_time_seconds = models.IntegerField(
        help_text="Estimated walking time in seconds (at 1.4 m/s pace)"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "transit_transfer_connections"
        indexes = [
            models.Index(fields=["from_stop"]),
            models.Index(fields=["to_stop"]),
            models.Index(fields=["distance_m"]),
        ]
        unique_together = [["from_stop", "to_stop"]]
        ordering = ["from_stop", "distance_m"]

    def __str__(self):
        return (
            f"{self.from_stop.stop_name} → {self.to_stop.stop_name} "
            f"({self.distance_m:.0f}m, {self.walk_time_seconds}s)"
        )

    @property
    def walk_time_minutes(self):
        return round(self.walk_time_seconds / 60, 1)
