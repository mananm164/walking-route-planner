from django.utils import timezone
from datetime import timedelta

from django.contrib.gis.db import models
from django.conf import settings
from django.contrib.postgres.indexes import GistIndex


def poi_default_fresh_until():
    ttl_days = getattr(settings, "POI_CACHE_TTL_DAYS", 14)
    return timezone.now() + timedelta(days=ttl_days)


# Tile resolution: 0.05° lat × 0.05° lon ≈ 5.5 km × 3.5 km at Manchester's latitude
TILE_SIZE_LAT = 0.05
TILE_SIZE_LON = 0.05


def compute_tile_id(lat: float, lon: float) -> str:
    """
    Return a string tile identifier for a (lat, lon) coordinate.

    Format: "<floor_lat_2dp>_<floor_lon_2dp>"

    The floor is computed at TILE_SIZE precision so all points within the same tile get the same key.  
    """
    import math

    tile_lat = math.floor(lat / TILE_SIZE_LAT) * TILE_SIZE_LAT
    tile_lon = math.floor(lon / TILE_SIZE_LON) * TILE_SIZE_LON
    return f"{tile_lat:.2f}_{tile_lon:.2f}"


def compute_region(lat: float, lon: float) -> str:
    """
    Return the most specific named region for a coordinate, or 'other'.

    Regions are checked most-specific first so a Manchester city-centre point
    gets 'manchester_city', not 'greater_manchester'.
    """
    # (name, west, south, east, north) — ordered most-specific first
    REGIONS = [
        ("manchester_city", -2.35, 53.40, -2.15, 53.55),
        ("salford", -2.32, 53.46, -2.26, 53.50),
        ("greater_manchester", -2.60, 53.35, -2.00, 53.60),
        ("liverpool", -3.15, 53.30, -2.75, 53.55),
        ("cheshire", -3.00, 53.00, -1.90, 53.55),
    ]
    for name, west, south, east, north in REGIONS:
        if west <= lon <= east and south <= lat <= north:
            return name
    return "other"


def tiles_for_radius(lat: float, lon: float, radius_m: float) -> list:
    """
    Return all tile_ids that overlap a circle of radius_m metres centred on
    (lat, lon).  Used to build the pre-filter clause in queries.

    We convert radius_m to degrees (approximate, sufficient for ≤ 5 km) and
    expand by one full tile in each direction to avoid edge cases.
    """
    import math

    dlat = (radius_m / 111_320.0) + TILE_SIZE_LAT
    dlon = (
        radius_m / (111_320.0 * math.cos(math.radians(lat)) or 1e-9)
    ) + TILE_SIZE_LON

    min_lat = lat - dlat
    max_lat = lat + dlat
    min_lon = lon - dlon
    max_lon = lon + dlon

    tile_ids = []
    t_lat = math.floor(min_lat / TILE_SIZE_LAT) * TILE_SIZE_LAT
    while t_lat <= max_lat:
        t_lon = math.floor(min_lon / TILE_SIZE_LON) * TILE_SIZE_LON
        while t_lon <= max_lon:
            tile_ids.append(f"{t_lat:.2f}_{t_lon:.2f}")
            t_lon += TILE_SIZE_LON
        t_lat += TILE_SIZE_LAT

    return tile_ids



class POI(models.Model):
    SOURCE_OSM = "osm"
    SOURCE_CHOICES = [(SOURCE_OSM, "OpenStreetMap")]

    name = models.CharField(max_length=255, blank=True)
    category = models.CharField(max_length=64, db_index=True)
    address = models.CharField(max_length=512, blank=True)
    rating = models.FloatField(null=True, blank=True)
    rating_count = models.IntegerField(null=True, blank=True)
    opening_hours_raw = models.CharField(max_length=512, blank=True, null=True)

    phone = models.CharField(max_length=50, blank=True, null=True)
    website = models.URLField(max_length=500, blank=True, null=True)
    wikipedia = models.CharField(max_length=255, blank=True, null=True)
    description = models.TextField(blank=True, null=True)

    source = models.CharField(max_length=20, choices=SOURCE_CHOICES, default=SOURCE_OSM)
    source_id = models.CharField(max_length=64)
    geom = models.PointField(srid=4326, geography=True)

    tile_id = models.CharField(
        max_length=20,
        db_index=True,
        blank=True,
        null=True,
        help_text="Spatial tile bucket (e.g. '53.45_-2.25') for pre-filtering",
    )
    region = models.CharField(
        max_length=50,
        db_index=True,
        blank=True,
        null=True,
        help_text="Named region (manchester_city, greater_manchester, …)",
    )

    fetched_at = models.DateTimeField(auto_now_add=True)
    fresh_until = models.DateTimeField(db_index=True, default=poi_default_fresh_until)
    raw_json = models.JSONField(null=True, blank=True)

    class Meta:
        unique_together = (("source", "source_id"),)
        indexes = [
            # Core spatial index
            GistIndex(fields=["geom"]),
            # Single-column indexes
            models.Index(fields=["category"]),
            models.Index(fields=["fresh_until"]),
            models.Index(fields=["tile_id"]),
            models.Index(fields=["region"]),
            models.Index(fields=["tile_id", "category"]),
            models.Index(fields=["region", "category"]),
            # Covering index for the full hot-path filter
            models.Index(fields=["tile_id", "category", "fresh_until"]),
        ]

    def save(self, *args, **kwargs):
        """Auto-assign tile_id and region from geometry on every save."""
        if self.geom:
            lat, lon = self.geom.y, self.geom.x
            self.tile_id = compute_tile_id(lat, lon)
            self.region = compute_region(lat, lon)
        super().save(*args, **kwargs)

    def mark_fresh(self):
        ttl_days = getattr(settings, "POI_CACHE_TTL_DAYS", 14)
        self.fresh_until = timezone.now() + timedelta(days=ttl_days)

    def __str__(self):
        return f"{self.name or '[unnamed]'} ({self.category})"
