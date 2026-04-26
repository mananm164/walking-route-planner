"""
Django Admin Configuration for Transit App
"""

from django.contrib import admin
from transit.models import (
    TransitAgency,
    TransitStop,
    TransitRoute,
    TransitTrip,
    StopTime,
    ServiceCalendar,
    ServiceCalendarDate,
    RouteShape,
    TransferConnection,
)


@admin.register(TransitAgency)
class TransitAgencyAdmin(admin.ModelAdmin):
    list_display = ["agency_id", "agency_name", "agency_timezone", "agency_phone"]
    search_fields = ["agency_name", "agency_id"]
    ordering = ["agency_name"]


@admin.register(TransitStop)
class TransitStopAdmin(admin.ModelAdmin):
    list_display = [
        "stop_id",
        "stop_name",
        "stop_type",
        "location_type",
        "wheelchair_boarding",
    ]
    list_filter = ["stop_type", "location_type", "wheelchair_boarding"]
    search_fields = ["stop_id", "stop_name", "stop_code"]
    ordering = ["stop_name"]
    readonly_fields = ["created_at", "updated_at"]


@admin.register(TransitRoute)
class TransitRouteAdmin(admin.ModelAdmin):
    list_display = [
        "route_id",
        "route_short_name",
        "route_long_name",
        "route_type",
        "agency",
    ]
    list_filter = ["route_type", "agency"]
    search_fields = ["route_id", "route_short_name", "route_long_name"]
    ordering = ["route_sort_order", "route_short_name"]
    raw_id_fields = ["agency"]


@admin.register(TransitTrip)
class TransitTripAdmin(admin.ModelAdmin):
    list_display = ["trip_id", "route", "trip_headsign", "direction_id", "service_id"]
    list_filter = ["direction_id", "wheelchair_accessible", "bikes_allowed"]
    search_fields = ["trip_id", "trip_headsign", "service_id"]
    raw_id_fields = ["route"]
    ordering = ["trip_id"]


@admin.register(StopTime)
class StopTimeAdmin(admin.ModelAdmin):
    list_display = ["trip", "stop", "stop_sequence", "arrival_time", "departure_time"]
    list_filter = ["pickup_type", "drop_off_type", "timepoint"]
    search_fields = ["trip__trip_id", "stop__stop_name"]
    raw_id_fields = ["trip", "stop"]
    ordering = ["trip", "stop_sequence"]


@admin.register(ServiceCalendar)
class ServiceCalendarAdmin(admin.ModelAdmin):
    list_display = [
        "service_id",
        "get_operating_days_display",
        "start_date",
        "end_date",
    ]
    list_filter = [
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
    ]
    search_fields = ["service_id"]
    ordering = ["service_id"]

    def get_operating_days_display(self, obj):
        """Display which days service operates"""
        return ", ".join(obj.get_operating_days())

    get_operating_days_display.short_description = "Operating Days"


@admin.register(ServiceCalendarDate)
class ServiceCalendarDateAdmin(admin.ModelAdmin):
    list_display = ["service_id", "date", "exception_type"]
    list_filter = ["exception_type", "date"]
    search_fields = ["service_id"]
    ordering = ["-date"]


@admin.register(RouteShape)
class RouteShapeAdmin(admin.ModelAdmin):
    list_display = ["shape_id", "shape_pt_sequence", "shape_pt_lat", "shape_pt_lon"]
    list_filter = ["shape_id"]
    search_fields = ["shape_id"]
    ordering = ["shape_id", "shape_pt_sequence"]


@admin.register(TransferConnection)
class TransferConnectionAdmin(admin.ModelAdmin):
    list_display = [
        "from_stop",
        "to_stop",
        "distance_m",
        "walk_time_minutes",
        "created_at",
    ]
    list_filter = ["distance_m"]
    search_fields = ["from_stop__stop_name", "to_stop__stop_name"]
    raw_id_fields = ["from_stop", "to_stop"]
    ordering = ["from_stop", "distance_m"]
    readonly_fields = ["created_at"]

    def get_queryset(self, request):
        """Optimize queries by selecting related stops"""
        qs = super().get_queryset(request)
        return qs.select_related("from_stop", "to_stop")
