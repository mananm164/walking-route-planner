import os, requests
from django.core.cache import cache

MAPBOX_TOKEN = os.getenv("MAPBOX_TOKEN")  # optional

UA = {"User-Agent": "TakeMeForAWalk/1.0 (contact@example.com)"}


def _cached(key, ttl, fetch):
    v = cache.get(key)
    if v is not None:
        return v
    v = fetch()
    if v is not None:
        cache.set(key, v, ttl)
    return v


def forward_suggest(
    q: str,
    proximity: str | None = None,
    limit: int = 6,
    types: str = "address,poi,place,locality,neighborhood",
):
    q = (q or "").strip()
    if not q:
        return []
    key = f"geo:fwd:{q}:{proximity}:{limit}:{types}"

    def fetch():
        if MAPBOX_TOKEN:
            url = f"https://api.mapbox.com/geocoding/v5/mapbox.places/{requests.utils.quote(q)}.json"
            params = {
                "access_token": MAPBOX_TOKEN,
                "autocomplete": "true",
                "limit": limit,
                "language": "en",
            }
            if proximity:
                params["proximity"] = proximity  # "lng,lat"
            if types:
                params["types"] = types
            r = requests.get(url, params=params, timeout=6)
            r.raise_for_status()
            return [
                {
                    "id": f["id"],
                    "name": f.get("text"),
                    "place_name": f.get("place_name"),
                    "center": f.get("center"),
                }
                for f in r.json().get("features", [])
            ]
        # Fallback: Nominatim (be gentle)
        r = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": q, "format": "jsonv2", "limit": str(limit)},
            headers=UA,
            timeout=8,
        )
        r.raise_for_status()
        return [
            {
                "id": row.get("place_id"),
                "name": row.get("display_name").split(",")[0],
                "place_name": row.get("display_name"),
                "center": [float(row["lon"]), float(row["lat"])],
            }
            for row in r.json()
        ]

    return _cached(key, 3600, fetch)


def reverse_lookup(lat: float, lng: float):
    key = f"geo:rev:{lat:.6f}:{lng:.6f}"

    def fetch():
        if MAPBOX_TOKEN:
            r = requests.get(
                f"https://api.mapbox.com/geocoding/v5/mapbox.places/{lng},{lat}.json",
                params={"access_token": MAPBOX_TOKEN, "limit": 1, "language": "en"},
                timeout=6,
            )
            r.raise_for_status()
            fs = r.json().get("features", [])
            if not fs:
                return None
            f = fs[0]
            return {
                "name": f.get("text"),
                "place_name": f.get("place_name"),
                "center": f.get("center"),
            }
        r = requests.get(
            "https://nominatim.openstreetmap.org/reverse",
            params={"lat": str(lat), "lon": str(lng), "format": "jsonv2"},
            headers=UA,
            timeout=8,
        )
        r.raise_for_status()
        j = r.json()
        return {
            "name": j.get("name") or j.get("display_name"),
            "place_name": j.get("display_name"),
            "center": [lng, lat],
        }

    return _cached(key, 3600, fetch)
