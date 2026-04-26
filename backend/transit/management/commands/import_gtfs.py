"""
GTFS Import Management Command
Import transit data from GTFS (General Transit Feed Specification) format

Usage:
    python manage.py import_gtfs /path/to/gtfs.zip
    python manage.py import_gtfs /path/to/gtfs.zip --clear
"""

import os
import sys
from datetime import datetime
from django.core.management.base import BaseCommand, CommandError
from django.contrib.gis.geos import Point
from django.db import transaction
from django.utils import timezone

try:
    import gtfs_kit as gk
    import pandas as pd
except ImportError:
    print("ERROR: gtfs-kit not installed. Run: pip install gtfs-kit pandas geopandas")
    sys.exit(1)

from transit.models import (
    TransitAgency,
    TransitStop,
    TransitRoute,
    TransitTrip,
    StopTime,
    ServiceCalendar,
    ServiceCalendarDate,
    RouteShape,
)


class Command(BaseCommand):
    help = "Import GTFS data from a zip file"

    # Statistics tracking
    stats = {
        "agencies": 0,
        "stops": 0,
        "routes": 0,
        "trips": 0,
        "stop_times": 0,
        "calendars": 0,
        "calendar_dates": 0,
        "shapes": 0,
    }

    def add_arguments(self, parser):
        parser.add_argument("gtfs_file", type=str, help="Path to GTFS zip file")
        parser.add_argument(
            "--clear",
            action="store_true",
            help="Clear existing transit data before import",
        )
        parser.add_argument(
            "--skip-shapes",
            action="store_true",
            help="Skip importing shapes (saves time)",
        )
        parser.add_argument(
            "--skip-calendar-dates",
            action="store_true",
            help="Skip importing calendar exceptions",
        )

    def handle(self, *args, **options):
        gtfs_path = options["gtfs_file"]

        # Validate file exists
        if not os.path.exists(gtfs_path):
            raise CommandError(f"File not found: {gtfs_path}")

        self.stdout.write(self.style.SUCCESS("=" * 70))
        self.stdout.write(self.style.SUCCESS("GTFS Import Starting"))
        self.stdout.write(self.style.SUCCESS("=" * 70))

        # Clear existing data if requested
        if options["clear"]:
            self.clear_data()

        # Load GTFS feed
        self.stdout.write("\n📦 Loading GTFS feed...")
        try:
            feed = gk.read_feed(gtfs_path, dist_units="km")
            self.stdout.write(self.style.SUCCESS("✓ Feed loaded successfully"))
        except Exception as e:
            raise CommandError(f"Failed to load GTFS feed: {e}")

        # Show feed statistics
        self.show_feed_stats(feed)

        # Import in dependency order
        self.stdout.write("\n" + "=" * 70)
        self.import_agencies(feed)
        self.import_stops(feed)
        self.import_routes(feed)
        self.import_calendar(feed)
        self.import_trips(feed)
        self.import_stop_times(feed)

        if not options["skip_calendar_dates"]:
            self.import_calendar_dates(feed)

        if not options["skip_shapes"]:
            self.import_shapes(feed)

        # Final summary
        self.show_summary()

    def clear_data(self):
        """Clear all transit data"""
        self.stdout.write("\n🗑️  Clearing existing transit data...")

        counts = {
            "Stop Times": StopTime.objects.count(),
            "Calendar Dates": ServiceCalendarDate.objects.count(),
            "Shapes": RouteShape.objects.count(),
            "Calendars": ServiceCalendar.objects.count(),
            "Trips": TransitTrip.objects.count(),
            "Routes": TransitRoute.objects.count(),
            "Stops": TransitStop.objects.count(),
            "Agencies": TransitAgency.objects.count(),
        }

        for name, count in counts.items():
            self.stdout.write(f"  {name}: {count:,}")

        # Delete in reverse dependency order
        StopTime.objects.all().delete()
        ServiceCalendarDate.objects.all().delete()
        RouteShape.objects.all().delete()
        ServiceCalendar.objects.all().delete()
        TransitTrip.objects.all().delete()
        TransitRoute.objects.all().delete()
        TransitStop.objects.all().delete()
        TransitAgency.objects.all().delete()

        self.stdout.write(self.style.SUCCESS("✓ Data cleared"))

    def show_feed_stats(self, feed):
        """Display statistics about the GTFS feed"""
        self.stdout.write("\n📊 Feed Statistics:")

        stats = []
        if hasattr(feed, "agency") and feed.agency is not None:
            stats.append(("Agencies", len(feed.agency)))
        if hasattr(feed, "stops") and feed.stops is not None:
            stats.append(("Stops", len(feed.stops)))
        if hasattr(feed, "routes") and feed.routes is not None:
            stats.append(("Routes", len(feed.routes)))
        if hasattr(feed, "trips") and feed.trips is not None:
            stats.append(("Trips", len(feed.trips)))
        if hasattr(feed, "stop_times") and feed.stop_times is not None:
            stats.append(("Stop Times", len(feed.stop_times)))
        if hasattr(feed, "calendar") and feed.calendar is not None:
            stats.append(("Calendars", len(feed.calendar)))
        if hasattr(feed, "calendar_dates") and feed.calendar_dates is not None:
            stats.append(("Calendar Dates", len(feed.calendar_dates)))
        if hasattr(feed, "shapes") and feed.shapes is not None:
            stats.append(("Shape Points", len(feed.shapes)))

        for name, count in stats:
            self.stdout.write(f"  {name}: {count:,}")

    def import_agencies(self, feed):
        """Import transit agencies"""
        self.stdout.write("\n🏢 Importing agencies...")

        if not hasattr(feed, "agency") or feed.agency is None:
            self.stdout.write(self.style.WARNING("  ⚠️  No agencies found"))
            return

        # Fill NaN values with defaults - only for columns that exist
        if "agency_url" in feed.agency.columns:
            feed.agency["agency_url"] = feed.agency["agency_url"].fillna("")
        if "agency_timezone" in feed.agency.columns:
            feed.agency["agency_timezone"] = feed.agency["agency_timezone"].fillna(
                "Europe/London"
            )
        if "agency_lang" in feed.agency.columns:
            feed.agency["agency_lang"] = feed.agency["agency_lang"].fillna("")
        if "agency_phone" in feed.agency.columns:
            feed.agency["agency_phone"] = feed.agency["agency_phone"].fillna("")
        if "agency_id" in feed.agency.columns:
            feed.agency["agency_id"] = feed.agency.apply(
                lambda row: row["agency_id"]
                if row["agency_id"] != "tkt_oid"
                else f"tkt_oid_{str(row['agency_name']).lower().replace(' ', '_')}",
                axis=1,
            )
            # Also update trips to use the new agency_id
            if hasattr(feed, "routes") and feed.routes is not None:
                agency_id_map = dict(
                    zip(
                        feed.agency["agency_id"].str.replace(
                            r"tkt_oid_.*", "tkt_oid", regex=True
                        ),
                        feed.agency["agency_id"],
                    )
                )
                feed.routes["agency_id"] = feed.routes["agency_id"].map(
                    lambda x: agency_id_map.get(x, x)
                )

        agencies = []
        for _, row in feed.agency.iterrows():
            agencies.append(
                TransitAgency(
                    agency_id=str(row["agency_id"]),
                    agency_name=str(row["agency_name"]),
                    agency_url=str(row.get("agency_url", "")),
                    agency_timezone=str(row.get("agency_timezone", "Europe/London")),
                    agency_lang=str(row.get("agency_lang", "")),
                    agency_phone=str(row.get("agency_phone", "")),
                )
            )

        with transaction.atomic():
            TransitAgency.objects.bulk_create(agencies, ignore_conflicts=True)

        self.stats["agencies"] = len(agencies)
        self.stdout.write(self.style.SUCCESS(f"  ✓ Imported {len(agencies)} agencies"))

    def import_stops(self, feed):
        """Import transit stops with type detection"""
        self.stdout.write("\n🚏 Importing stops...")

        if not hasattr(feed, "stops") or feed.stops is None:
            self.stdout.write(self.style.WARNING("  ⚠️  No stops found"))
            return

        # Fill NaN values with defaults - only for columns that exist
        if "location_type" in feed.stops.columns:
            feed.stops["location_type"] = feed.stops["location_type"].fillna(0)
        if "wheelchair_boarding" in feed.stops.columns:
            feed.stops["wheelchair_boarding"] = feed.stops[
                "wheelchair_boarding"
            ].fillna(0)
        if "stop_code" in feed.stops.columns:
            feed.stops["stop_code"] = feed.stops["stop_code"].fillna("")
        if "stop_desc" in feed.stops.columns:
            feed.stops["stop_desc"] = feed.stops["stop_desc"].fillna("")
        if "parent_station" in feed.stops.columns:
            feed.stops["parent_station"] = feed.stops["parent_station"].fillna("")
        if "stop_timezone" in feed.stops.columns:
            feed.stops["stop_timezone"] = feed.stops["stop_timezone"].fillna("")

        total = len(feed.stops)
        batch_size = 1000
        stops = []
        imported = 0

        for idx, row in feed.stops.iterrows():
            # Detect stop type from name
            name = str(row["stop_name"]).lower()
            if any(word in name for word in ["tram", "metrolink"]):
                stop_type = "tram"
            elif any(word in name for word in ["rail", "train", "station"]):
                stop_type = "train"
            else:
                stop_type = "bus"

            stops.append(
                TransitStop(
                    stop_id=str(row["stop_id"]),
                    stop_code=str(row.get("stop_code", "")),
                    stop_name=str(row["stop_name"]),
                    stop_desc=str(row.get("stop_desc", "")),
                    geom=Point(
                        float(row["stop_lon"]), float(row["stop_lat"]), srid=4326
                    ),
                    location_type=(
                        int(row.get("location_type", 0))
                        if pd.notna(row.get("location_type"))
                        else 0
                    ),
                    parent_station=str(row.get("parent_station", "")),
                    stop_timezone=str(row.get("stop_timezone", "")),
                    wheelchair_boarding=(
                        int(row.get("wheelchair_boarding", 0))
                        if pd.notna(row.get("wheelchair_boarding"))
                        else 0
                    ),
                    stop_type=stop_type,
                )
            )

            # Batch insert
            if len(stops) >= batch_size:
                with transaction.atomic():
                    TransitStop.objects.bulk_create(stops, ignore_conflicts=True)
                imported += len(stops)
                self.stdout.write(
                    f"  Progress: {imported:,}/{total:,} stops...", ending="\r"
                )
                stops = []

        # Insert remaining
        if stops:
            with transaction.atomic():
                TransitStop.objects.bulk_create(stops, ignore_conflicts=True)
            imported += len(stops)

        self.stats["stops"] = imported
        self.stdout.write(
            self.style.SUCCESS(f"  ✓ Imported {imported:,} stops" + " " * 20)
        )

        # Show breakdown by type
        for stop_type in ["bus", "tram", "train"]:
            count = TransitStop.objects.filter(stop_type=stop_type).count()
            self.stdout.write(f"    {stop_type.capitalize()}: {count:,}")

    def import_routes(self, feed):
        """Import transit routes"""
        self.stdout.write("\n🚌 Importing routes...")

        if not hasattr(feed, "routes") or feed.routes is None:
            self.stdout.write(self.style.WARNING("  ⚠️  No routes found"))
            return

        # Fill NaN values with defaults - only for columns that exist
        if "route_short_name" in feed.routes.columns:
            feed.routes["route_short_name"] = feed.routes["route_short_name"].fillna("")
        if "route_long_name" in feed.routes.columns:
            feed.routes["route_long_name"] = feed.routes["route_long_name"].fillna("")
        if "route_desc" in feed.routes.columns:
            feed.routes["route_desc"] = feed.routes["route_desc"].fillna("")
        if "route_url" in feed.routes.columns:
            feed.routes["route_url"] = feed.routes["route_url"].fillna("")
        if "route_color" in feed.routes.columns:
            feed.routes["route_color"] = feed.routes["route_color"].fillna("")
        if "route_text_color" in feed.routes.columns:
            feed.routes["route_text_color"] = feed.routes["route_text_color"].fillna("")

        routes = []
        for _, row in feed.routes.iterrows():
            routes.append(
                TransitRoute(
                    route_id=str(row["route_id"]),
                    agency_id=str(row["agency_id"]),
                    route_short_name=str(row.get("route_short_name", "")),
                    route_long_name=str(row.get("route_long_name", "")),
                    route_desc=str(row.get("route_desc", "")),
                    route_type=int(row["route_type"]),
                    route_url=str(row.get("route_url", "")),
                    route_color=str(row.get("route_color", "")),
                    route_text_color=str(row.get("route_text_color", "")),
                    route_sort_order=(
                        int(row["route_sort_order"])
                        if pd.notna(row.get("route_sort_order"))
                        else None
                    ),
                )
            )

        with transaction.atomic():
            TransitRoute.objects.bulk_create(routes, ignore_conflicts=True)

        self.stats["routes"] = len(routes)
        self.stdout.write(self.style.SUCCESS(f"  ✓ Imported {len(routes)} routes"))

        # Show breakdown by type
        bus_count = TransitRoute.objects.filter(route_type=3).count()
        tram_count = TransitRoute.objects.filter(route_type=0).count()
        train_count = TransitRoute.objects.filter(route_type=2).count()
        self.stdout.write(
            f"    Bus: {bus_count}, Tram: {tram_count}, Train: {train_count}"
        )

    def import_calendar(self, feed):
        """Import service calendars"""
        self.stdout.write("\n📅 Importing service calendars...")

        if not hasattr(feed, "calendar") or feed.calendar is None:
            self.stdout.write(self.style.WARNING("  ⚠️  No calendars found"))
            return

        calendars = []
        for _, row in feed.calendar.iterrows():
            calendars.append(
                ServiceCalendar(
                    service_id=str(row["service_id"]),
                    monday=bool(int(row["monday"])),
                    tuesday=bool(int(row["tuesday"])),
                    wednesday=bool(int(row["wednesday"])),
                    thursday=bool(int(row["thursday"])),
                    friday=bool(int(row["friday"])),
                    saturday=bool(int(row["saturday"])),
                    sunday=bool(int(row["sunday"])),
                    start_date=pd.to_datetime(str(row["start_date"])).date(),
                    end_date=pd.to_datetime(str(row["end_date"])).date(),
                )
            )

        with transaction.atomic():
            ServiceCalendar.objects.bulk_create(calendars, ignore_conflicts=True)

        self.stats["calendars"] = len(calendars)
        self.stdout.write(
            self.style.SUCCESS(f"  ✓ Imported {len(calendars)} service calendars")
        )

    def import_trips(self, feed):
        """Import trips in batches"""
        self.stdout.write("\n🚦 Importing trips...")

        if not hasattr(feed, "trips") or feed.trips is None:
            self.stdout.write(self.style.WARNING("  ⚠️  No trips found"))
            return

        # Fill NaN values with defaults - only for columns that exist
        if "trip_headsign" in feed.trips.columns:
            feed.trips["trip_headsign"] = feed.trips["trip_headsign"].fillna("")
        if "trip_short_name" in feed.trips.columns:
            feed.trips["trip_short_name"] = feed.trips["trip_short_name"].fillna("")
        if "direction_id" in feed.trips.columns:
            feed.trips["direction_id"] = feed.trips["direction_id"].fillna(0)
        if "block_id" in feed.trips.columns:
            feed.trips["block_id"] = feed.trips["block_id"].fillna("")
        if "shape_id" in feed.trips.columns:
            feed.trips["shape_id"] = feed.trips["shape_id"].fillna("")
        if "wheelchair_accessible" in feed.trips.columns:
            feed.trips["wheelchair_accessible"] = feed.trips[
                "wheelchair_accessible"
            ].fillna(0)
        if "bikes_allowed" in feed.trips.columns:
            feed.trips["bikes_allowed"] = feed.trips["bikes_allowed"].fillna(0)

        total = len(feed.trips)
        batch_size = 5000
        trips = []
        imported = 0

        for _, row in feed.trips.iterrows():
            trips.append(
                TransitTrip(
                    trip_id=str(row["trip_id"]),
                    route_id=str(row["route_id"]),
                    service_id=str(row["service_id"]),
                    trip_headsign=str(row.get("trip_headsign", "")),
                    trip_short_name=str(row.get("trip_short_name", "")),
                    direction_id=(
                        int(row.get("direction_id", 0))
                        if pd.notna(row.get("direction_id"))
                        else 0
                    ),
                    block_id=str(row.get("block_id", "")),
                    shape_id=str(row.get("shape_id", "")),
                    wheelchair_accessible=(
                        int(row.get("wheelchair_accessible", 0))
                        if pd.notna(row.get("wheelchair_accessible"))
                        else 0
                    ),
                    bikes_allowed=(
                        int(row.get("bikes_allowed", 0))
                        if pd.notna(row.get("bikes_allowed"))
                        else 0
                    ),
                )
            )

            # Batch insert
            if len(trips) >= batch_size:
                with transaction.atomic():
                    TransitTrip.objects.bulk_create(trips, ignore_conflicts=True)
                imported += len(trips)
                percent = (imported / total) * 100
                self.stdout.write(
                    f"  Progress: {imported:,}/{total:,} ({percent:.1f}%)...",
                    ending="\r",
                )
                trips = []

        # Insert remaining
        if trips:
            with transaction.atomic():
                TransitTrip.objects.bulk_create(trips, ignore_conflicts=True)
            imported += len(trips)

        self.stats["trips"] = imported
        self.stdout.write(
            self.style.SUCCESS(f"  ✓ Imported {imported:,} trips" + " " * 20)
        )

    def import_stop_times(self, feed):
        """Import stop times - LARGEST dataset"""
        self.stdout.write("\n⏰ Importing stop times (this will take a while)...")

        if not hasattr(feed, "stop_times") or feed.stop_times is None:
            self.stdout.write(self.style.WARNING("  ⚠️  No stop times found"))
            return

        # Fill NaN values with defaults - only for columns that exist
        if "stop_headsign" in feed.stop_times.columns:
            feed.stop_times["stop_headsign"] = feed.stop_times["stop_headsign"].fillna(
                ""
            )
        if "pickup_type" in feed.stop_times.columns:
            feed.stop_times["pickup_type"] = feed.stop_times["pickup_type"].fillna(0)
        if "drop_off_type" in feed.stop_times.columns:
            feed.stop_times["drop_off_type"] = feed.stop_times["drop_off_type"].fillna(
                0
            )
        if "timepoint" in feed.stop_times.columns:
            feed.stop_times["timepoint"] = feed.stop_times["timepoint"].fillna(1)

        total = len(feed.stop_times)
        batch_size = 10000
        stop_times = []
        imported = 0

        for _, row in feed.stop_times.iterrows():
            stop_times.append(
                StopTime(
                    trip_id=str(row["trip_id"]),
                    stop_id=str(row["stop_id"]),
                    arrival_time=self.parse_time(row["arrival_time"]),
                    departure_time=self.parse_time(row["departure_time"]),
                    stop_sequence=int(row["stop_sequence"]),
                    stop_headsign=str(row.get("stop_headsign", "")),
                    pickup_type=(
                        int(row.get("pickup_type", 0))
                        if pd.notna(row.get("pickup_type"))
                        else 0
                    ),
                    drop_off_type=(
                        int(row.get("drop_off_type", 0))
                        if pd.notna(row.get("drop_off_type"))
                        else 0
                    ),
                    shape_dist_traveled=(
                        float(row["shape_dist_traveled"])
                        if pd.notna(row.get("shape_dist_traveled"))
                        else None
                    ),
                    timepoint=(
                        int(row.get("timepoint", 1))
                        if pd.notna(row.get("timepoint"))
                        else 1
                    ),
                )
            )

            # Batch insert
            if len(stop_times) >= batch_size:
                with transaction.atomic():
                    StopTime.objects.bulk_create(stop_times, ignore_conflicts=True)
                imported += len(stop_times)
                percent = (imported / total) * 100
                self.stdout.write(
                    f"  Progress: {imported:,}/{total:,} ({percent:.1f}%)...",
                    ending="\r",
                )
                stop_times = []

        # Insert remaining
        if stop_times:
            with transaction.atomic():
                StopTime.objects.bulk_create(stop_times, ignore_conflicts=True)
            imported += len(stop_times)

        self.stats["stop_times"] = imported
        self.stdout.write(
            self.style.SUCCESS(f"  ✓ Imported {imported:,} stop times" + " " * 20)
        )

    def import_calendar_dates(self, feed):
        """Import calendar exceptions"""
        self.stdout.write("\n📆 Importing calendar exceptions...")

        if not hasattr(feed, "calendar_dates") or feed.calendar_dates is None:
            self.stdout.write(self.style.WARNING("  ⚠️  No calendar dates found"))
            return

        calendar_dates = []
        for _, row in feed.calendar_dates.iterrows():
            calendar_dates.append(
                ServiceCalendarDate(
                    service_id=str(row["service_id"]),
                    date=pd.to_datetime(str(row["date"])).date(),
                    exception_type=int(row["exception_type"]),
                )
            )

        with transaction.atomic():
            ServiceCalendarDate.objects.bulk_create(
                calendar_dates, ignore_conflicts=True
            )

        self.stats["calendar_dates"] = len(calendar_dates)
        self.stdout.write(
            self.style.SUCCESS(
                f"  ✓ Imported {len(calendar_dates)} calendar exceptions"
            )
        )

    def import_shapes(self, feed):
        """Import route shapes"""
        self.stdout.write("\n🗺️  Importing shapes...")

        if not hasattr(feed, "shapes") or feed.shapes is None:
            self.stdout.write(self.style.WARNING("  ⚠️  No shapes found"))
            return

        total = len(feed.shapes)
        batch_size = 10000
        shapes = []
        imported = 0

        for _, row in feed.shapes.iterrows():
            shapes.append(
                RouteShape(
                    shape_id=str(row["shape_id"]),
                    shape_pt_lat=float(row["shape_pt_lat"]),
                    shape_pt_lon=float(row["shape_pt_lon"]),
                    shape_pt_sequence=int(row["shape_pt_sequence"]),
                    shape_dist_traveled=(
                        float(row["shape_dist_traveled"])
                        if pd.notna(row.get("shape_dist_traveled"))
                        else None
                    ),
                )
            )

            # Batch insert
            if len(shapes) >= batch_size:
                with transaction.atomic():
                    RouteShape.objects.bulk_create(shapes, ignore_conflicts=True)
                imported += len(shapes)
                percent = (imported / total) * 100
                self.stdout.write(
                    f"  Progress: {imported:,}/{total:,} ({percent:.1f}%)...",
                    ending="\r",
                )
                shapes = []

        # Insert remaining
        if shapes:
            with transaction.atomic():
                RouteShape.objects.bulk_create(shapes, ignore_conflicts=True)
            imported += len(shapes)

        self.stats["shapes"] = imported
        self.stdout.write(
            self.style.SUCCESS(f"  ✓ Imported {imported:,} shape points" + " " * 20)
        )

    def parse_time(self, time_str):
        """Parse GTFS time string (handles 25:30:00 format for times after midnight)"""
        try:
            parts = str(time_str).split(":")
            hours = int(parts[0])
            minutes = int(parts[1])
            seconds = int(parts[2])

            # GTFS allows times like 25:30:00 for trips after midnight
            # Convert to valid time by wrapping
            if hours >= 24:
                hours = hours % 24

            return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
        except Exception as e:
            # Return midnight if parsing fails
            return "00:00:00"

    def show_summary(self):
        """Display import summary"""
        self.stdout.write("\n" + "=" * 70)
        self.stdout.write(self.style.SUCCESS("✅ GTFS Import Complete!"))
        self.stdout.write("=" * 70)

        self.stdout.write("\n📊 Import Summary:")
        for name, count in self.stats.items():
            if count > 0:
                self.stdout.write(f'  {name.replace("_", " ").title()}: {count:,}')

        self.stdout.write("\n" + "=" * 70)
