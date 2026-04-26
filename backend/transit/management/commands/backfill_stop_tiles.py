"""
Management command to backfill tile_id and region on existing TransitStop rows.

Usage:
    python manage.py backfill_stop_tiles
    python manage.py backfill_stop_tiles --batch-size 500
    python manage.py backfill_stop_tiles --dry-run
"""

from django.core.management.base import BaseCommand
from transit.models import TransitStop
from pois.models import compute_tile_id, compute_region


class Command(BaseCommand):
    help = "Backfill tile_id and region on TransitStop rows that are missing them."

    def add_arguments(self, parser):
        parser.add_argument(
            "--batch-size",
            type=int,
            default=1000,
            help="Number of rows to update per bulk_update call (default: 1000)",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Print how many rows would be updated without writing anything",
        )

    def handle(self, *args, **options):
        batch_size = options["batch_size"]
        dry_run = options["dry_run"]

        total = TransitStop.objects.filter(tile_id__isnull=True).count()

        if total == 0:
            self.stdout.write(
                "Nothing to do — all TransitStop rows already have tile_id."
            )
            return

        if dry_run:
            self.stdout.write(f"Dry run: {total} TransitStop rows would be updated.")
            return

        self.stdout.write(
            f"Backfilling {total} TransitStop rows in batches of {batch_size}…"
        )

        updated = 0
        # Process in batches using pk-based pagination to avoid queryset slice issues
        last_pk = 0

        while True:
            batch = list(
                TransitStop.objects.filter(
                    tile_id__isnull=True,
                    stop_id__gt=last_pk,
                ).order_by("stop_id")[:batch_size]
            )

            if not batch:
                break

            for stop in batch:
                if stop.geom:
                    lat, lon = stop.geom.y, stop.geom.x
                    stop.tile_id = compute_tile_id(lat, lon)
                    stop.region = compute_region(lat, lon)

            TransitStop.objects.bulk_update(batch, ["tile_id", "region"])
            updated += len(batch)
            last_pk = batch[-1].stop_id
            self.stdout.write(f"  … {updated}/{total} rows done")

        self.stdout.write(
            self.style.SUCCESS(
                f"Done — {updated} TransitStop rows updated with tile_id and region"
            )
        )
