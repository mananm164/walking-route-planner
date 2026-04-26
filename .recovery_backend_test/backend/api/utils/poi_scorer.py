"""
POI Scoring System
Ranks POIs based on user preferences, attributes, and context.

Scoring factors:
1. Category match      (40 points) — direct or related category
2. Attribute match     (30 points) — OSM tag checks
3. Distance            (20 points) — from reference point or route
4. Opening hours       (10 points) — timing preference
5. Rating bonus        ( 5 points) — if rating data available

Negation penalty: POIs matching negated_categories or negated_attributes
receive a hard zero score and are excluded from results.

NOTE: Uses pois.models.POI (field: category) — NOT api.models.POI (field: kind).
"""

from datetime import datetime, time as datetime_time
from django.contrib.gis.geos import Point, LineString
from django.utils import timezone

# Correct model — pois app, uses .category field
from pois.models import POI


# ============================================
# SCORING WEIGHTS
# ============================================

WEIGHTS = {
    'category_match': 40,
    'attribute_match': 30,
    'distance':        20,
    'timing':          10,
    'rating':           5,  # bonus
}


# ============================================
# INDIVIDUAL SCORING FUNCTIONS
# ============================================

def score_category_match(poi, target_categories, negated_categories=None):
    """
    Score POI based on category match against desired categories.
    Returns 0 immediately if POI category is in negated_categories.

    Args:
        poi:                  pois.models.POI instance
        target_categories:    List of desired category strings
        negated_categories:   List of unwanted category strings (from negation handling)

    Returns:
        Score 0–40
    """
    poi_cat = poi.category  # pois model uses .category

    # Hard exclusion for negated categories
    if negated_categories and poi_cat in negated_categories:
        return 0

    if not target_categories:
        return 20  # Neutral when no preference stated

    if poi_cat in target_categories:
        return 40  # Perfect match

    # Partial credit ONLY within the food/drink cluster
    food_drink = {'cafe', 'restaurant', 'bar'}
    if poi_cat in food_drink and any(t in food_drink for t in target_categories):
        return 15  # Related within cluster

    return 0


def score_attribute_match(poi, target_attributes, negated_attributes=None):
    """
    Score POI based on OSM tag checks against desired attributes.
    Returns 0 immediately if POI matches a negated attribute.

    Args:
        poi:                 pois.models.POI instance
        target_attributes:   List of desired attribute strings
        negated_attributes:  List of unwanted attributes (from negation handling)

    Returns:
        Score 0–30
    """
    poi_tags = (getattr(poi, 'raw_json', None) or {})

    def _has_attr(attr):
        """Check if POI's OSM tags indicate a given attribute."""
        if attr == 'wifi':
            return poi_tags.get('internet_access') in ('yes', 'wlan', 'wifi')
        if attr == 'outdoor':
            return poi_tags.get('outdoor_seating') == 'yes'
        if attr == 'dog_friendly':
            return poi_tags.get('dog') in ('yes', 'leashed')
        if attr == 'accessible':
            return poi_tags.get('wheelchair') in ('yes', 'limited')
        if attr == 'vegetarian':
            return poi_tags.get('diet:vegetarian', 'no') in ('yes', 'only')
        if attr == 'takeaway':
            return poi_tags.get('takeaway') == 'yes'
        if attr == 'live_music':
            return poi_tags.get('live_music') == 'yes'
        if attr == 'child_friendly':
            return poi_tags.get('child_friendly') in ('yes',) or \
                   poi_tags.get('family_friendly') == 'yes'
        if attr == 'sports':
            return poi_tags.get('sport') is not None
        return False

    # Hard exclusion: if POI has a negated attribute, score = 0
    if negated_attributes:
        for neg_attr in negated_attributes:
            if _has_attr(neg_attr):
                return 0

    if not target_attributes:
        return 15  # Neutral when no preference stated

    if not poi_tags:
        return 10  # Slight penalty for unknown attributes

    matches = sum(1 for attr in target_attributes if _has_attr(attr))

    if target_attributes:
        return int((matches / len(target_attributes)) * 30)

    return 15


def score_distance_from_point(poi, point_lat, point_lon, max_distance_m=1000):
    """
    Score based on haversine distance from a reference point.
    Linear decay from 20 (at origin) to 0 (at max_distance_m).

    Returns:
        Score 0–20
    """
    from math import radians, cos, sin, asin, sqrt

    lon1, lat1, lon2, lat2 = map(radians, [
        poi.geom.x, poi.geom.y, point_lon, point_lat
    ])
    dlon = lon2 - lon1
    dlat = lat2 - lat1
    a = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlon / 2) ** 2
    distance_m = 2 * asin(a ** 0.5) * 6_371_000

    if distance_m >= max_distance_m:
        return 0
    return int(20 * (1 - distance_m / max_distance_m))


def score_distance_from_point_ideal(
    poi,
    point_lat,
    point_lon,
    ideal_distance_m,
    max_distance_m=1000,
):
    """
    Score based on closeness to an ideal distance from a reference point.

    This is used by discovery when the desired POI should sit around the
    midpoint of the overall route budget rather than simply being as close
    as possible to the user.
    """
    from math import radians, cos, sin, asin

    lon1, lat1, lon2, lat2 = map(radians, [
        poi.geom.x, poi.geom.y, point_lon, point_lat
    ])
    dlon = lon2 - lon1
    dlat = lat2 - lat1
    a = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlon / 2) ** 2
    distance_m = 2 * asin(a ** 0.5) * 6_371_000

    if distance_m >= max_distance_m:
        return 0

    if max_distance_m <= 0:
        return 0

    # Clamp the ideal into the feasible window. If the named area is smaller
    # than the budget, discovery should still prefer the farther POIs within
    # that constrained area instead of the nearest doorstep match.
    effective_ideal = min(max(ideal_distance_m, max_distance_m * 0.35), max_distance_m * 0.85)

    if distance_m <= effective_ideal:
        return int(20 * (distance_m / max(effective_ideal, 1.0)))

    tail = max(max_distance_m - effective_ideal, 1.0)
    return int(20 * max(0.0, 1 - ((distance_m - effective_ideal) / tail)))


def score_distance_from_route(poi, route_coords, max_distance_m=200):
    """
    Score based on proximity to a route LineString.
    Exponential decay rewards POIs very close to the route path.

    Returns:
        Score 0–20
    """
    if not route_coords or len(route_coords) < 2:
        return 10  # Neutral if no route provided

    line = LineString(route_coords, srid=4326)
    # .distance() on geography fields returns degrees; rough conversion
    distance_m = poi.geom.distance(line) * 111_320

    if distance_m >= max_distance_m:
        return 0
    return int(20 * (1 - (distance_m / max_distance_m) ** 0.5))


def score_opening_hours(poi, target_time=None):
    """
    Score based on whether the POI is currently open using the OSM
    opening_hours parser in api/opening_hours.py.

    Reads from poi.opening_hours_raw (populated during import).

    Returns:
        Score 0–10
          10  — open now (or 24/7)
           5  — unknown (no opening hours data)
           2  — closed now (still show it, but deprioritise)
    """
    from pois.opening_hours import compute_open_status

    oh_raw = getattr(poi, 'opening_hours_raw', None) or ''

    # Also check raw_json as fallback for POIs imported before this fix
    if not oh_raw:
        raw = getattr(poi, 'raw_json', None) or {}
        oh_raw = raw.get('opening_hours', '')

    if not oh_raw:
        return 5  # Unknown — neutral

    status = compute_open_status(oh_raw)
    open_now = status.get('open_now')

    if open_now is True:
        return 10
    if open_now is False:
        return 2
    return 5  # Parser returned None (unrecognised format)


# ============================================
# COMPOSITE SCORER
# ============================================

def calculate_poi_score(poi, preferences):
    """
    Calculate a composite score for a POI against user preferences.

    Args:
        poi:         pois.models.POI instance
        preferences: Dict with keys:
                       categories, negated_categories,
                       attributes, negated_attributes,
                       reference_point (lat, lon),
                       route_coords (list of [lon, lat]),
                       max_distance_m, timing

    Returns:
        Dict:
          total_score   — int, sum of all scoring dimensions
          breakdown     — dict of per-dimension scores
          poi           — the POI object
          poi_id        — POI pk
          poi_name      — POI name string
          poi_category  — POI category string  (uses .category, not .kind)
    """
    neg_cats  = preferences.get('negated_categories', [])
    neg_attrs = preferences.get('negated_attributes', [])

    breakdown = {}

    breakdown['category'] = score_category_match(
        poi,
        preferences.get('categories', []),
        negated_categories=neg_cats,
    )

    # If hard-excluded by negation, bail out early — no need to score further
    if breakdown['category'] == 0 and neg_cats and poi.category in neg_cats:
        return {
            'total_score':  0,
            'breakdown':    breakdown,
            'poi':          poi,
            'poi_id':       poi.id,
            'poi_name':     poi.name,
            'poi_category': poi.category,
        }

    breakdown['attributes'] = score_attribute_match(
        poi,
        preferences.get('attributes', []),
        negated_attributes=neg_attrs,
    )

    # Distance
    route_coords    = preferences.get('route_coords')
    reference_point = preferences.get('reference_point')

    ideal_distance_m = preferences.get('ideal_distance_m')

    if route_coords:
        breakdown['distance'] = score_distance_from_route(
            poi, route_coords,
            max_distance_m=preferences.get('max_distance_m', 200),
        )
    elif reference_point:
        lat, lon = reference_point
        if ideal_distance_m:
            breakdown['distance'] = score_distance_from_point_ideal(
                poi,
                lat,
                lon,
                ideal_distance_m=ideal_distance_m,
                max_distance_m=preferences.get('max_distance_m', 1000),
            )
        else:
            breakdown['distance'] = score_distance_from_point(
                poi, lat, lon,
                max_distance_m=preferences.get('max_distance_m', 1000),
            )
    else:
        breakdown['distance'] = 10  # Neutral

    # Opening hours
    breakdown['timing'] = score_opening_hours(poi, preferences.get('timing'))

    # Rating bonus (if pois.models.POI has a rating field)
    if hasattr(poi, 'rating') and poi.rating is not None:
        breakdown['rating'] = min(5, int(poi.rating))
    else:
        breakdown['rating'] = 0

    total = sum(breakdown.values())

    return {
        'total_score':  total,
        'breakdown':    breakdown,
        'poi':          poi,
        'poi_id':       poi.id,
        'poi_name':     poi.name,
        'poi_category': poi.category,  # .category, not .kind
    }


# ============================================
# POI SEARCH & RANKING
# ============================================

def find_and_rank_pois(preferences, limit=20):
    """
    Query pois.models.POI, score each result, and return ranked list.

    Applies tile pre-filter when tile helpers are available (fast B-tree path),
    then falls back to plain geom__dwithin if not.

    Args:
        preferences: Dict (see calculate_poi_score for keys)
        limit:       Max POIs to return after ranking

    Returns:
        List of score dicts sorted by total_score descending
    """
    categories  = preferences.get('categories', [])
    suggested   = preferences.get('suggested_categories', [])
    neg_cats    = preferences.get('negated_categories', [])
    # NOTE: suggested_categories influence scoring weight only — they must NOT
    # be merged into the DB filter, otherwise "parks for relaxing" would also
    # return cafes (suggested via the 'relax' activity mapping).
    # all_cats is used ONLY for scoring context; hard DB filter uses categories only.

    query = POI.objects.filter(fresh_until__gte=timezone.now())

    # Hard-filter on explicit categories only
    if categories:
        query = query.filter(category__in=categories)
    if neg_cats:
        query = query.exclude(category__in=neg_cats)

    # Spatial filter
    reference_point = preferences.get('reference_point')
    max_distance_m  = preferences.get('max_distance_m') or 5000.0
    min_distance_m  = preferences.get('min_distance_m') or 0.0

    if reference_point:
        lat, lon = reference_point
        location = Point(lon, lat, srid=4326)

        # Try tile pre-filter first (fast B-tree) then refine with geography check
        try:
            from pois.models import tiles_for_radius
            tiles = tiles_for_radius(lat, lon, max_distance_m)
            if tiles:
                query = query.filter(tile_id__in=tiles)
        except (ImportError, Exception):
            pass  # Fall through to plain dwithin

        # Precise geography filter — pois.POI.geom is geography=True so D(m=) works
        from django.contrib.gis.measure import D
        from django.contrib.gis.db.models.functions import Distance
        query = query.filter(geom__dwithin=(location, D(m=max_distance_m)))

        # Minimum distance filter
        if min_distance_m > 0:
            query = query.exclude(geom__dwithin=(location, D(m=min_distance_m)))

        # Order by distance so spatially relevant POIs are evaluated first
        query = query.annotate(_dist=Distance('geom', location)).order_by('_dist')

    # Fetch enough candidates that attribute-matched POIs aren't missed
    pois = list(query[:500])

    scored = [calculate_poi_score(poi, preferences) for poi in pois]
    # Filter out hard-excluded POIs (score == 0 due to negation)
    scored = [s for s in scored if s['total_score'] > 0]
    scored.sort(key=lambda x: x['total_score'], reverse=True)

    return scored[:limit]


def find_pois_along_route(route_coords, categories=None, attributes=None,
                          buffer_m=200, limit=10):
    """
    Find and score POIs within buffer_m of a route LineString.

    Args:
        route_coords: List of [lon, lat] coordinate pairs
        categories:   List of category strings to filter by
        attributes:   List of desired attribute strings
        buffer_m:     Search corridor width in metres
        limit:        Max results

    Returns:
        List of score dicts sorted by total_score descending
    """
    if not route_coords or len(route_coords) < 2:
        return []

    line = LineString(route_coords, srid=4326)
    degree_buffer = buffer_m / 111_320.0

    query = POI.objects.filter(
        fresh_until__gte=timezone.now(),
        geom__dwithin=(line, degree_buffer),
    )

    if categories:
        query = query.filter(category__in=categories)  # .category not .kind

    pois = list(query[:50])

    prefs = {
        'categories':   categories or [],
        'attributes':   attributes or [],
        'route_coords': route_coords,
        'max_distance_m': buffer_m,
    }

    scored = [calculate_poi_score(poi, prefs) for poi in pois]
    scored.sort(key=lambda x: x['total_score'], reverse=True)
    return scored[:limit]


# ============================================
# CONVENIENCE FUNCTION
# ============================================

def get_top_pois_for_query(parsed_query, reference_point, limit=10):
    """
    Convenience wrapper: build preferences from a parsed discovery query
    and return the top-ranked POIs.

    Args:
        parsed_query:    Dict from discovery_parser.parse_discovery_query()
        reference_point: (lat, lon) tuple
        limit:           Max results

    Returns:
        List of score dicts
    """
    preferences = {
        'categories':           parsed_query.get('categories', []),
        'suggested_categories': parsed_query.get('suggested_categories', []),
        'attributes':           parsed_query.get('attributes', []),
        'negated_categories':   parsed_query.get('negated_categories', []),
        'negated_attributes':   parsed_query.get('negated_attributes', []),
        'seen_poi_ids':         parsed_query.get('seen_poi_ids', []),
        'reference_point':      reference_point,
        'max_distance_m':       parsed_query.get('max_distance_m', 1000),
        'timing':               parsed_query.get('timing'),
    }
    return find_and_rank_pois(preferences, limit=limit)