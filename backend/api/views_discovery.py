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
from api.utils.regions import detect_region, REGIONS
from api.utils.graph_cache import _canonical as _get_canonical

NOMINATIM_BASE = "https://nominatim.openstreetmap.org"
_NOMINATIM_UA = "TakeMeForAWalk/1.0 (student project)"

# Region-to-geocoding context mapping.
# Used to bias Nominatim results toward the correct city based on the
# user's actual location rather than always assuming Greater Manchester.
_REGION_VIEWBOXES = {
    "Greater Manchester": "-2.75,53.33,-1.90,53.67",
    "Merseyside": "-3.15,53.30,-2.75,53.55",
    "Cheshire": "-2.95,53.00,-2.00,53.40",
    "Peak District": "-2.05,53.10,-1.55,53.55",
    "North West England": "-3.20,52.95,-1.50,53.75",
}
_REGION_CITY_CONTEXT = {
    "Greater Manchester": "Manchester, UK",
    "Merseyside": "Liverpool, UK",
    "Cheshire": "Chester, UK",
    "Peak District": "Peak District, UK",
    "North West England": "North West England, UK",
}


def _get_region_name(lat: float, lon: float) -> str:
    """Return the human-readable region name for a coordinate pair."""
    try:
        region = detect_region(lat, lon)
        canonical = _get_canonical(region)
        return REGIONS.get(canonical, REGIONS.get(region, {})).get(
            "name", "Greater Manchester"
        )
    except Exception:
        return "Greater Manchester"


def _geocode_area(
    area_name: str, region_name: str = "Greater Manchester"
) -> dict | None:
    """
    Geocode a named area using Nominatim, biased to the user's actual region.

    Args:
        area_name:   The place name to geocode (e.g. "city centre", "Salford")
        region_name: Human-readable region name used to bias results
                     (e.g. "Greater Manchester", "Merseyside")

    Returns dict or None:
    {
        'lat': 53.4808,
        'lon': -2.2374,
        'display_name': 'Salford, Greater Manchester',
    }
    """
    city_context = _REGION_CITY_CONTEXT.get(region_name, f"{region_name}, UK")
    viewbox = _REGION_VIEWBOXES.get(
        region_name, _REGION_VIEWBOXES["Greater Manchester"]
    )

    params = {
        "q": f"{area_name}, {city_context}",
        "format": "jsonv2",
        "addressdetails": 1,
        "limit": 1,
        "viewbox": viewbox,
        "bounded": 0,  # prefer viewbox but don't restrict to it
    }
    url = f"{NOMINATIM_BASE}/search?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": _NOMINATIM_UA})

    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if data:
            return {
                "lat": float(data[0]["lat"]),
                "lon": float(data[0]["lon"]),
                "display_name": data[0].get("display_name", area_name),
            }
    except Exception as e:
        print(f"[discovery] Nominatim geocoding failed for '{area_name}': {e}")

    return None



# Radius used when the user says "in [place]" vs "near [place]".
# "in city centre" implies a tighter search corridor than "near Salford".
_AREA_RADIUS = {
    "in": 600,  # metres — tight neighbourhood scope
    "near": 1200,  # metres — broader proximity
}

_AREA_RADIUS_DEFAULT = 800


def _apply_area_constraint(
    parsed_query: dict,
    fallback_lat: float,
    fallback_lon: float,
    region_name: str = "Greater Manchester",
) -> tuple:
    """
    Attempt to geocode parsed_query['area_constraint'] and return an
    updated (reference_lat, reference_lon, max_distance_m) triple.

    If geocoding fails or no constraint is present, returns the original
    fallback coordinates and whatever max_distance_m is already set.

    Side-effect: adds 'area_geocoded' to parsed_query for transparency.
    """
    constraint = parsed_query.get("area_constraint")
    if not constraint:
        return fallback_lat, fallback_lon, parsed_query.get("max_distance_m")

    # 'normalised' may be absent if the parser stored the constraint under a
    # different key — check 'name' first (parser v2), then 'normalised', 'raw'.
    area_name = (
        constraint.get("name")
        or constraint.get("normalised")
        or constraint.get("raw")
        or (constraint if isinstance(constraint, str) else None)
    )
    if not area_name:
        return fallback_lat, fallback_lon, parsed_query.get("max_distance_m")

    geocoded = _geocode_area(area_name, region_name=region_name)
    if geocoded:
        parsed_query["area_geocoded"] = geocoded
        # Parser's _geocode_area returns radius_m directly; fall back to
        # the type-based lookup only if it's missing.
        radius = geocoded.get("radius_m") or _AREA_RADIUS.get(
            constraint.get("type"), _AREA_RADIUS_DEFAULT
        )
        # Only override max_distance_m if one wasn't explicitly set in the query
        if parsed_query.get("max_distance_m") is None:
            parsed_query["max_distance_m"] = radius
        print(
            f"[discovery] Area constraint '{area_name}' -> "
            f"({geocoded['lat']:.4f}, {geocoded['lon']:.4f}), radius {radius}m"
        )
        return geocoded["lat"], geocoded["lon"], parsed_query["max_distance_m"]

    # Geocoding failed — fall back silently to original location
    print(f"[discovery] Area constraint geocoding failed, using original location")
    parsed_query["area_geocoded"] = None
    return fallback_lat, fallback_lon, parsed_query.get("max_distance_m")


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
        query_text = request.data.get("query", "").strip()

        try:
            lat = float(request.data.get("lat"))
            lon = float(request.data.get("lon"))
        except (TypeError, ValueError, KeyError):
            return Response(
                {"error": "lat and lon are required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        time_min = int(request.data.get("time_min", 60))
        pace = float(request.data.get("pace", 80.0))
        k = int(request.data.get("k", 3))
        enrich_pois = request.data.get("enrich_pois", True)

        if not (10 <= time_min <= 240):
            return Response(
                {"error": "time_min must be between 10 and 240"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not (1 <= k <= 5):
            return Response(
                {"error": "k must be between 1 and 5"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not query_text:
            return Response(
                {"error": "query parameter is required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        print(f"\n{'='*60}")
        print(f"Discovery Request:")
        print(f"  Query: '{query_text}'")
        print(f"  Origin: ({lat}, {lon})")
        print(f"  Time: {time_min} min")
        print(f"{'='*60}\n")

        
        # Parse and enrich query
        # Resolve region before parsing so geocoding context is correct
        region_name = _get_region_name(lat, lon)
        print(f"  Region:       {region_name}")

        parsed_query = parse_discovery_query(query_text, lat=lat, lon=lon)
        parsed_query = enrich_query_with_suggestions(parsed_query)

        
        # User-controlled route type override.
        # Frontend sends route_type='loop' or 'one_way' to override NLP intent.
        
        route_type_override = request.data.get("route_type")
        if route_type_override == "loop":
            parsed_query["intent"] = "discover"
            print(f"  [override] User forced LOOP mode")
        elif route_type_override == "one_way":
            if parsed_query.get("destination"):
                parsed_query["intent"] = "one_way"
                print(f"  [override] User forced ONE-WAY mode")
            else:
                print(f"  [override] ONE-WAY requested but no destination — ignoring")

        
        # Multi-POI toggle — default False so budget is not over-inflated.
        parsed_query["include_multi_poi"] = bool(
            request.data.get("include_multi_poi", False)
        )

        
        # POI novelty: exclude POIs the frontend has already shown this
        # session so repeated "walk to a pub" queries return fresh results.
        seen_poi_ids = request.data.get("seen_poi_ids", [])
        if seen_poi_ids:
            # Ensure all IDs are ints (frontend may send strings)
            parsed_query["seen_poi_ids"] = [
                int(pid) for pid in seen_poi_ids if str(pid).isdigit()
            ]
            print(
                f"  Excluding {len(parsed_query['seen_poi_ids'])} previously-shown POIs"
            )

        # Transit destination novelty — frontend accumulates shown stop names
        # and sends them back so the same Metrolink stop isn't offered every request.
        seen_destination_stops = list(request.data.get("seen_destination_stops", []))
        parsed_query["seen_destination_stops"] = seen_destination_stops

        
        # Area constraint: geocode the named place, update reference point
        
        ref_lat, ref_lon, _ = _apply_area_constraint(
            parsed_query, lat, lon, region_name=region_name
        )

        
        # Ensure max_distance_m always has a value
        
        if not parsed_query.get("max_distance_m"):
            parsed_query["max_distance_m"] = (time_min * pace) / 2

        # Always propagate the resolved reference point back into parsed_query
        # so generate_discovery_routes uses the correct spatial anchor.
        parsed_query["reference_point"] = (ref_lat, ref_lon)

        print(f"Parsed query:")
        print(f"  Intent:       {parsed_query['intent']}")
        print(f"  Categories:   {parsed_query['categories']}")
        print(f"  Attributes:   {parsed_query['attributes']}")
        print(f"  Suggested:    {parsed_query['suggested_categories']}")
        print(f"  Confidence:   {parsed_query.get('confidence', 0):.2f}")
        if parsed_query.get("area_constraint"):
            print(
                f"  Area:         {parsed_query['area_constraint'].get('name') or parsed_query['area_constraint'].get('normalised', '')}"
            )
        if parsed_query.get("route_feature"):
            print(f"  Feature:      {parsed_query['route_feature']}")
        if parsed_query.get("destination"):
            print(f"  Destination:  {parsed_query['destination']['name']}")
        print()

        try:
            
            # Generate routes — pass ref_lat/ref_lon so spatial anchor is correct
            # even when area_constraint shifted it away from the device location.
            
            routes = generate_discovery_routes(
                ref_lat,
                ref_lon,
                parsed_query,
                time_min=time_min,
                pace=pace,
                k=k,
            )

            
            # Option B: Targeted transit — one_way intent with a named destination
            # Geocode the destination and generate transit routes toward it.
            
            include_transit = request.data.get("include_transit", True)
            if include_transit and parsed_query.get("intent") == "one_way":
                dest = parsed_query.get("destination", {})
                dest_name = dest.get("name") or dest.get("label")
                if dest_name and not dest.get("lat"):
                    geocoded_dest = _geocode_area(dest_name, region_name=region_name)
                    if geocoded_dest:
                        parsed_query["destination"]["lat"] = geocoded_dest["lat"]
                        parsed_query["destination"]["lon"] = geocoded_dest["lon"]
                        parsed_query["destination"]["display_name"] = geocoded_dest[
                            "display_name"
                        ]
                        print(
                            f"[discovery] Destination '{dest_name}' geocoded -> "
                            f"({geocoded_dest['lat']:.4f}, {geocoded_dest['lon']:.4f})"
                        )

                dest_lat = parsed_query.get("destination", {}).get("lat")
                dest_lon = parsed_query.get("destination", {}).get("lon")

                if dest_lat and dest_lon:
                    try:
                        import concurrent.futures
                        from api.utils.multimodal_suggestions import (
                            generate_transit_assisted_routes,
                        )

                        with concurrent.futures.ThreadPoolExecutor(
                            max_workers=1
                        ) as executor:
                            future = executor.submit(
                                generate_transit_assisted_routes,
                                lat,
                                lon,
                                time_min=time_min,
                                max_walk_m=600,
                                modes=None,
                                max_routes=2,
                                dest_lat=dest_lat,
                                dest_lon=dest_lon,
                                seen_poi_ids=parsed_query.get("seen_poi_ids", []),
                                seen_destination_stops=parsed_query.get(
                                    "seen_destination_stops", []
                                ),
                            )
                            try:
                                targeted_transit = future.result(timeout=8)
                                if targeted_transit:
                                    for r in targeted_transit:
                                        r["discovery_source"] = "targeted_transit"
                                    routes.extend(targeted_transit)
                                    print(
                                        f"[discovery] Added {len(targeted_transit)} targeted transit routes"
                                    )
                            except concurrent.futures.TimeoutError:
                                print(
                                    "[discovery] Targeted transit timed out (>8s), skipping"
                                )
                    except Exception as e:
                        print(f"[discovery] Targeted transit failed: {e}")

            
            # Option A: Ambient transit — always append 1-2 transit options
            # regardless of intent, so discovery mode always offers transit.
            
            if include_transit:
                try:
                    import concurrent.futures
                    from api.utils.multimodal_suggestions import (
                        generate_transit_assisted_routes,
                        generate_circular_transit_loop_routes,
                    )

                    with concurrent.futures.ThreadPoolExecutor(
                        max_workers=2
                    ) as executor:
                        _transit_categories = (
                            parsed_query.get("categories", [])
                            + parsed_query.get("suggested_categories", [])
                        ) or None
                        future_ambient = executor.submit(
                            generate_transit_assisted_routes,
                            lat,
                            lon,
                            time_min=time_min,
                            max_walk_m=600,
                            modes=None,
                            max_routes=2,
                            categories=_transit_categories,
                            seen_poi_ids=parsed_query.get("seen_poi_ids", []),
                            seen_destination_stops=parsed_query.get(
                                "seen_destination_stops", []
                            ),
                        )
                        # Circular routes only make sense for loop intent
                        future_circular = None
                        if parsed_query.get("intent") in (
                            "discover",
                            "explore",
                            "linear_feature",
                        ):
                            future_circular = executor.submit(
                                generate_circular_transit_loop_routes,
                                lat,
                                lon,
                                time_min=time_min,
                                max_walk_m=600,
                                modes=None,
                                max_routes=1,
                            )
                        try:
                            ambient_transit = future_ambient.result(timeout=8)
                            if ambient_transit:
                                existing_types = {
                                    r.get("discovery_source") for r in routes
                                }
                                if "targeted_transit" not in existing_types:
                                    for r in ambient_transit:
                                        r["discovery_source"] = "ambient_transit"
                                    routes.extend(ambient_transit)
                                    print(
                                        f"[discovery] Added {len(ambient_transit)} ambient transit routes"
                                    )
                        except concurrent.futures.TimeoutError:
                            print(
                                "[discovery] Ambient transit timed out (>8s), skipping"
                            )
                        if future_circular:
                            try:
                                circular = future_circular.result(timeout=8)
                                if circular:
                                    for r in circular:
                                        r["discovery_source"] = "circular_transit"
                                    routes.extend(circular)
                                    print(
                                        f"[discovery] Added {len(circular)} circular transit routes"
                                    )
                            except concurrent.futures.TimeoutError:
                                print(
                                    "[discovery] Circular transit timed out (>8s), skipping"
                                )
                except Exception as e:
                    print(f"[discovery] Ambient transit failed: {e}")

            
            # Enrich routes with nearby POIs
            
            if enrich_pois:
                categories = parsed_query.get("categories", []) + parsed_query.get(
                    "suggested_categories", []
                )
                for route in routes:
                    enrich_route_with_nearby_pois(
                        route,
                        categories=categories if categories else None,
                        buffer_m=200,
                        limit=5,
                    )

            
            # Top POIs for sidebar reference list
            
            top_pois = get_top_pois_for_query(
                parsed_query,
                reference_point=(ref_lat, ref_lon),
                limit=10,
            )

            pois_list = [
                {
                    "id": poi["poi_id"],
                    "name": poi["poi_name"],
                    "category": poi["poi_category"],
                    "score": poi["total_score"],
                    "score_breakdown": poi["breakdown"],
                    "lat": poi["poi"].geom.y,
                    "lon": poi["poi"].geom.x,
                }
                for poi in top_pois
            ]

            
            # Normalise multimodal routes to match walking route field conventions.
            # Walking routes expose distance and properties.duration_min at the
            # top level. Multimodal routes store the same data as total_walk_m +
            # total_time_minutes but leave distance / properties empty, causing
            # the frontend to show 0m / 0min for those routes.
            
            for route in routes:
                if route.get("type") in ("multimodal", "circular-multimodal"):
                    if "properties" not in route or not route["properties"]:
                        route["properties"] = {}
                    props = route["properties"]
                    if "distance" not in route or not route["distance"]:
                        route["distance"] = route.get("total_walk_m", 0)
                    if "duration_min" not in props:
                        props["duration_min"] = route.get("total_time_minutes", 0)
                    if "total_length_m" not in props:
                        props["total_length_m"] = route.get("total_walk_m", 0)
                    if "legs" not in props and "legs" in route:
                        props["legs"] = route["legs"]

            
            # Build response — include all new parser fields for transparency
            

            # Collect every POI ID surfaced in this response so the frontend
            # can accumulate them and send back as seen_poi_ids on the next
            # request — this is what drives cross-request novelty.
            shown_poi_ids = set()
            shown_destination_stops = set()
            for route in routes:
                props = route.get("properties", {})
                # POI-targeted routes
                if props.get("target_poi_id"):
                    shown_poi_ids.add(props["target_poi_id"])
                # Multi-POI routes — pois list
                for p in props.get("pois", []):
                    if p.get("id"):
                        shown_poi_ids.add(p["id"])
                # One-way via-pois
                for via in props.get("via_pois", []):
                    if via.get("id"):
                        shown_poi_ids.add(via["id"])
                # Enrichment POIs along route
                for p in route.get("pois_along_route", []):
                    if p.get("id"):
                        shown_poi_ids.add(p["id"])
                # Transit destination stops — accumulated for cross-request novelty
                dest_stop = route.get("destination_stop_name") or props.get(
                    "destination_stop_name"
                )
                if dest_stop:
                    shown_destination_stops.add(dest_stop)
            # Sidebar POIs
            for p in pois_list:
                if p.get("id"):
                    shown_poi_ids.add(p["id"])

            response_data = {
                "routes": routes,
                "pois": pois_list,
                "shown_poi_ids": sorted(shown_poi_ids),
                "shown_destination_stops": sorted(shown_destination_stops),
                "query_interpretation": {
                    "categories": parsed_query["categories"],
                    "negated_categories": parsed_query.get("negated_categories", []),
                    "suggested_categories": parsed_query["suggested_categories"],
                    "attributes": parsed_query["attributes"],
                    "negated_attributes": parsed_query.get("negated_attributes", []),
                    "activities": parsed_query["activities"],
                    "timing": parsed_query["timing"],
                    "max_distance_m": parsed_query["max_distance_m"],
                    "intent": parsed_query["intent"],
                    "confidence": parsed_query.get("confidence", 0.0),
                    # New fields
                    "area_constraint": parsed_query.get("area_constraint"),
                    "area_geocoded": parsed_query.get("area_geocoded"),
                    "route_feature": parsed_query.get("route_feature"),
                    "destination": parsed_query.get("destination"),
                    "matched_terms": parsed_query.get("matched_terms", []),
                    "fuzzy_corrections": parsed_query.get("fuzzy_corrections", []),
                },
                "meta": {
                    "origin": {"lat": lat, "lon": lon},
                    "effective_origin": {"lat": ref_lat, "lon": ref_lon},
                    "routes_found": len(routes),
                    "walking_routes": len(
                        [
                            r
                            for r in routes
                            if r.get("type") == "walking"
                            or "route_type" in r.get("properties", {})
                        ]
                    ),
                    "transit_routes": len(
                        [
                            r
                            for r in routes
                            if r.get("type") in ("multimodal", "circular-multimodal")
                        ]
                    ),
                    "pois_found": len(pois_list),
                    "time_budget_minutes": time_min,
                    "transit_included": request.data.get("include_transit", True),
                },
            }

            if not routes:
                return Response(
                    {
                        **response_data,
                        "message": (
                            "No routes found matching your query. "
                            "Try a broader search term, increase your time budget, "
                            "or check that your start location is set correctly."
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


class ThemeRoutesView(APIView):
    """
    GET  /api/routes/themes/  -> list available themes
    POST /api/routes/themes/  -> generate a themed route
    """

    def get(self, request):
        themes_list = [
            {
                "id": theme_id,
                "description": config["description"],
                "categories": config["categories"],
            }
            for theme_id, config in THEMES.items()
        ]
        return Response({"themes": themes_list, "count": len(themes_list)})

    def post(self, request):
        theme = request.data.get("theme")
        if not theme or theme not in THEMES:
            return Response(
                {
                    "error": f"Invalid theme. Available: {list(THEMES.keys())}",
                    "available_themes": list(THEMES.keys()),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            lat = float(request.data.get("lat"))
            lon = float(request.data.get("lon"))
        except (TypeError, ValueError, KeyError):
            return Response(
                {"error": "lat and lon are required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        time_min = int(request.data.get("time_min", 60))
        pace = float(request.data.get("pace", 80.0))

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
            return Response(
                {
                    "route": route,
                    "theme": {
                        "id": theme,
                        "description": THEMES[theme]["description"],
                    },
                    "meta": {
                        "origin": {"lat": lat, "lon": lon},
                        "time_budget_minutes": time_min,
                    },
                }
            )
        except Exception as e:
            print(f"Error generating theme route: {e}")
            import traceback

            traceback.print_exc()
            return Response(
                {"error": f"Internal error: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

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
        query_text = request.data.get("query", "").strip()

        try:
            lat = float(request.data.get("lat"))
            lon = float(request.data.get("lon"))
        except (TypeError, ValueError, KeyError):
            return Response(
                {"error": "lat and lon are required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        limit = min(int(request.data.get("limit", 20)), 50)

        if not query_text:
            return Response(
                {"error": "query parameter is required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        region_name_poi = _get_region_name(lat, lon)
        parsed_query = parse_discovery_query(query_text, lat=lat, lon=lon)
        parsed_query = enrich_query_with_suggestions(parsed_query)

        # Apply area constraint for POI search too
        ref_lat, ref_lon, _ = _apply_area_constraint(
            parsed_query, lat, lon, region_name=region_name_poi
        )
        if not parsed_query.get("max_distance_m"):
            parsed_query["max_distance_m"] = 1000

        try:
            top_pois = get_top_pois_for_query(
                parsed_query,
                reference_point=(ref_lat, ref_lon),
                limit=limit,
            )
            pois_list = [
                {
                    "id": poi["poi_id"],
                    "name": poi["poi_name"],
                    "category": poi["poi_category"],
                    "score": poi["total_score"],
                    "score_breakdown": poi["breakdown"],
                    "lat": poi["poi"].geom.y,
                    "lon": poi["poi"].geom.x,
                }
                for poi in top_pois
            ]
            return Response(
                {
                    "pois": pois_list,
                    "query_interpretation": {
                        "categories": parsed_query["categories"],
                        "suggested_categories": parsed_query["suggested_categories"],
                        "attributes": parsed_query["attributes"],
                        "intent": parsed_query["intent"],
                        "area_constraint": parsed_query.get("area_constraint"),
                        "area_geocoded": parsed_query.get("area_geocoded"),
                        "confidence": parsed_query.get("confidence", 0.0),
                    },
                    "meta": {
                        "origin": {"lat": lat, "lon": lon},
                        "effective_origin": {"lat": ref_lat, "lon": ref_lon},
                        "count": len(pois_list),
                        "query": query_text,
                    },
                }
            )
        except Exception as e:
            print(f"Error searching POIs: {e}")
            import traceback

            traceback.print_exc()
            return Response(
                {"error": f"Internal error: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
