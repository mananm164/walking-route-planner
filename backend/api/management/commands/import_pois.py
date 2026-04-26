"""
Import POIs from OpenStreetMap using Overpass API.
Writes to pois.models.POI (the table used by route enrichment).

Supports all major OSM tag types (amenity=, leisure=, tourism=, shop=).
"""

from django.core.management.base import BaseCommand
from django.contrib.gis.geos import Point
from django.db import transaction
from django.utils import timezone
from pois.models import POI
from api.utils.regions import REGIONS, detect_region
from datetime import timedelta
import requests
import time


# OSM tag mapping: category -> list of (tag_key, tag_value) tuples
CATEGORY_MAPPING = {
    "cafe": [("amenity", "cafe")],
    "restaurant": [("amenity", "restaurant"), ("amenity", "fast_food")],
    "bar": [("amenity", "bar")],
    "pub": [("amenity", "pub")],
    "park": [("leisure", "park")],
    "museum": [("tourism", "museum"), ("amenity", "museum")],
    "library": [("amenity", "library")],
    "gym": [("leisure", "fitness_centre"), ("amenity", "gym")],
    "supermarket": [("shop", "supermarket"), ("shop", "convenience")],
    "viewpoint": [("tourism", "viewpoint")],
    "playground": [("leisure", "playground")],
    "hotel": [("tourism", "hotel"), ("tourism", "guest_house")],
    "cinema": [("amenity", "cinema")],
    "theatre": [("amenity", "theatre")],
    "gallery": [("tourism", "gallery"), ("amenity", "arts_centre")],
}


class Command(BaseCommand):
    help = "Import POIs from OpenStreetMap into pois.models.POI"

    def add_arguments(self, parser):
        parser.add_argument(
            "--bbox",
            type=str,
            default="-2.35,53.40,-2.15,53.55",
            help="Bounding box: min_lon,min_lat,max_lon,max_lat",
        )
        parser.add_argument(
            "--region",
            type=str,
            choices=list(REGIONS.keys()) + ["custom"],
            default="custom",
            help="Use predefined region bbox or custom",
        )
        parser.add_argument(
            "--categories",
            type=str,
            nargs="+",
            default=["cafe", "restaurant", "bar", "pub", "park", "museum", "library"],
            help="POI categories. Available: " + ", ".join(CATEGORY_MAPPING.keys()),
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=2000,
            help="Max POIs per OSM tag query (default: 2000)",
        )
        parser.add_argument(
            "--sleep",
            type=float,
            default=3.0,
            help="Seconds between Overpass requests (default: 3)",
        )
        parser.add_argument(
            "--update",
            action="store_true",
            default=False,
            help="Update existing POIs with tags/opening hours instead of skipping duplicates",
        )

    def handle(self, *args, **options):
        region = options["region"]
        bbox_str = options["bbox"]
        categories_to_import = options["categories"]
        limit = options["limit"]
        sleep_secs = options["sleep"]
        update_existing = options["update"]

        if region != "custom":
            bbox = REGIONS[region]["bbox"]
            bbox_str = f"{bbox[0]},{bbox[1]},{bbox[2]},{bbox[3]}"
            self.stdout.write(f"Using region: {REGIONS[region]['name']}")

        try:
            min_lon, min_lat, max_lon, max_lat = map(float, bbox_str.split(","))
        except Exception as e:
            self.stdout.write(self.style.ERROR(f"Invalid bbox: {e}"))
            return

        bbox_query = f"({min_lat},{min_lon},{max_lat},{max_lon})"

        self.stdout.write(self.style.SUCCESS("=" * 60))
        self.stdout.write(self.style.SUCCESS("POI Import — OpenStreetMap via Overpass"))
        self.stdout.write(self.style.SUCCESS("=" * 60))
        self.stdout.write(f"Bbox:       {bbox_query}")
        self.stdout.write(f'Categories: {", ".join(categories_to_import)}')
        self.stdout.write(f"Limit:      {limit} per OSM tag query")
        self.stdout.write(f"Sleep:      {sleep_secs}s between requests")
        self.stdout.write(f"DB before:  {POI.objects.count()} POIs")
        self.stdout.write("")

        total_created = 0
        total_skipped = 0

        for kind in categories_to_import:
            tag_pairs = CATEGORY_MAPPING.get(kind, [("amenity", kind)])
            self.stdout.write("")
            self.stdout.write(
                self.style.NOTICE(
                    f"[{kind.upper()}] {len(tag_pairs)} query(s): "
                    + ", ".join(f"{k}={v}" for k, v in tag_pairs)
                )
            )

            for tag_key, tag_value in tag_pairs:
                created, skipped = self._import_tag(
                    tag_key,
                    tag_value,
                    kind,
                    bbox_query,
                    limit,
                    region,
                    update_existing=update_existing,
                )
                total_created += created
                total_skipped += skipped
                time.sleep(sleep_secs)

        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("=" * 60))
        self.stdout.write(
            self.style.SUCCESS(
                f"Done: {total_created} created, {total_skipped} skipped"
            )
        )
        self.stdout.write(f"DB after:   {POI.objects.count()} POIs")
        self.stdout.write(self.style.SUCCESS("=" * 60))

    def _import_tag(
        self, tag_key, tag_value, kind, bbox_query, limit, region, update_existing=False
    ):
        overpass_query = f"""
        [out:json][timeout:60];
        (
          node["{tag_key}"="{tag_value}"]{bbox_query};
          way["{tag_key}"="{tag_value}"]{bbox_query};
        );
        out center {limit};
        """

        self.stdout.write(f"  Fetching {tag_key}={tag_value}...", ending=" ")
        self.stdout.flush()

        try:
            response = requests.post(
                "http://overpass-api.de/api/interpreter",
                data={"data": overpass_query},
                timeout=60,
            )
            response.raise_for_status()
            data = response.json()
        except requests.exceptions.Timeout:
            self.stdout.write(self.style.WARNING("TIMEOUT"))
            return 0, 0
        except requests.exceptions.HTTPError as e:
            status = e.response.status_code if e.response else "?"
            msgs = {
                429: "RATE LIMITED (429) — increase --sleep",
                504: "GATEWAY TIMEOUT (504)",
            }
            self.stdout.write(
                self.style.WARNING(msgs.get(status, f"HTTP {status}: {e}"))
            )
            return 0, 0
        except Exception as e:
            self.stdout.write(self.style.WARNING(f"ERROR: {e}"))
            return 0, 0

        elements = data.get("elements", [])
        if not elements:
            self.stdout.write(self.style.WARNING("0 results"))
            return 0, 0

        self.stdout.write(f"{len(elements)} results — saving...")
        created = 0
        skipped = 0
        expiry = timezone.now() + timedelta(days=365)

        with transaction.atomic():
            for i, element in enumerate(elements, 1):
                if i % 100 == 0 or i == len(elements):
                    self.stdout.write(
                        f"    {i}/{len(elements)} — created: {created}  skipped: {skipped}"
                    )

                if element["type"] == "node":
                    lat, lon = element["lat"], element["lon"]
                elif "center" in element:
                    lat, lon = element["center"]["lat"], element["center"]["lon"]
                else:
                    skipped += 1
                    continue

                tags = element.get("tags", {})
                name = tags.get("name") or f"Unnamed {tag_value}"
                point = Point(lon, lat, srid=4326)

                source_id = str(element.get("id", ""))
                tags = element.get("tags", {})
                opening_hours_raw = tags.get("opening_hours", "")

                # Update mode: refresh tags/opening hours on existing POIs
                if update_existing and source_id:
                    existing = POI.objects.filter(
                        source="osm", source_id=source_id
                    ).first()
                    if existing:
                        existing.raw_json = tags
                        existing.opening_hours_raw = opening_hours_raw
                        existing.fresh_until = expiry
                        existing.save(
                            update_fields=[
                                "raw_json",
                                "opening_hours_raw",
                                "fresh_until",
                            ]
                        )
                        skipped += 1  # count as skipped (not newly created)
                        continue

                # Skip if this OSM ID already exists (unique constraint on source+source_id)
                if (
                    source_id
                    and POI.objects.filter(source="osm", source_id=source_id).exists()
                ):
                    skipped += 1
                    continue

                # Skip if same name+category within ~10m
                if POI.objects.filter(
                    name=name, category=kind, geom__dwithin=(point, 0.0001)
                ).exists():
                    skipped += 1
                    continue

                poi_region = detect_region(lat, lon) if region == "custom" else region
                POI.objects.create(
                    name=name,
                    category=kind,
                    geom=point,
                    region=poi_region,
                    source="osm",
                    source_id=source_id,
                    raw_json=tags,
                    opening_hours_raw=opening_hours_raw,
                    fresh_until=expiry,
                )
                created += 1

        if update_existing:
            self.stdout.write(
                self.style.SUCCESS(
                    f"  + {tag_key}={tag_value}: {created} new, {skipped} updated/skipped"
                )
            )
        else:
            self.stdout.write(
                self.style.SUCCESS(
                    f"  + {tag_key}={tag_value}: {created} created, {skipped} skipped"
                )
            )
        return created, skipped
