"""
Django signals for POI auto-enrichment and tile assignment.

Signals fired:
  pre_save  → assign tile_id / region from geom (belt-and-braces; also
              done in POI.save() for direct saves)
  post_save → auto-enrich with Google Places if critical fields are missing
"""

import logging

from django.db.models.signals import pre_save, post_save
from django.dispatch import receiver
from django.conf import settings

from pois.models import POI, compute_tile_id, compute_region

logger = logging.getLogger(__name__)


@receiver(pre_save, sender=POI)
def assign_tile_fields(sender, instance, **kwargs):
    """
    Ensure tile_id and region are always set before the row is written.

    This fires even when save() is called with update_fields (e.g. from bulk
    operations that bypass our overridden save()), so it acts as a safety net.
    """
    if instance.geom and not instance.tile_id:
        instance.tile_id = compute_tile_id(instance.geom.y, instance.geom.x)
        instance.region = compute_region(instance.geom.y, instance.geom.x)


@receiver(post_save, sender=POI)
def auto_enrich_poi(sender, instance, created, **kwargs):
    """
    Auto-enrich newly created POIs with Google Places data if critical fields
    are missing (phone, opening hours, rating).
    """
    if not created:
        return

    if not getattr(settings, "GOOGLE_PLACES_API_KEY", None):
        return

    needs_enrichment = (
        not instance.phone or not instance.opening_hours_raw or instance.rating is None
    )

    if not needs_enrichment:
        return

    from pois.enrichment.google_places import enrich_poi_with_google

    try:
        logger.info(f"Auto-enriching new POI: {instance.name}")
        result = enrich_poi_with_google(instance, force=False)
        if result["success"] and result["fields_updated"]:
            logger.info(
                f"✓ Auto-enriched {instance.name}: "
                f"{', '.join(result['fields_updated'])}"
            )
    except Exception as e:
        logger.error(f"Auto-enrichment failed for {instance.name}: {e}")
