"""
Cache key generation and utilities for POI queries.
"""

import hashlib
import json
from django.core.cache import cache


def generate_viewport_key(lat, lon, radius_m, cats):
    """
    Generate cache key for viewport POI queries.

    Strategy: Round coordinates to ~50m precision to increase cache hits
    for similar viewport positions.
    """
    # Round to 3 decimal places (~111m precision)
    lat_rounded = round(lat, 3)
    lon_rounded = round(lon, 3)

    # Round radius to nearest 50m
    radius_rounded = round(radius_m / 50) * 50

    # Sort categories for consistency
    cats_sorted = sorted(cats)

    key_data = {
        "lat": lat_rounded,
        "lon": lon_rounded,
        "radius": radius_rounded,
        "cats": cats_sorted,
    }

    key_string = json.dumps(key_data, sort_keys=True)
    key_hash = hashlib.md5(key_string.encode()).hexdigest()

    return f"poi:viewport:{key_hash}"


def generate_corridor_key(coordinates, buffer_m, cats):
    """
    Generate cache key for corridor (along-route) POI queries.

    Strategy: Hash the route coordinates + buffer + categories.
    Simplify coordinates to ~10m precision.
    """
    # Simplify coordinates to 4 decimal places (~11m precision)
    simplified_coords = [[round(lon, 4), round(lat, 4)] for lon, lat in coordinates]

    # Round buffer to nearest 10m
    buffer_rounded = round(buffer_m / 10) * 10

    # Sort categories
    cats_sorted = sorted(cats)

    key_data = {
        "coords": simplified_coords,
        "buffer": buffer_rounded,
        "cats": cats_sorted,
    }

    key_string = json.dumps(key_data, sort_keys=True)
    key_hash = hashlib.md5(key_string.encode()).hexdigest()

    return f"poi:corridor:{key_hash}"


def get_cached_geojson(cache_key):
    """Retrieve cached GeoJSON FeatureCollection."""
    return cache.get(cache_key)


def set_cached_geojson(cache_key, geojson_data, timeout=None):
    """Store GeoJSON FeatureCollection in cache."""
    cache.set(cache_key, geojson_data, timeout)
