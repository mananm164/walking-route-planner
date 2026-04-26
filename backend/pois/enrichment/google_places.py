"""
Google Places API Enrichment Module
Enriches POI data with phone, website, hours, ratings from Google Places API (New)

Documentation: https://developers.google.com/maps/documentation/places/web-service/place-details
"""

import logging
import requests
from django.conf import settings

logger = logging.getLogger(__name__)

# New Places API base URL
PLACES_API_BASE = "https://places.googleapis.com/v1"


def get_api_key():
    """Get Google Places API key from settings"""
    api_key = getattr(settings, "GOOGLE_PLACES_API_KEY", None)
    if not api_key:
        logger.warning("GOOGLE_PLACES_API_KEY not configured")
        return None
    return api_key


def search_nearby_place(lat, lon, name, category, radius=150):
    """
    Search for a place near coordinates using the new Places API.
    Tries increasing radii if no results found at default radius.

    Returns:
        str: place_id if found, None otherwise
    """
    api_key = get_api_key()
    if not api_key:
        return None

    url = f"{PLACES_API_BASE}/places:searchNearby"
    place_type = _category_to_google_type(category)
    name_lower = name.lower().strip()

    # Try with expanding radii before giving up
    for search_radius in [radius, 250, 500]:
        headers = {
            "Content-Type": "application/json",
            "X-Goog-Api-Key": api_key,
            "X-Goog-FieldMask": "places.id,places.displayName",
        }

        payload = {
            "includedTypes": [place_type],
            "maxResultCount": 10,
            "locationRestriction": {
                "circle": {
                    "center": {"latitude": lat, "longitude": lon},
                    "radius": search_radius,
                }
            },
        }

        try:
            response = requests.post(url, json=payload, headers=headers, timeout=10)
            response.raise_for_status()
            places = response.json().get("places", [])
        except requests.exceptions.RequestException as e:
            logger.error(f"Error searching for place: {e}")
            return None

        if not places:
            continue  # try wider radius

        # Score each candidate
        best_match = None
        best_score = -1

        for place in places:
            place_name = place.get("displayName", {}).get("text", "").lower().strip()
            score = 0

            # Exact match
            if name_lower == place_name:
                score = 100
            # One contains the other
            elif name_lower in place_name or place_name in name_lower:
                score = 80
            else:
                # Word overlap score
                name_words = set(name_lower.split())
                place_words = set(place_name.split())
                overlap = name_words & place_words
                # Ignore stopwords that cause false positives
                stopwords = {
                    "the",
                    "a",
                    "an",
                    "and",
                    "&",
                    "of",
                    "at",
                    "cafe",
                    "bar",
                    "coffee",
                }
                meaningful_overlap = overlap - stopwords
                if meaningful_overlap:
                    score = int(
                        60
                        * len(meaningful_overlap)
                        / max(len(name_words), len(place_words))
                    )

            if score > best_score:
                best_score = score
                best_match = place

        # Accept match if score is meaningful, otherwise fall back to nearest
        if best_score >= 60:
            place_id = best_match.get("id", "").replace("places/", "")
            return place_id
        elif best_score > 0:
            # Weak match — only accept at tight radius to avoid wrong place
            if search_radius <= 150:
                place_id = best_match.get("id", "").replace("places/", "")
                return place_id
        else:
            # No name overlap at all — only trust the nearest if radius is very tight
            if search_radius <= 150:
                return places[0].get("id", "").replace("places/", "")

    return None


def get_place_details(place_id):
    """
    Get detailed information about a place using the new Places API.

    Returns:
        dict: Place details or None
    """
    api_key = get_api_key()
    if not api_key:
        return None

    url = f"{PLACES_API_BASE}/places/{place_id}"

    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": (
            "displayName,formattedAddress,nationalPhoneNumber,"
            "internationalPhoneNumber,websiteUri,regularOpeningHours,"
            "rating,userRatingCount,googleMapsUri"
        ),
    }

    try:
        response = requests.get(url, headers=headers, timeout=10)
        response.raise_for_status()

        return response.json()

    except requests.exceptions.RequestException as e:
        logger.error(f"Error fetching place details: {e}")
        return None


def enrich_poi_with_google(poi, force=False):
    """
    Enrich a single POI with Google Places data.

    Args:
        poi: POI model instance
        force: If True, override existing data. If False, only fill missing fields.

    Returns:
        dict: Summary of what was enriched
    """
    api_key = get_api_key()
    if not api_key:
        return {"success": False, "error": "Google Places API not configured"}

    enriched = {
        "success": False,
        "fields_updated": [],
        "error": None,
    }

    try:
        # Step 1: Search for the place
        lat, lon = poi.geom.y, poi.geom.x

        place_id = search_nearby_place(lat, lon, poi.name, poi.category, radius=50)

        if not place_id:
            enriched["error"] = "No matching place found in Google Places"
            return enriched

        # Step 2: Get detailed information
        place_details = get_place_details(place_id)

        if not place_details:
            enriched["error"] = "Failed to fetch place details"
            return enriched

        # Step 3: Update POI fields (only if missing or force=True)

        # Phone
        if force or not poi.phone:
            phone = place_details.get("nationalPhoneNumber") or place_details.get(
                "internationalPhoneNumber"
            )
            if phone:
                poi.phone = phone
                enriched["fields_updated"].append("phone")

        # Website
        if force or not poi.website:
            website = place_details.get("websiteUri")
            if website:
                poi.website = website
                enriched["fields_updated"].append("website")

        # Opening hours
        if force or not poi.opening_hours_raw:
            opening_hours = place_details.get("regularOpeningHours", {})
            weekday_descriptions = opening_hours.get("weekdayDescriptions", [])
            if weekday_descriptions:
                # Convert list to string: ["Monday: 9:00 AM – 5:00 PM", ...]
                poi.opening_hours_raw = " | ".join(weekday_descriptions)
                enriched["fields_updated"].append("opening_hours")

        # Rating
        if force or poi.rating is None:
            rating = place_details.get("rating")
            if rating:
                poi.rating = float(rating)
                enriched["fields_updated"].append("rating")

        # Rating count
        if force or poi.rating_count is None:
            rating_count = place_details.get("userRatingCount")
            if rating_count:
                poi.rating_count = int(rating_count)
                enriched["fields_updated"].append("rating_count")

        # Google Maps URL (useful for linking)
        if force or not getattr(poi, "google_maps_url", None):
            maps_url = place_details.get("googleMapsUri")
            if maps_url and hasattr(poi, "google_maps_url"):
                poi.google_maps_url = maps_url
                enriched["fields_updated"].append("google_maps_url")

        # Save if anything was updated
        if enriched["fields_updated"]:
            # Only update the fields that were changed
            update_fields = [f for f in enriched["fields_updated"] if hasattr(poi, f)]
            if update_fields:
                poi.save(update_fields=update_fields)
                enriched["success"] = True
                logger.info(
                    f"✓ Enriched {poi.name} with: {', '.join(enriched['fields_updated'])}"
                )
        else:
            enriched["success"] = True
            enriched["error"] = "No new data to add"

    except Exception as e:
        enriched["error"] = f"Enrichment failed: {str(e)}"
        logger.error(f"Failed to enrich {poi.name}: {e}")

    return enriched


def _category_to_google_type(category):
    """
    Map our POI categories to Google Places types (New API).

    See: https://developers.google.com/maps/documentation/places/web-service/place-types
    """
    mapping = {
        "pub": "bar",
        "cafe": "cafe",
        "restaurant": "restaurant",
        "bar": "bar",
        "park": "park",
        "museum": "museum",
        "hotel": "lodging",
        "bakery": "bakery",
        "pharmacy": "pharmacy",
        "hospital": "hospital",
        "library": "library",
        "school": "school",
        "university": "university",
        "bank": "bank",
        "atm": "atm",
        "post_office": "post_office",
        "gym": "gym",
        "shopping_mall": "shopping_mall",
        "supermarket": "supermarket",
        "gas_station": "gas_station",
    }
    return mapping.get(category, "point_of_interest")


def should_enrich_poi(poi):
    """
    Determine if a POI needs enrichment based on missing critical fields.

    Returns:
        bool: True if POI should be enriched
    """
    critical_fields = [
        not poi.phone,
        not poi.opening_hours_raw,
        poi.rating is None,
    ]

    # Enrich if 2 or more critical fields are missing
    return sum(critical_fields) >= 2


def enrich_pois_batch(queryset, max_count=50, force=False):
    """
    Enrich multiple POIs in a batch.

    Args:
        queryset: QuerySet of POIs to enrich
        max_count: Maximum number to process (API quota management)
        force: Override existing data

    Returns:
        dict: Summary statistics
    """
    stats = {
        "total": 0,
        "success": 0,
        "failed": 0,
        "skipped": 0,
        "fields_updated": {},
    }

    api_key = get_api_key()
    if not api_key:
        logger.error("Cannot enrich: Google Places API not configured")
        return stats

    pois = queryset[:max_count]

    for poi in pois:
        stats["total"] += 1

        # Skip if already has sufficient data (unless force=True)
        if not force and not should_enrich_poi(poi):
            stats["skipped"] += 1
            continue

        result = enrich_poi_with_google(poi, force=force)

        if result["success"]:
            stats["success"] += 1

            # Track which fields were updated
            for field in result["fields_updated"]:
                stats["fields_updated"][field] = (
                    stats["fields_updated"].get(field, 0) + 1
                )
        else:
            stats["failed"] += 1
            logger.warning(f"Failed to enrich {poi.name}: {result.get('error')}")

    logger.info(f"Enrichment complete: {stats['success']}/{stats['total']} successful")
    return stats
