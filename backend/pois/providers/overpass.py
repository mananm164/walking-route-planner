# pois/providers/overpass.py
import os, time, random, requests
from typing import Iterable, Dict, Any, List, Tuple
from django.contrib.gis.geos import Polygon

# You can override with env var OVERPASS_URLS="https://overpass.kumi.systems/api/interpreter,https://overpass-api.de/api/interpreter"
DEFAULT_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.openstreetmap.ru/api/interpreter",
]
USER_AGENT = os.getenv("OVERPASS_UA", "route-app/0.1 (+contact: dev@example.com)")


def _endpoints() -> List[str]:
    urls = os.getenv("OVERPASS_URLS")
    if urls:
        return [u.strip() for u in urls.split(",") if u.strip()]
    return DEFAULT_URLS


def _bbox_to_swne(bbox: Polygon) -> Tuple[float, float, float, float]:
    minx, miny, maxx, maxy = bbox.extent
    # Overpass needs south,west,north,east
    return (miny, minx, maxy, maxx)


# Map your "cats" to OSM tags to query
CAT_TO_OSM = {
    "pub": [("amenity", "pub")],
    "cafe": [("amenity", "cafe")],
    "restaurant": [("amenity", "restaurant")],
    "bar": [("amenity", "bar")],
    "park": [("leisure", "park")],
}


def _build_query(bbox: Polygon, cats: Iterable[str]) -> str:
    s, w, n, e = _bbox_to_swne(bbox)
    clauses = []
    for c in cats or []:
        for k, v in CAT_TO_OSM.get(c, []):
            clauses.append(f'node["{k}"="{v}"]({s},{w},{n},{e});')
    if not clauses:
        # Fallback: any amenity if none mapped; keeps it limited to bbox
        clauses.append(f'node["amenity"]({s},{w},{n},{e});')
    inner = "\n".join(clauses)
    # center ensures we get lat/lon for ways/relations as well
    return f"[out:json][timeout:25];({inner});out center;"


def _tile(bbox: Polygon) -> List[Polygon]:
    minx, miny, maxx, maxy = bbox.extent
    dx = maxx - minx
    dy = maxy - miny
    # Only tile if the box is somewhat large (tweak thresholds as needed)
    if dx <= 0.08 and dy <= 0.05:
        return [bbox]
    mx = (minx + maxx) / 2.0
    my = (miny + maxy) / 2.0
    return [
        Polygon.from_bbox((minx, miny, mx, my)),
        Polygon.from_bbox((mx, miny, maxx, my)),
        Polygon.from_bbox((minx, my, mx, maxy)),
        Polygon.from_bbox((mx, my, maxx, maxy)),
    ]


def _post(url: str, query: str) -> requests.Response:
    return requests.post(
        url,
        data={"data": query},
        headers={"User-Agent": USER_AGENT},
        timeout=30,
    )


# FIXED: Changed function signature to accept separate coordinates
def fetch_bbox(
    min_lat: float, min_lon: float, max_lat: float, max_lon: float, cats: Iterable[str]
) -> Dict[str, Any]:
    """Fetch OSM POIs for bbox/cats via Overpass with endpoint fallback, retries, and tiling."""
    # Create Polygon from coordinates
    bbox = Polygon.from_bbox((min_lon, min_lat, max_lon, max_lat))

    tiles = _tile(bbox)
    seen_ids = set()
    all_elems: List[Dict[str, Any]] = []

    for tile in tiles:
        q = _build_query(tile, cats)
        last_err = None

        # A few attempts across multiple endpoints
        for attempt in range(3):
            for url in _endpoints():
                try:
                    r = _post(url, q)
                    r.raise_for_status()
                    data = r.json()
                    for el in data.get("elements", []):
                        # de-dup across tiles/endpoints
                        key = (el.get("type"), el.get("id"))
                        if key not in seen_ids:
                            seen_ids.add(key)
                            all_elems.append(el)
                    last_err = None
                    break  # got a good response on this endpoint
                except Exception as e:
                    last_err = e
            if last_err is None:
                break
            # small backoff + jitter
            time.sleep(0.6 + random.random() * 0.8)

        if last_err is not None:
            # bubble up so the caller can decide how to degrade
            raise last_err

    return {"elements": all_elems}


def normalize_elements(
    elements: List[Dict[str, Any]], cats: Iterable[str]
) -> List[Dict[str, Any]]:
    """Convert Overpass elements to your POI upsert schema."""
    out: List[Dict[str, Any]] = []
    cats_set = set(cats or [])

    for el in elements:
        t = el.get("type")
        oid = el.get("id")
        tags = el.get("tags") or {}

        lat = el.get("lat") or (el.get("center") or {}).get("lat")
        lon = el.get("lon") or (el.get("center") or {}).get("lon")
        if lat is None or lon is None:
            continue

        # Basic category mapping
        category = None
        if tags.get("amenity") in ("pub", "cafe", "restaurant", "bar"):
            category = tags["amenity"]
        elif tags.get("leisure") == "park":
            category = "park"
        if category is None:
            continue
        if cats_set and category not in cats_set:
            continue

        out.append(
            {
                "source": "osm",
                "source_id": f"{t}:{oid}",
                "name": tags.get("name") or "",
                "category": category,
                "address": tags.get("addr:street", "") or "",
                "rating": None,
                "rating_count": None,
                "opening_hours_raw": tags.get("opening_hours"),
                "phone": tags.get("phone") or tags.get("contact:phone"),
                "website": tags.get("website") or tags.get("contact:website"),
                "wikipedia": tags.get("wikipedia"),
                "description": tags.get("description"),
                "lat": float(lat),
                "lon": float(lon),
                "raw_json": el,
            }
        )

    return out
