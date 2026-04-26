from django.contrib import admin
from .models import POI


@admin.register(POI)
class POIAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "name",
        "category",
        "tile_id",
        "region",
        "rating",
        "fresh_until",
        "source",
    )
    list_filter = ("category", "region", "source")
    search_fields = ("name", "category", "tile_id", "region", "address")
    readonly_fields = ("id", "tile_id", "region", "fetched_at")
    ordering = ("-fetched_at",)

    fieldsets = (
        (
            "Core",
            {
                "fields": ("id", "name", "category", "source", "source_id", "geom"),
            },
        ),
        (
            "Spatial partitioning",
            {
                "fields": ("tile_id", "region"),
                "description": (
                    "Assigned automatically from geom on every save. "
                    "tile_id groups POIs into ~5.5 km × 3.5 km buckets for fast pre-filtering."
                ),
            },
        ),
        (
            "Details",
            {
                "fields": (
                    "address",
                    "phone",
                    "website",
                    "wikipedia",
                    "description",
                    "opening_hours_raw",
                    "rating",
                    "rating_count",
                ),
            },
        ),
        (
            "Cache",
            {
                "fields": ("fetched_at", "fresh_until", "raw_json"),
            },
        ),
    )
