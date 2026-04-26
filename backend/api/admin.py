from django.contrib import admin
from .models import RouteHistory, SavedRoute, POI, Route


@admin.register(RouteHistory)
class RouteHistoryAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "user_or_session",
        "start_location",
        "distance_km",
        "is_loop",
        "route_count",
        "created_at",
    )
    list_filter = ("is_loop", "created_at", "near_poi_kind")
    search_fields = ("start_location", "user__username", "session_id")
    readonly_fields = ("created_at",)
    date_hierarchy = "created_at"

    def user_or_session(self, obj):
        return obj.user.username if obj.user else f"anon-{obj.session_id[:8]}"

    user_or_session.short_description = "User/Session"

    def distance_km(self, obj):
        return f"{obj.target_distance_m / 1000:.1f} km"

    distance_km.short_description = "Distance"


@admin.register(SavedRoute)
class SavedRouteAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "user_or_session",
        "name",
        "distance_km",
        "is_favorite",
        "created_at",
        "last_accessed",
    )
    list_filter = ("is_loop", "is_favorite", "created_at")
    search_fields = ("name", "notes", "user__username", "session_id")
    readonly_fields = ("created_at", "last_accessed")
    date_hierarchy = "created_at"

    def user_or_session(self, obj):
        return obj.user.username if obj.user else f"anon-{obj.session_id[:8]}"

    user_or_session.short_description = "User/Session"

    def distance_km(self, obj):
        return f"{obj.target_distance_m / 1000:.1f} km"

    distance_km.short_description = "Distance"

@admin.register(POI)
class POIAdmin(admin.ModelAdmin):
    list_display = ('id', 'name', 'kind', 'geom')
    search_fields = ('name', 'kind')


@admin.register(Route)
class RouteAdmin(admin.ModelAdmin):
    list_display = ('id', 'name', 'length_m', 'is_loop', 'source')
    list_filter = ('is_loop', 'source')
    search_fields = ('name',)
