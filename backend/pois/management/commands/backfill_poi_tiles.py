"""
Management command: backfill_poi_tiles

Assigns tile_id and region to every POI row that currently has NULL values.
Run once after deploying the migration that adds these columns.

Usage:
    python manage.py backfill_poi_tiles
    python manage.py backfill_poi_tiles --batch-size 2000
    python manage.py backfill_poi_tiles --dry-run
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from pois.models import POI, compute_tile_id, compute_region


class Command(BaseCommand):
    help = "Backfill tile_id and region on existing POI rows that have NULL values"

    def add_arguments(self, parser):
        parser.add_argument(
            "--batch-size",
            type=int,
            default=1000,
            help="Number of rows to update per transaction (default: 1000)",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Count rows that need updating without writing anything",
        )
        parser.add_argument(
            "--all",
            action="store_true",
            help="Re-assign tile_id/region on ALL rows, not just NULLs",
        )

    def handle(self, *args, **options):
        batch_size = options["batch_size"]
        dry_run = options["dry_run"]
        update_all = options["all"]

        qs = (
            POI.objects.all()
            if update_all
            else POI.objects.filter(tile_id__isnull=True)
        )
        total = qs.count()

        if dry_run:
            self.stdout.write(
                self.style.WARNING(f"DRY RUN: {total} POI rows would be updated")
            )
            return

        if total == 0:
            self.stdout.write(
                self.style.SUCCESS("Nothing to do — all rows already have tile_id")
            )
            return

        self.stdout.write(f"Backfilling {total} rows in batches of {batch_size}…")
        updated = 0
        offset = 0

        while True:
            batch = list(qs.order_by("id")[offset : offset + batch_size])
            if not batch:
                break

            for poi in batch:
                if poi.geom:
                    poi.tile_id = compute_tile_id(poi.geom.y, poi.geom.x)
                    poi.region = compute_region(poi.geom.y, poi.geom.x)

            with transaction.atomic():
                POI.objects.bulk_update(batch, ["tile_id", "region"])

            updated += len(batch)
            offset += batch_size
            self.stdout.write(f"  … {updated}/{total} rows done", ending="\r")

        self.stdout.write("")  # newline after \r
        self.stdout.write(
            self.style.SUCCESS(f"Done — {updated} rows updated with tile_id and region")
        )
