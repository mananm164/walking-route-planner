from django.contrib.gis.db import models
from django.contrib.auth.models import User
from django.conf import settings


# Create your models here.
class POI(models.Model):
    name = models.CharField(max_length=200)  # POI Name
    kind = models.CharField(max_length=40)  # Pub, viewpoint, bus stop and more
    geom = models.PointField(srid=4326)

    def __str__(self):
        return "f{self.name} ({self.kind})"  # format: Name (kind)


class Route(models.Model):
    name = models.CharField(max_length=200)  # Route name
    geom = models.LineStringField(srid=4326)
    length_m = models.FloatField()  # Route length
    is_loop = models.BooleanField(
        default=True
    )  # Bool to check if route is a circular loop

    source = models.CharField(max_length=32, default="manual")
    osm_id = models.BigIntegerField(null=True, blank=True, unique=True)

    def __str__(self):
        return self.name or f"Route {self.pk}"


class RouteHistory(models.Model):
    """
    Automatic history of all route generation requests.
    Supports both authenticated users and anonymous sessions.
    """

    # User (nullable for anonymous)
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="route_history",
        help_text="Owner of the route (null for anonymous users)",
    )

    # Anonymous session tracking
    session_id = models.CharField(
        max_length=64,
        db_index=True,
        null=True,
        blank=True,
        help_text="Session ID for anonymous users",
    )

    # Start location
    start_lat = models.FloatField()
    start_lng = models.FloatField()
    start_location = models.CharField(
        max_length=255, help_text="Human-readable start location"
    )

    # Route parameters (what the user requested)
    target_distance_m = models.FloatField(help_text="Target distance in meters")
    time_min = models.IntegerField(help_text="Requested duration in minutes")
    pace_m_per_min = models.FloatField(default=80.0, help_text="Walking pace")
    is_loop = models.BooleanField(default=False, help_text="Circular route")
    near_poi_kind = models.CharField(
        max_length=32,
        null=True,
        blank=True,
        help_text="POI category preference (pub, cafe, park, etc.)",
    )
    near_poi_radius_m = models.FloatField(
        default=400.0, help_text="POI search radius in meters"
    )

    # Generated routes (full GeoJSON FeatureCollection)
    routes_geojson = models.JSONField(
        help_text="Complete GeoJSON FeatureCollection with all generated routes"
    )
    route_count = models.IntegerField(
        default=0, help_text="Number of routes generated (k parameter)"
    )

    shown_poi_ids = models.JSONField(
        default=list,
        blank=True,
        help_text="POI IDs shown to this user in discovery results (for novelty tracking)",
    )

    # Metadata
    computation_time_s = models.FloatField(
        null=True, blank=True, help_text="Time taken to generate routes"
    )

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "-created_at"]),
            models.Index(fields=["session_id", "-created_at"]),
            models.Index(fields=["created_at"]),  # For cleanup tasks
        ]
        verbose_name = "Route History Entry"
        verbose_name_plural = "Route History"

    def __str__(self):
        user_str = self.user.username if self.user else f"anon-{self.session_id[:8]}"
        return f"{user_str}: {self.start_location} - {self.created_at.strftime('%Y-%m-%d %H:%M')}"

    @property
    def is_anonymous(self):
        """Check if this is an anonymous user's route"""
        return self.user is None


class SavedRoute(models.Model):
    """
    User-saved favorite routes with custom names and tags.
    """

    # User (nullable for anonymous)
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="saved_routes",
        help_text="Owner of the saved route",
    )

    # Anonymous session tracking
    session_id = models.CharField(
        max_length=64,
        db_index=True,
        null=True,
        blank=True,
        help_text="Session ID for anonymous users",
    )

    # Reference to original history entry (optional)
    history = models.ForeignKey(
        RouteHistory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="saved_versions",
        help_text="Original history entry this was saved from",
    )

    # Custom metadata
    name = models.CharField(
        max_length=100, help_text="User-provided name for the route"
    )
    notes = models.TextField(blank=True, help_text="User notes about the route")
    tags = models.JSONField(
        default=list,
        help_text='Tags for categorization (e.g., ["pub", "evening", "scenic"])',
    )
    is_favorite = models.BooleanField(default=False, help_text="Mark as extra favorite")

    # Denormalized route data (for quick access without joins)
    start_location = models.CharField(max_length=255)
    target_distance_m = models.FloatField()
    is_loop = models.BooleanField(default=False)
    routes_geojson = models.JSONField(help_text="Complete route GeoJSON")
    route_count = models.IntegerField(default=0)

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    last_accessed = models.DateTimeField(
        auto_now=True, help_text="Last time route was viewed"
    )

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "-created_at"]),
            models.Index(fields=["session_id", "-created_at"]),
            models.Index(fields=["user", "is_favorite"]),
        ]
        verbose_name = "Saved Route"
        verbose_name_plural = "Saved Routes"

    def __str__(self):
        user_str = self.user.username if self.user else f"anon-{self.session_id[:8]}"
        return f"{user_str}: {self.name}"

    @property
    def is_anonymous(self):
        """Check if this is an anonymous user's route"""
        return self.user is None

    def save(self, *args, **kwargs):
        """Override save to ensure at least one identifier (user or session_id)"""
        if not self.user and not self.session_id:
            raise ValueError("SavedRoute must have either user or session_id")
        super().save(*args, **kwargs)
