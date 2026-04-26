"""
CSA Connection Cache
Caches the output of build_connections() for reuse across requests.
"""

import math
import time
import threading

from api.utils.transit_router import build_connections
from pois.models import TILE_SIZE_LAT, TILE_SIZE_LON

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

# Cached entries older than this are evicted on the next cache access.
CACHE_TTL_SECONDS = 7200  # 2 hours

# Time granularity for bucket keys: round departure time down to the
# nearest N minutes.  30 minutes gives a good hit rate for typical usage
# (users requesting routes within the same half-hour share a cache entry)
# while keeping each entry's time window small enough to be useful.
TIME_BUCKET_MINUTES = 30

# Maximum number of query-scoped entries to keep simultaneously.
# At ~5–20 MB per scoped array, 50 entries ≈ 250–1000 MB peak.
MAX_SCOPED_ENTRIES = 50

# ---------------------------------------------------------------------------
# Internal state
# ---------------------------------------------------------------------------

_CSA_CACHE = {}  # key → {'result': (...), 'ts': float}
_CSA_CACHE_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# Key helpers
# ---------------------------------------------------------------------------


def _time_bucket(t):
    """
    Round a datetime.time down to the nearest TIME_BUCKET_MINUTES boundary
    and return a compact string, e.g. '14:30'.
    """
    if t is None:
        return "all"
    bucketed_minute = (t.minute // TIME_BUCKET_MINUTES) * TIME_BUCKET_MINUTES
    return f"{t.hour:02d}:{bucketed_minute:02d}"


def _coord_to_tile_str(lat, lon):
    """
    Return the tile_id string for a coordinate using the same scheme as
    pois.models.compute_tile_id, giving ~5.5 km × 3.5 km spatial buckets.
    """
    if lat is None or lon is None:
        return "none"
    tile_lat = math.floor(lat / TILE_SIZE_LAT) * TILE_SIZE_LAT
    tile_lon = math.floor(lon / TILE_SIZE_LON) * TILE_SIZE_LON
    return f"{tile_lat:.2f}_{tile_lon:.2f}"


def _make_cache_key(
    target_date, depart_after, origin_lat, origin_lon, dest_lat, dest_lon
):
    """
    Build a cache key that encodes date, time bucket, and spatial bucket.

    Format: "<date>|<time_bucket>|<origin_tile>-><dest_tile>"

    Example: "2026-03-17|14:30|53.45_-2.25->53.40_-2.90"
    """
    date_str = target_date.strftime("%Y-%m-%d")
    time_bucket = _time_bucket(depart_after)
    origin_tile = _coord_to_tile_str(origin_lat, origin_lon)
    dest_tile = _coord_to_tile_str(dest_lat, dest_lon)
    return f"{date_str}|{time_bucket}|{origin_tile}->{dest_tile}"


# ---------------------------------------------------------------------------
# Eviction
# ---------------------------------------------------------------------------


def _evict_stale(cache, now):
    """Remove entries whose timestamp is older than CACHE_TTL_SECONDS."""
    stale = [k for k, v in cache.items() if now - v["ts"] > CACHE_TTL_SECONDS]
    for k in stale:
        del cache[k]
        print(f"[CSA CACHE] Evicted stale entry: {k}")


def _evict_to_limit(cache):
    """If cache exceeds MAX_SCOPED_ENTRIES, remove the oldest entries."""
    if len(cache) <= MAX_SCOPED_ENTRIES:
        return
    # Sort by timestamp ascending (oldest first) and remove excess
    sorted_keys = sorted(cache, key=lambda k: cache[k]["ts"])
    for k in sorted_keys[: len(cache) - MAX_SCOPED_ENTRIES]:
        del cache[k]
        print(f"[CSA CACHE] Evicted (capacity): {k}")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def get_or_build_csa_connections(
    target_date,
    depart_after=None,
    origin_lat=None,
    origin_lon=None,
    dest_lat=None,
    dest_lon=None,
):
    """
    Return (transit_connections, footpath_connections) for the given query,
    building and caching them if not already present.

    Args:
        target_date:  datetime.date
        depart_after: datetime.time — earliest departure (optional)
        origin_lat:   float — origin latitude for spatial scoping (optional)
        origin_lon:   float — origin longitude
        dest_lat:     float — destination latitude
        dest_lon:     float — destination longitude

    Returns:
        Tuple of (list[TransitConnection], list[FootpathConnection])
    """
    cache_key = _make_cache_key(
        target_date, depart_after, origin_lat, origin_lon, dest_lat, dest_lon
    )
    now = time.monotonic()

    with _CSA_CACHE_LOCK:
        # Evict stale entries on every access to keep memory bounded
        _evict_stale(_CSA_CACHE, now)

        if cache_key in _CSA_CACHE:
            print(f"[CSA CACHE HIT]  {cache_key}")
            return _CSA_CACHE[cache_key]["result"]

        print(f"[CSA CACHE MISS] {cache_key} — building...")

        result = build_connections(
            target_date=target_date,
            depart_after=depart_after,
            origin_lat=origin_lat,
            origin_lon=origin_lon,
            dest_lat=dest_lat,
            dest_lon=dest_lon,
        )

        _CSA_CACHE[cache_key] = {"result": result, "ts": now}

        # Enforce capacity limit after insertion
        _evict_to_limit(_CSA_CACHE)

        return result


def cache_stats():
    """Return a dict of current cache statistics for monitoring/debugging."""
    with _CSA_CACHE_LOCK:
        now = time.monotonic()
        return {
            "total_entries": len(_CSA_CACHE),
            "entries": [
                {
                    "key": k,
                    "age_s": round(now - v["ts"], 1),
                    "transit_connections": len(v["result"][0]),
                    "footpath_connections": len(v["result"][1]),
                }
                for k, v in _CSA_CACHE.items()
            ],
        }


def clear_cache():
    """Flush the entire CSA cache (useful for testing / management commands)."""
    with _CSA_CACHE_LOCK:
        _CSA_CACHE.clear()
    print("[CSA CACHE] Cleared")
