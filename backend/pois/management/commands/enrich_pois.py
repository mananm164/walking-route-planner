"""
Management command to enrich POIs with Google Places data.

Usage:
    python manage.py enrich_pois --count=100
    python manage.py enrich_pois --category=pub --force
    python manage.py enrich_pois --missing-only
"""

from django.core.management.base import BaseCommand, CommandError
from pois.models import POI
from pois.enrichment.google_places import enrich_pois_batch


class Command(BaseCommand):
    help = "Enrich POI data with Google Places information"

    def add_arguments(self, parser):
        parser.add_argument(
            "--count",
            type=int,
            default=50,
            help="Maximum number of POIs to enrich (default: 50)",
        )

        parser.add_argument(
            "--category",
            type=str,
            help="Only enrich POIs of specific category (e.g., pub, cafe)",
        )

        parser.add_argument(
            "--force",
            action="store_true",
            help="Force update even if data already exists",
        )

        parser.add_argument(
            "--missing-only",
            action="store_true",
            help="Only enrich POIs with missing critical fields",
        )

    def handle(self, *args, **options):
        count = options["count"]
        category = options["category"]
        force = options["force"]
        missing_only = options["missing_only"]

        # Build queryset
        qs = POI.objects.all()

        if category:
            qs = qs.filter(category__iexact=category)
            self.stdout.write(f"Filtering by category: {category}")

        if missing_only:
            # Only POIs missing phone OR opening hours OR rating
            from django.db.models import Q

            qs = qs.filter(
                Q(phone__isnull=True)
                | Q(phone="")
                | Q(opening_hours_raw__isnull=True)
                | Q(opening_hours_raw="")
                | Q(rating__isnull=True)
            )
            self.stdout.write(f"Filtering: missing critical fields only")

        # Sort by most recently fetched (enrich newest first)
        qs = qs.order_by("-fetched_at")

        total_available = qs.count()
        to_process = min(count, total_available)

        self.stdout.write(self.style.NOTICE(f"\n{'='*60}"))
        self.stdout.write(self.style.NOTICE(f"POI Enrichment with Google Places"))
        self.stdout.write(self.style.NOTICE(f"{'='*60}"))
        self.stdout.write(f"POIs available: {total_available}")
        self.stdout.write(f"Processing: {to_process}")
        self.stdout.write(f"Force update: {force}")
        self.stdout.write(self.style.NOTICE(f"{'='*60}\n"))

        if to_process == 0:
            self.stdout.write(self.style.WARNING("No POIs to process!"))
            return

        # Confirm if processing many
        if to_process > 100:
            confirm = input(
                f"⚠️  This will make {to_process} API calls. Continue? [y/N]: "
            )
            if confirm.lower() != "y":
                self.stdout.write(self.style.ERROR("Cancelled."))
                return

        # Run enrichment
        self.stdout.write("Starting enrichment...\n")

        stats = enrich_pois_batch(qs, max_count=to_process, force=force)

        # Print results
        self.stdout.write(f"\n{'='*60}")
        self.stdout.write(self.style.SUCCESS("Enrichment Complete!"))
        self.stdout.write(f"{'='*60}")
        self.stdout.write(f"Total processed: {stats['total']}")
        self.stdout.write(self.style.SUCCESS(f"✓ Successful: {stats['success']}"))
        self.stdout.write(self.style.ERROR(f"✗ Failed: {stats['failed']}"))
        self.stdout.write(f"⊘ Skipped: {stats['skipped']}")

        if stats["fields_updated"]:
            self.stdout.write(f"\nFields updated:")
            for field, count in sorted(stats["fields_updated"].items()):
                self.stdout.write(f"  • {field}: {count} POIs")

        self.stdout.write(f"{'='*60}\n")

        # API quota warning
        if stats["total"] > 0:
            self.stdout.write(
                self.style.WARNING(
                    f"⚠️  Google Places API calls used: ~{stats['total'] * 2} "
                    f"(search + details)"
                )
            )
            self.stdout.write("Free tier: 0-100,000 calls/month ($200 credit)\n")
