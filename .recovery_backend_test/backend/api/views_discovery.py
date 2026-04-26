"""
Discovery API View
Endpoint for natural language route discovery

POST /api/routes/discover/
{
    "query": "cafes with wifi near me",
    "lat": 53.4808,
    "lon": -2.2374,
    "time_min": 60,
    "k": 3
}

Returns routes enriched with POIs matching the query.

Changes from previous version:
- Geocodes parsed_query['area_constraint'] via Nominatim and overrides
  reference_point / max_distance_m when a named district is detected.
- Passes parsed_query['route_feature'] and parsed_query['destination']
  through to generate_discovery_routes for intent-aware routing.
- Exposes all new parser fields in query_interpretation response block.
"""

import json
import urllib.parse
import urllib.request

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status

from api.utils.discovery_parser import (
    parse_discovery_query,
    enrich_query_with_suggestions,
)
from api.utils.discovery_routes import (
    generate_discovery_routes,
    generate_theme_route,
    enrich_route_with_nearby_pois,
    THEMES,
)
from api.utils.poi_scorer import get_top_pois_for_query


# ---------------------------------------------------------------------------
# Nominatim geocoding helper
# Reuses the same base URL / user-agent as views.py
# ---------------------------------------------------------------------------

NOMINATIM_BASE = "https://nominatim.openstreetmap.org"
_NOMINATIM_UA  = "TakeMeForAWalk/1.0 (student project)"

# Bounding box for Greater Manchester — used to bias geocoding results so
# "Salford" resolves to Salford, Greater Manchester rather than Salford,
# Wiltshire or any other UK namesake.
_GM_VIEWBOX = "-2.75,53.30,-1.90,53.70"  # west,south,east,north


def _geocode_area(area_name: str) -> dict | None:
    """
    Geocode a named area using Nominatim, biased to Greater Manchester.

    Returns dict or None:
    {
        'lat': 53.4808,
        'lon': -2.2374,
        'display_name': 'Salford, Greater Manchester',
    }
    """
    params = {
        'q':           f"{area_name}, Greater Manchester",
        'format':      'jsonv2',
        'addressdetails': 1,
        'limit':       1,
        'viewbox':     _GM_VIEWBOX,
        'bounded':     0,   # prefer viewbox but don't restrict to it
    }
    url = f"{NOMINATIM_BASE}/search?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": _NOMINATIM_UA})

    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if data:
            return {
                'lat':          float(data[0]['lat']),
                'lon':          float(data[0]['lon']),
                'display_name': data[0].get('display_name', area_name),
            }
    except Exception as e:
        print(f"[discovery] Nominatim geocoding failed for '{area_name}': {e}")

    return None


# ---------------------------------------------------------------------------
# Area constraint resolution
# ---------------------------------------------------------------------------

# Radius used when the user says "in [place]" vs "near [place]".
# "in city centre" implies a tighter search corridor than "near Salford".
_AREA_RADIUS = {
    'in':   600,    # metres — tight neighbourhood scope
    'near': 1200,   # metres — broader proximity
}

_AREA_RADIUS_DEFAULT = 800


def _transit_destination_key(route: dict):
    """Stable key for deduping transit suggestions by actual destination."""
    poi_id = route.get('destination_poi_id')
    if poi_id:
        return ('poi', str(poi_id))
    name = (route.get('destination_name') or '').strip().lower()
    if name:
        return ('name', name)
    stop_id = route.get('dest_stop_id')
    if stop_id:
        return ('stop', str(stop_id))
    return None


def _pick_transit_routes(transit_candidates, max_routes=2):
    """
    Deduplicate transit candidates by destination and keep the best few.
    """
    if not transit_candidates:
        return []

    deduped = {}
    for route in transit_candidates:
        key = _transit_destination_key(route) or ('fallback', id(route))
        current = deduped.get(key)
        new_rank = (route.get('_poi_score', 0), -route.get('total_time_minutes', 10**9))
        current_rank = (
            current.get('_poi_score', 0),
            -current.get('total_time_minutes', 10**9),
        ) if current else (-1, float('-inf'))
        if current is None or new_rank > current_rank:
            deduped[key] = route

    picked = list(deduped.values())
    picked.sort(key=lambda r: (-r.get('_poi_score', 0), r.get('total_time_minutes', 10**9)))
    return picked[:max_routes]


def _apply_area_constraint(parsed_query: dict, fallback_lat: float, fallback_lon: float) -> tuple:
    """
    Attempt to geocode parsed_query['area_constraint'] and return an
    updated (reference_lat, reference_lon, max_distance_m) triple.

    If geocoding fails or no constraint is present, returns the original
    fallback coordinates and whatever max_distance_m is already set.

    Side-effect: adds 'area_geocoded' to parsed_query for transparency.
    """
    constraint = parsed_query.get('area_constraint')
    if not constraint:
        return fallback_lat, fallback_lon, parsed_query.get('max_distance_m')

    # 'normalised' may be absent if the parser stored the constraint under a
    # different key — fall back to 'raw' or the constraint itself as a string.
    area_name = (
        constraint.get('normalised')
        or constraint.get('raw')
        or (constraint if isinstance(constraint, str) else None)
    )
    if not area_name:
        return fallback_lat, fallback_lon, parsed_query.get('max_distance_m')

    geocoded = _geocode_area(area_name)
    if geocoded:
        parsed_query['area_geocoded'] = geocoded
        # Parser's _geocode_area returns radius_m directly; fall back to
        # the type-based lookup only if it's missing.
        radius = (
            geocoded.get('radius_m')
            or _AREA_RADIUS.get(constraint.get('type'), _AREA_RADIUS_DEFAULT)
        )
        # Only override max_distance_m if one wasn't explicitly set in the query
        if parsed_query.get('max_distance_m') is None:
            parsed_query['max_distance_m'] = radius
        area_label = (
            constraint.get('normalised')
            or constraint.get('raw')
            or constraint.get('name')
            or area_name
        ) if isinstance(constraint, dict) else area_name
        print(
            f"[discovery] Area constraint '{area_label}' → "
            f"({geocoded['lat']:.4f}, {geocoded['lon']:.4f}), radius {radius}m"
        )
        return geocoded['lat'], geocoded['lon'], parsed_query['max_distance_m']

    # Geocoding failed — fall back silently to original location
    print(f"[discovery] Area constraint geocoding failed, using original location")
    parsed_query['area_geocoded'] = None
    return fallback_lat, fallback_lon, parsed_query.get('max_distance_m')


# ---------------------------------------------------------------------------
# Main discovery view
# ---------------------------------------------------------------------------

class DiscoveryView(APIView):
    """
    Natural language route discovery endpoint.

    POST /api/routes/discover/

    Request body:
    {
        "query": "cafes with wifi for working",   # Natural language query
        "lat": 53.4808,
        "lon": -2.2374,
        "time_min": 60,        # Optional, default 60
        "pace": 80,            # Optional, default 80 m/min
        "k": 3,                # Optional, number of routes
        "enrich_pois": true    # Optional, add nearby POIs to routes
    }

    Response:
    {
        "routes": [...],
        "pois": [...],
        "query_interpretation": {
            "categories":           ["cafe"],
            "attributes":           ["wifi"],
            "activities":           ["work"],
            "intent":               "discover",
            "area_constraint":      {"raw": "city centre", ...},
            "area_geocoded":        {"lat": 53.479, "lon": -2.244, ...},
            "route_feature":        null,
            "destination":          null,
            "confidence":           0.88,
            "matched_terms":        [...],
            "fuzzy_corrections":    [...]
        },
        "meta": {...}
    }
    """

    def post(self, request):
        query_text = request.data.get('query', '').strip()

        try:
            lat = float(request.data.get('lat'))
            lon = float(request.data.get('lon'))
        except (TypeError, ValueError, KeyError):
            return Response(
                {"error": "lat and lon are required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        time_min    = int(request.data.get('time_min', 60))
        pace        = float(request.data.get('pace', 80.0))
        k           = int(request.data.get('k', 3))
        enrich_pois = request.data.get('enrich_pois', True)

        if not (10 <= time_min <= 180):
            return Response(
                {"error": "time_min must be between 10 and 180"},
                status=status.HTTP_400_BAD_REQUEST
            )
        if not (1 <= k <= 5):
            return Response(
                {"error": "k must be between 1 and 5"},
                status=status.HTTP_400_BAD_REQUEST
            )

        if not query_text:
            return Response(
                {"error": "query parameter is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        print(f"\n{'='*60}")
        print(f"Discovery Request:")
        print(f"  Query: '{query_text}'")
        print(f"  Origin: ({lat}, {lon})")
        print(f"  Time: {time_min} min")
        print(f"{'='*60}\n")

        # ------------------------------------------------------------------
        # Parse and enrich query
        # ------------------------------------------------------------------
        parsed_query = parse_discovery_query(query_text)
        parsed_query = enrich_query_with_suggestions(parsed_query)

        # ------------------------------------------------------------------
        # Area constraint: geocode the named place, update reference point
        # ------------------------------------------------------------------
        ref_lat, ref_lon, _ = _apply_area_constraint(parsed_query, lat, lon)

        # ------------------------------------------------------------------
        # Ensure max_distance_m always has a value
        # ------------------------------------------------------------------
        if not parsed_query.get('max_distance_m'):
            parsed_query['max_distance_m'] = (time_min * pace) / 2

        # Always propagate the resolved reference point back into parsed_query
        # so generate_discovery_routes uses the correct spatial anchor.
        parsed_query['reference_point'] = (ref_lat, ref_lon)

        print(f"Parsed query:")
        print(f"  Intent:       {parsed_query['intent']}")
        print(f"  Categories:   {parsed_query['categories']}")
        print(f"  Attributes:   {parsed_query['attributes']}")
        print(f"  Suggested:    {parsed_query['suggested_categories']}")
        print(f"  Confidence:   {parsed_query.get('confidence', 0):.2f}")
        if parsed_query.get('area_constraint'):
            print(f"  Area:         {parsed_query['area_constraint']['normalised']}")
        if parsed_query.get('route_feature'):
            print(f"  Feature:      {parsed_query['route_feature']}")
        if parsed_query.get('destination'):
            print(f"  Destination:  {parsed_query['destination']['name']}")
        print()

        try:
            # ------------------------------------------------------------------
            # Generate routes — pass ref_lat/ref_lon so spatial anchor is correct
            # even when area_constraint shifted it away from the device location.
            # ------------------------------------------------------------------
            routes = generate_discovery_routes(
                ref_lat, ref_lon,
                parsed_query,
                time_min=time_min,
                pace=pace,
                k=k,
            )

            # ------------------------------------------------------------------
            # Option B: Targeted transit — one_way intent with a named destination
            # Geocode the destination and generate transit routes toward it.
            # ------------------------------------------------------------------
            include_transit = request.data.get('include_transit', True)
            if include_transit and parsed_query.get('intent') == 'one_way':
                dest = parsed_query.get('destination', {})
                dest_name = dest.get('name') or dest.get('label')
                if dest_name and not dest.get('lat'):
                    geocoded_dest = _geocode_area(dest_name)
                    if geocoded_dest:
                        parsed_query['destination']['lat'] = geocoded_dest['lat']
                        parsed_query['destination']['lon'] = geocoded_dest['lon']
                        parsed_query['destination']['display_name'] = geocoded_dest['display_name']
                        print(
                            f"[discovery] Destination '{dest_name}' geocoded → "
                            f"({geocoded_dest['lat']:.4f}, {geocoded_dest['lon']:.4f})"
                        )

                dest_lat = parsed_query.get('destination', {}).get('lat')
                dest_lon = parsed_query.get('destination', {}).get('lon')

                if dest_lat and dest_lon:
                    try:
                        import concurrent.futures
                        from api.utils.multimodal_suggestions import generate_transit_assisted_routes
                        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                            future = executor.submit(
                                generate_transit_assisted_routes,
                                lat, lon,
                                time_min=time_min,
                                max_walk_m=600,
                                modes=None,
                                max_routes=2,
                                dest_lat=dest_lat,
                                dest_lon=dest_lon,
                            )
                            try:
                                targeted_transit = future.result(timeout=8)
                                if targeted_transit:
                                    for r in targeted_transit:
                                        r['discovery_source'] = 'targeted_transit'
                                    routes.extend(targeted_transit)
                                    print(f"[discovery] Added {len(targeted_transit)} targeted transit routes")
                            except concurrent.futures.TimeoutError:
                                print("[discovery] Targeted transit timed out (>8s), skipping")
                    except Exception as e:
                        print(f"[discovery] Targeted transit failed: {e}")

            # ------------------------------------------------------------------
            # Option A: Ambient transit — always append 1-2 transit options
            # regardless of intent, so discovery mode always offers transit.
            # ------------------------------------------------------------------
            if include_transit:
                try:
                    import concurrent.futures
                    from api.utils.multimodal_suggestions import generate_transit_assisted_routes
                    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                        future = executor.submit(
                            generate_transit_assisted_routes,
                            lat, lon,
                            time_min=time_min,
                            max_walk_m=600,
                            modes=None,
                            max_routes=2,
                        )
                        try:
                            ambient_transit = future.result(timeout=8)
                            if ambient_transit:
                                # Avoid duplicating routes already added by Option B
                                existing_types = {r.get('discovery_source') for r in routes}
                                if 'targeted_transit' not in existing_types:
                                    for r in ambient_transit:
                                        r['discovery_source'] = 'ambient_transit'
                                    routes.extend(ambient_transit)
                                    print(f"[discovery] Added {len(ambient_transit)} ambient transit routes")
                        except concurrent.futures.TimeoutError:
                            print("[discovery] Ambient transit timed out (>8s), skipping")
                except Exception as e:
                    print(f"[discovery] Ambient transit failed: {e}")

            # ------------------------------------------------------------------
            # Enrich routes with nearby POIs
            # ------------------------------------------------------------------
            if enrich_pois:
                categories = (
                    parsed_query.get('categories', []) +
                    parsed_query.get('suggested_categories', [])
                )
                for route in routes:
                    enrich_route_with_nearby_pois(
                        route,
                        categories=categories if categories else None,
                        buffer_m=200,
                        limit=5,
                    )

            # ------------------------------------------------------------------
            # Top POIs for sidebar reference list
            # ------------------------------------------------------------------
            top_pois = get_top_pois_for_query(
                parsed_query,
                reference_point=(ref_lat, ref_lon),
                limit=10,
            )

            pois_list = [
                {
                    'id':              poi['poi_id'],
                    'name':            poi['poi_name'],
                    'category':        poi['poi_category'],
                    'score':           poi['total_score'],
                    'score_breakdown': poi['breakdown'],
                    'lat':             poi['poi'].geom.y,
                    'lon':             poi['poi'].geom.x,
                }
                for poi in top_pois
            ]

            # ------------------------------------------------------------------
            # Build response — include all new parser fields for transparency
            # ------------------------------------------------------------------
            response_data = {
                'routes': routes,
                'pois':   pois_list,
                'query_interpretation': {
                    'categories':         parsed_query['categories'],
                    'negated_categories': parsed_query.get('negated_categories', []),
                    'suggested_categories': parsed_query['suggested_categories'],
                    'attributes':         parsed_query['attributes'],
                    'negated_attributes': parsed_query.get('negated_attributes', []),
                    'activities':         parsed_query['activities'],
                    'timing':             parsed_query['timing'],
                    'max_distance_m':     parsed_query['max_distance_m'],
                    'intent':             parsed_query['intent'],
                    'confidence':         parsed_query.get('confidence', 0.0),
                    # New fields
                    'area_constraint':    parsed_query.get('area_constraint'),
                    'area_geocoded':      parsed_query.get('area_geocoded'),
                    'route_feature':      parsed_query.get('route_feature'),
                    'destination':        parsed_query.get('destination'),
                    'matched_terms':      parsed_query.get('matched_terms', []),
                    'fuzzy_corrections':  parsed_query.get('fuzzy_corrections', []),
                },
                'meta': {
                    'origin':              {'lat': lat, 'lon': lon},
                    'effective_origin':    {'lat': ref_lat, 'lon': ref_lon},
                    'routes_found':        len(routes),
                    'walking_routes':      len([r for r in routes if r.get('type') == 'walking' or 'route_type' in r.get('properties', {})]),
                    'transit_routes':      len([r for r in routes if r.get('type') in ('multimodal', 'circular-multimodal')]),
                    'pois_found':          len(pois_list),
                    'time_budget_minutes': time_min,
                    'transit_included':    request.data.get('include_transit', True),
                },
            }

            if not routes:
                return Response(
                    {
                        **response_data,
                        'message': (
                            'No routes found matching criteria. '
                            'Try a broader query or increase your time budget.'
                        ),
                    },
                    status=status.HTTP_404_NOT_FOUND,
                )

            return Response(response_data)

        except Exception as e:
            print(f"Error in discovery: {e}")
            import traceback
            traceback.print_exc()
            return Response(
                {"error": f"Internal error: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


# ---------------------------------------------------------------------------
# Theme routes view — unchanged from original
# ---------------------------------------------------------------------------

class ThemeRoutesView(APIView):
    """
    GET  /api/routes/themes/  → list available themes
    POST /api/routes/themes/  → generate a themed route
    """

    def get(self, request):
        themes_list = [
            {
                'id':          theme_id,
                'description': config['description'],
                'categories':  config['categories'],
            }
            for theme_id, config in THEMES.items()
        ]
        return Response({'themes': themes_list, 'count': len(themes_list)})

    def post(self, request):
        theme = request.data.get('theme')
        if not theme or theme not in THEMES:
            return Response(
                {
                    "error": f"Invalid theme. Available: {list(THEMES.keys())}",
                    "available_themes": list(THEMES.keys()),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            lat = float(request.data.get('lat'))
            lon = float(request.data.get('lon'))
        except (TypeError, ValueError, KeyError):
            return Response(
                {"error": "lat and lon are required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        time_min = int(request.data.get('time_min', 60))
        pace     = float(request.data.get('pace', 80.0))

        print(f"\n{'='*60}")
        print(f"Theme Route: {theme}  Origin: ({lat}, {lon})  Time: {time_min}m")
        print(f"{'='*60}\n")

        try:
            route = generate_theme_route(lat, lon, theme, time_min, pace)
            if not route:
                return Response(
                    {
                        "error": f"Could not generate route for theme '{theme}'",
                        "suggestion": "Try a different location or increase time budget",
                    },
                    status=status.HTTP_404_NOT_FOUND,
                )
            return Response({
                'route': route,
                'theme': {
                    'id':          theme,
                    'description': THEMES[theme]['description'],
                },
                'meta': {
                    'origin':              {'lat': lat, 'lon': lon},
                    'time_budget_minutes': time_min,
                },
            })
        except Exception as e:
            print(f"Error generating theme route: {e}")
            import traceback
            traceback.print_exc()
            return Response(
                {"error": f"Internal error: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


# ---------------------------------------------------------------------------
# POI search view — updated to pass through new parser fields
# ---------------------------------------------------------------------------

class POISearchView(APIView):
    """
    POST /api/pois/search/
    {
        "query": "cafes with wifi",
        "lat": 53.4808,
        "lon": -2.2374,
        "limit": 20
    }
    """

    def post(self, request):
        query_text = request.data.get('query', '').strip()

        try:
            lat = float(request.data.get('lat'))
            lon = float(request.data.get('lon'))
        except (TypeError, ValueError, KeyError):
            return Response(
                {"error": "lat and lon are required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        limit = min(int(request.data.get('limit', 20)), 50)

        if not query_text:
            return Response(
                {"error": "query parameter is required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        parsed_query = parse_discovery_query(query_text)
        parsed_query = enrich_query_with_suggestions(parsed_query)

        # Apply area constraint for POI search too
        ref_lat, ref_lon, _ = _apply_area_constraint(parsed_query, lat, lon)
        if not parsed_query.get('max_distance_m'):
            parsed_query['max_distance_m'] = 1000

        try:
            top_pois = get_top_pois_for_query(
                parsed_query,
                reference_point=(ref_lat, ref_lon),
                limit=limit,
            )
            pois_list = [
                {
                    'id':              poi['poi_id'],
                    'name':            poi['poi_name'],
                    'category':        poi['poi_category'],
                    'score':           poi['total_score'],
                    'score_breakdown': poi['breakdown'],
                    'lat':             poi['poi'].geom.y,
                    'lon':             poi['poi'].geom.x,
                }
                for poi in top_pois
            ]
            return Response({
                'pois': pois_list,
                'query_interpretation': {
                    'categories':         parsed_query['categories'],
                    'suggested_categories': parsed_query['suggested_categories'],
                    'attributes':         parsed_query['attributes'],
                    'intent':             parsed_query['intent'],
                    'area_constraint':    parsed_query.get('area_constraint'),
                    'area_geocoded':      parsed_query.get('area_geocoded'),
                    'confidence':         parsed_query.get('confidence', 0.0),
                },
                'meta': {
                    'origin':          {'lat': lat, 'lon': lon},
                    'effective_origin':{'lat': ref_lat, 'lon': ref_lon},
                    'count':           len(pois_list),
                    'query':           query_text,
                },
            })
        except Exception as e:
            print(f"Error searching POIs: {e}")
            import traceback
            traceback.print_exc()
            return Response(
                {"error": f"Internal error: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )