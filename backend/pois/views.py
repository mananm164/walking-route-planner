import json
import logging
from datetime import timedelta

from django.conf import settings
from .cache import (
    generate_viewport_key,
    generate_corridor_key,
    get_cached_geojson,
    set_cached_geojson,
)
from .utils.geometry import (
    segment_linestring,
    merge_poi_features,
    calculate_linestring_length_m,
)
from django.http import JsonResponse, HttpResponseBadRequest
from django.utils import timezone
from django.views.decorators.http import require_GET
from django.db import transaction, connection

from django.contrib.gis.geos import Point, LineString, Polygon
from django.contrib.gis.measure import D

from django.contrib.gis.db.models.functions import Distance
from django.db.models import F

from .models import POI, tiles_for_radius, compute_tile_id
from .providers.overpass import fetch_bbox, normalize_elements

from django.views.decorators.csrf import csrf_exempt
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny


logger = logging.getLogger(__name__)


def _geojson_feature(poi: POI, extra_props=None):
    from .opening_hours import compute_open_status

    props = {
        "id": poi.id,
        "name": poi.name,
        "category": poi.category,
        "address": poi.address,
        "rating": poi.rating,
        "rating_count": poi.rating_count,
        "phone": poi.phone,
        "website": poi.website,
        "wikipedia": poi.wikipedia,
        "description": poi.description,
        "opening_hours_raw": poi.opening_hours_raw,
    }

    if poi.opening_hours_raw:
        open_status = compute_open_status(poi.opening_hours_raw)
        props["open_now"] = open_status.get("open_now")
        props["next_change_iso"] = open_status.get("next_change_iso")
    else:
        props["open_now"] = None
        props["next_change_iso"] = None

    if extra_props:
        props.update(extra_props)

    return {
        "type": "Feature",
        "geometry": {
            "type": "Point",
            "coordinates": [poi.geom.x, poi.geom.y],
        },
        "properties": props,
    }


def _bbox_from_point_radius(lat: float, lon: float, radius_m: float):
    import math

    dlat = radius_m / 111_320.0
    dlon = radius_m / (111_320.0 * math.cos(math.radians(lat)) or 1e-6)
    return (lat - dlat, lon - dlon, lat + dlat, lon + dlon)


def _bbox_from_linestring(ls: LineString, pad_m: float):
    minx, miny, maxx, maxy = ls.extent
    import math

    mid_lat = (miny + maxy) / 2.0
    dlat = pad_m / 111_320.0
    dlon = pad_m / (111_320.0 * math.cos(math.radians(mid_lat)) or 1e-6)
    return (miny - dlat, minx - dlon, maxy + dlat, maxx + dlon)


def _upsert_pois(normalized: list):
    """
    Upsert normalized provider results into the POI cache.
    tile_id and region are assigned automatically via POI.save().
    """
    fresh_days = getattr(settings, "POI_CACHE_TTL_DAYS", 14)
    fresh_until = timezone.now() + timedelta(days=fresh_days)
    created, updated = 0, 0

    with transaction.atomic():
        for r in normalized:
            obj, was_created = POI.objects.get_or_create(
                source=r["source"],
                source_id=r["source_id"],
                defaults=dict(
                    name=r["name"],
                    category=r["category"],
                    address=r["address"],
                    rating=r["rating"],
                    rating_count=r["rating_count"],
                    opening_hours_raw=r["opening_hours_raw"],
                    geom=Point(r["lon"], r["lat"], srid=4326),
                    fresh_until=fresh_until,
                    raw_json=r["raw_json"],
                ),
            )
            if was_created:
                created += 1
            else:
                obj.name = r["name"] or obj.name
                obj.category = r["category"]
                obj.address = r["address"] or obj.address
                obj.rating = r["rating"]
                obj.rating_count = r["rating_count"]
                obj.opening_hours_raw = r["opening_hours_raw"] or obj.opening_hours_raw
                obj.geom = Point(r["lon"], r["lat"], srid=4326)
                obj.fresh_until = fresh_until
                obj.raw_json = r["raw_json"]
                # tile_id / region auto-assigned by POI.save()
                obj.save(
                    update_fields=[
                        "name",
                        "category",
                        "address",
                        "rating",
                        "rating_count",
                        "opening_hours_raw",
                        "geom",
                        "fresh_until",
                        "raw_json",
                        "tile_id",
                        "region",
                    ]
                )
                updated += 1
    return created, updated


def _ensure_bbox_cached(min_lat, min_lon, max_lat, max_lon, cats):
    bbox_poly = Polygon.from_bbox((min_lon, min_lat, max_lon, max_lat))
    bbox_poly.srid = 4326

    fresh_exists = POI.objects.filter(
        category__in=cats,
        fresh_until__gte=timezone.now(),
        geom__intersects=bbox_poly,
    ).exists()
    if fresh_exists:
        return

    last_err = None
    for attempt in range(2):
        try:
            res = fetch_bbox(min_lat, min_lon, max_lat, max_lon, cats)
            elements = res.get("elements", []) if isinstance(res, dict) else res
            if not elements:
                logger.info(
                    "[pois] Overpass returned no elements for bbox; cats=%s", cats
                )
                return
            normalized = normalize_elements(elements, cats)
            created, updated = _upsert_pois(normalized)
            print(f"[pois] upserted created={created}, updated={updated} (cats={cats})")
            return
        except Exception as e:
            last_err = e
            print(f"[pois] fetch/upsert attempt failed: {e}")

    print(f"[pois] fetch/upsert failed for bbox after retries: {last_err}")




@require_GET
def near(request):
    """
    GET /pois/near?lat=..&lon=..&radius_m=800&cats=pub,cafe&limit=20

    Query plan:
      1. tile_id = ANY(tiles)  →  cheap B-tree scan, eliminates distant rows
      2. category IN cats      →  composite index with tile_id
      3. fresh_until >= NOW()  →  covered by composite index
      4. ST_DWithin            →  precise geography check on small candidate set
      5. ORDER BY distance     →  annotated Distance()
    """
    try:
        lat = float(request.GET.get("lat"))
        lon = float(request.GET.get("lon"))
    except (TypeError, ValueError):
        return HttpResponseBadRequest("lat/lon are required floats")

    try:
        radius_m = float(request.GET.get("radius_m", 800))
        radius_m = max(50, min(radius_m, 3000))
    except ValueError:
        return HttpResponseBadRequest("radius_m invalid")

    limit = int(request.GET.get("limit", 30))
    cats = [
        c.strip()
        for c in (request.GET.get("cats") or "pub,cafe").split(",")
        if c.strip()
    ]

    # --- CACHE LOOKUP ---
    cache_key = generate_viewport_key(lat, lon, radius_m, cats)
    cached_result = get_cached_geojson(cache_key)
    if cached_result is not None:
        logger.debug(f"[pois/near] Cache HIT: {cache_key}")
        return JsonResponse(cached_result)
    logger.debug(f"[pois/near] Cache MISS: {cache_key}")

    # Warm Overpass cache
    min_lat, min_lon, max_lat, max_lon = _bbox_from_point_radius(
        lat, lon, radius_m * 1.6
    )
    _ensure_bbox_cached(min_lat, min_lon, max_lat, max_lon, cats)

    tiles = tiles_for_radius(lat, lon, radius_m)
    p = Point(lon, lat, srid=4326)

    qs = (
        POI.objects.filter(
            tile_id__in=tiles,  # B-tree pre-filter (fast)
            category__in=cats,
            fresh_until__gte=timezone.now(),
        )
        .annotate(distance_m=Distance("geom", p))
        .filter(geom__distance_lte=(p, D(m=radius_m)))  # precise geography check
        .order_by("distance_m")[:limit]
    )

    features = [_geojson_feature(poi) for poi in qs]
    result = {"type": "FeatureCollection", "features": features}

    cache_timeout = getattr(settings, "POI_CACHE_TTL_SECONDS", 3600)
    set_cached_geojson(cache_key, result, timeout=cache_timeout)

    return JsonResponse(result)


@api_view(["POST"])
@permission_classes([AllowAny])
@csrf_exempt
def along_route(request):
    """
    POST /pois/along-route
    Body: { "line": GeoJSON LineString, "buffer_m": 150, "cats": [...], "max_per_km": 30 }
    """
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except json.JSONDecodeError:
        return HttpResponseBadRequest("Invalid JSON")

    line = payload.get("line")
    if not line or line.get("type") != "LineString":
        return HttpResponseBadRequest("line must be a GeoJSON LineString")
    coords = line.get("coordinates") or []
    if len(coords) < 2:
        return HttpResponseBadRequest("LineString needs >= 2 coordinates")

    try:
        buffer_m = float(payload.get("buffer_m", 150))
        buffer_m = max(50, min(buffer_m, 500))
    except (TypeError, ValueError):
        return HttpResponseBadRequest("buffer_m invalid")

    cats = payload.get("cats") or ["pub", "cafe"]
    cats = [c for c in cats if isinstance(c, str)]
    max_per_km = int(payload.get("max_per_km", 30))

    cache_key = generate_corridor_key(coords, buffer_m, cats)
    cached_result = get_cached_geojson(cache_key)
    if cached_result is not None:
        logger.debug(f"[pois/along-route] Cache HIT: {cache_key}")
        return JsonResponse(cached_result)
    logger.debug(f"[pois/along-route] Cache MISS: {cache_key}")

    try:
        ls = LineString(coords, srid=4326)
    except Exception:
        return HttpResponseBadRequest("Invalid coordinates in line")

    route_length_m = calculate_linestring_length_m(ls)
    SEGMENT_THRESHOLD_M = 2000

    if route_length_m > SEGMENT_THRESHOLD_M:
        logger.info(f"[pois/along-route] Segmenting long route: {route_length_m:.0f}m")
        result = _query_segmented_route(ls, buffer_m, cats, max_per_km)
    else:
        logger.debug(
            f"[pois/along-route] Short route: {route_length_m:.0f}m, no segmentation"
        )
        result = _query_single_route(ls, buffer_m, cats, max_per_km)

    cache_timeout = getattr(settings, "POI_CORRIDOR_CACHE_TTL_SECONDS", 1800)
    set_cached_geojson(cache_key, result, timeout=cache_timeout)

    return JsonResponse(result)


def _query_single_route(
    ls: LineString, buffer_m: float, cats: list, max_per_km: int
) -> dict:
    """
    Query POIs along a single route segment.

    Uses tile_id pre-filtering in raw SQL: the WHERE tile_id = ANY(%s) clause
    is evaluated first (B-tree), cutting the rows that need a geography check
    from the full table down to just the tiles the route passes through.
    """
    min_lat, min_lon, max_lat, max_lon = _bbox_from_linestring(
        ls, pad_m=max(250, buffer_m * 2)
    )
    _ensure_bbox_cached(min_lat, min_lon, max_lat, max_lon, cats)

    # Build tile set covering the route bbox + buffer
    import math

    mid_lat = (min_lat + max_lat) / 2.0
    centre_lon = (min_lon + max_lon) / 2.0
    bbox_radius_m = (
        max(
            (max_lat - min_lat) * 111_320.0 / 2.0,
            (max_lon - min_lon) * 111_320.0 * math.cos(math.radians(mid_lat)) / 2.0,
        )
        + buffer_m
    )
    tiles = tiles_for_radius(mid_lat, centre_lon, bbox_radius_m)

    wkt = ls.wkt
    with connection.cursor() as cur:
        cur.execute(
            """
            SELECT id,
                   ST_Distance(geom::geography, ST_GeogFromText(%s)) AS dist_m,
                   ST_LineLocatePoint(ST_GeomFromText(%s, 4326), geom::geometry) AS frac
            FROM pois_poi
            WHERE tile_id = ANY(%s)
              AND category = ANY(%s)
              AND fresh_until >= NOW()
              AND ST_DWithin(geom::geography, ST_GeogFromText(%s), %s)
            ORDER BY dist_m ASC
            LIMIT 500
            """,
            [wkt, wkt, tiles, cats, wkt, buffer_m],
        )
        rows = cur.fetchall()

    poi_ids = [r[0] for r in rows]
    dist_by_id = {r[0]: float(r[1]) for r in rows}
    frac_by_id = {r[0]: float(r[2]) for r in rows}

    qs = POI.objects.filter(id__in=poi_ids)
    cap = max(5, min(200, int(max_per_km)))

    features = []
    for poi in qs[:cap]:
        features.append(
            _geojson_feature(
                poi,
                extra_props={
                    "distance_to_route_m": round(dist_by_id.get(poi.id, 0.0), 2),
                    "m_fraction": frac_by_id.get(poi.id, 0.0),
                },
            )
        )

    return {"type": "FeatureCollection", "features": features}


def _query_segmented_route(
    ls: LineString, buffer_m: float, cats: list, max_per_km: int
) -> dict:
    """Query POIs along a long route by segmenting it into smaller chunks."""
    segments = segment_linestring(ls, segment_length_m=500, overlap_m=50)
    logger.info(f"[pois/along-route] Split into {len(segments)} segments")

    all_feature_lists = []
    for i, segment in enumerate(segments):
        logger.debug(f"[pois/along-route] Querying segment {i+1}/{len(segments)}")
        segment_result = _query_single_route(segment, buffer_m, cats, max_per_km)
        all_feature_lists.append(segment_result.get("features", []))

    merged_features = merge_poi_features(all_feature_lists)
    cap = max(5, min(200, int(max_per_km)))
    merged_features = merged_features[:cap]

    logger.info(f"[pois/along-route] Merged to {len(merged_features)} unique POIs")
    return {"type": "FeatureCollection", "features": merged_features}
