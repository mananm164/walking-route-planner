"""
Discovery Query Parser
Parses natural language queries into structured search parameters.
"""
import re
import logging
import requests as _requests
from datetime import datetime, time as datetime_time
from django.core.cache import cache as django_cache

from api.utils.regions import detect_region, REGIONS
from api.utils.graph_cache import _canonical as _get_canonical
from api.utils.category_embeddings import semantic_category_match

logger = logging.getLogger(__name__)


# NEGATION TRIGGER WORDS
# Span of N words following these is suppressed

NEGATION_TRIGGERS = {
    "without",
    "no",
    "not",
    "avoid",
    "except",
    "excluding",
    "none",
    "never",
    "don't",
    "doesn't",
    "won't",
    "free",
}
NEGATION_SPAN = 4


# TWO-LEVEL SYNONYM ONTOLOGY
# canonical_term → [synonyms / colloquialisms]
# UK English terms are prioritised


CATEGORY_ONTOLOGY = {
    "cafe": [
        "cafe",
        "coffee",
        "coffee shop",
        "coffeehouse",
        "espresso",
        "caff",
        "greasy spoon",
        "tea room",
        "tearoom",
        "tea shop",
        "espresso bar",
        "flat white",
        "cappuccino",
    ],
    "restaurant": [
        "restaurant",
        "dining",
        "food",
        "eatery",
        "diner",
        "bistro",
        "brasserie",
        "trattoria",
        "chippy",
        "chip shop",
        "nosh",
        "grub",
        "takeaway restaurant",
    ],
    "bar": [
        "bar",
        "pub",
        "tavern",
        "brewery",
        "taproom",
        "ale house",
        "boozer",
        "gastropub",
        "free house",
        "real ale",
        "pint",
        "bitter",
        "draft",
        "draught",
    ],
    "park": [
        "park",
        "garden",
        "green space",
        "outdoor space",
        "nature",
        "recreation ground",
        "playing field",
        "common",
        "heath",
        "woodland",
        "woods",
        "forest",
        "meadow",
        "green",
    ],
    "museum": [
        "museum",
        "gallery",
        "art",
        "exhibition",
        "cultural center",
        "cultural centre",
        "heritage",
        "historic",
        "history",
        "art gallery",
        "science museum",
    ],
    "gym": [
        "gym",
        "fitness",
        "workout",
        "exercise",
        "leisure centre",
        "leisure center",
        "sports centre",
        "sports center",
        "swimming",
        "pool",
        "yoga",
        "pilates",
    ],
    "library": [
        "library",
        "bookstore",
        "books",
        "bookshop",
    ],
    "shopping": [
        "shop",
        "store",
        "shopping",
        "retail",
        "mall",
        "market",
        "high street",
        "boutique",
        "arcade",
    ],
    "entertainment": [
        "cinema",
        "theater",
        "theatre",
        "movie",
        "entertainment",
        "nightclub",
        "club",
        "comedy",
        "gig venue",
        "concert",
        "bowling",
        "bingo",
        "film",
    ],
}

CATEGORY_CONFIDENCE = {
    "exact_phrase": 0.95,
    "single_word": 0.80,
    "activity_inferred": 0.55,
    "compound_resolved": 0.98,
}

# Flat reverse mapping: term -> (canonical, confidence_tier)
KEYWORD_TO_CATEGORY = {}
for _canon, _synonyms in CATEGORY_ONTOLOGY.items():
    for _syn in _synonyms:
        _tier = "exact_phrase" if " " in _syn else "single_word"
        KEYWORD_TO_CATEGORY[_syn.lower()] = (_canon, _tier)


# ATTRIBUTE MAPPING


ATTRIBUTE_KEYWORDS = {
    "wifi": ["wifi", "wi-fi", "internet", "wireless", "broadband"],
    "outdoor": [
        "outdoor",
        "patio",
        "terrace",
        "garden seating",
        "outside",
        "al fresco",
        "alfresco",
        "open air",
        "open-air",
    ],
    "quiet": ["quiet", "peaceful", "calm", "silent", "tranquil", "relaxed"],
    "live_music": [
        "live music",
        "music",
        "band",
        "performance",
        "gig",
        "open mic",
        "live band",
        "jazz",
    ],
    "dog_friendly": [
        "dog friendly",
        "pet friendly",
        "dogs allowed",
        "pets welcome",
        "dog-friendly",
    ],
    "accessible": [
        "accessible",
        "wheelchair",
        "disability friendly",
        "disabled access",
    ],
    "vegetarian": [
        "vegetarian",
        "vegan",
        "plant based",
        "plant-based",
        "veggie",
    ],
    "late_night": ["late night", "open late", "late", "night time", "after midnight"],
    "breakfast": ["breakfast", "brunch", "morning coffee"],
    "lunch": ["lunch", "lunchtime"],
    "dinner": ["dinner", "supper", "evening meal"],
    "takeaway": ["takeaway", "takeout", "to go", "collection"],
    "child_friendly": [
        "child friendly",
        "family friendly",
        "kids",
        "children",
        "family-friendly",
        "child-friendly",
    ],
    "sports": ["sport", "sports", "match", "game", "football", "rugby"],
}

KEYWORD_TO_ATTRIBUTE = {}
for _attr, _kws in ATTRIBUTE_KEYWORDS.items():
    for _kw in _kws:
        KEYWORD_TO_ATTRIBUTE[_kw.lower()] = _attr


# COMPOUND PHRASE TABLE
#
# Multi-word concepts that cannot be reliably decomposed into
# separate category + attribute lookups.
#
# Each entry maps a phrase → dict with any of:
#   categories    list[str]   — POI categories to add
#   attributes    list[str]   — attributes to add
#   route_feature str         — e.g. 'canal', 'river', 'park_path'
#   area_hint     str         — canonical area name
COMPOUND_PHRASES = {
    # Food & drink combos
    "beer garden": {"categories": ["bar"], "attributes": ["outdoor"]},
    "beer gardens": {"categories": ["bar"], "attributes": ["outdoor"]},
    "pub garden": {"categories": ["bar"], "attributes": ["outdoor"]},
    "pub gardens": {"categories": ["bar"], "attributes": ["outdoor"]},
    "rooftop bar": {"categories": ["bar"], "attributes": ["outdoor"]},
    "cocktail bar": {"categories": ["bar"]},
    "craft beer": {"categories": ["bar"]},
    "craft ale": {"categories": ["bar"]},
    "wine bar": {"categories": ["bar"]},
    "coffee shop": {"categories": ["cafe"]},
    "tea room": {"categories": ["cafe"]},
    "brunch spot": {"categories": ["cafe", "restaurant"], "attributes": ["breakfast"]},
    "eat breakfast": {
        "categories": ["cafe", "restaurant"],
        "attributes": ["breakfast"],
    },
    "grab breakfast": {
        "categories": ["cafe", "restaurant"],
        "attributes": ["breakfast"],
    },
    "places to eat": {"categories": ["restaurant", "cafe"]},
    "somewhere to eat": {"categories": ["restaurant", "cafe"]},
    "get food": {"categories": ["restaurant", "cafe"]},
    "grab food": {"categories": ["restaurant", "cafe"]},
    "grab lunch": {"categories": ["restaurant", "cafe"], "attributes": ["lunch"]},
    "grab dinner": {"categories": ["restaurant"], "attributes": ["dinner"]},
    "eat lunch": {"categories": ["restaurant", "cafe"], "attributes": ["lunch"]},
    "eat dinner": {"categories": ["restaurant", "cafe"], "attributes": ["dinner"]},
    "get breakfast": {
        "categories": ["cafe", "restaurant"],
        "attributes": ["breakfast"],
    },
    "get lunch": {"categories": ["restaurant", "cafe"], "attributes": ["lunch"]},
    "get dinner": {"categories": ["restaurant", "cafe"], "attributes": ["dinner"]},
    "breakfast spot": {
        "categories": ["cafe", "restaurant"],
        "attributes": ["breakfast"],
    },
    "lunch spot": {"categories": ["restaurant", "cafe"], "attributes": ["lunch"]},
    "dinner spot": {"categories": ["restaurant", "cafe"], "attributes": ["dinner"]},
    "dog friendly pub": {"categories": ["bar"], "attributes": ["dog_friendly"]},
    "sports bar": {"categories": ["bar"], "attributes": ["sports"]},
    # Linear / waterway features
    "along the canal": {"route_feature": "canal"},
    "by the canal": {"route_feature": "canal"},
    "canal walk": {"route_feature": "canal"},
    "canal path": {"route_feature": "canal"},
    "canal side": {"route_feature": "canal"},
    "canalside": {"route_feature": "canal"},
    "along the towpath": {"route_feature": "canal"},
    "towpath walk": {"route_feature": "canal"},
    "along the river": {"route_feature": "river"},
    "by the river": {"route_feature": "river"},
    "riverside walk": {"route_feature": "river"},
    "river path": {"route_feature": "river"},
    "waterfront walk": {"route_feature": "waterfront"},
    "along the quay": {"route_feature": "waterfront"},
    # Green space combos
    "green space": {"categories": ["park"]},
    "open space": {"categories": ["park"]},
    "nature reserve": {"categories": ["park"]},
    "dog walk": {"categories": ["park"], "attributes": ["dog_friendly"]},
    #  Named area hints
    "city centre": {"area_hint": "city centre"},
    "city center": {"area_hint": "city centre"},
    "town centre": {"area_hint": "town centre"},
    "town center": {"area_hint": "town centre"},
    # Greater Manchester districts
    "northern quarter": {"area_hint": "northern quarter"},
    "salford quays": {"area_hint": "salford quays", "route_feature": "waterfront"},
    "media city": {"area_hint": "media city uk"},
    "ancoats": {"area_hint": "ancoats"},
    "deansgate": {"area_hint": "deansgate"},
    "spinningfields": {"area_hint": "spinningfields"},
    "salford": {"area_hint": "salford"},
    "piccadilly gardens": {"area_hint": "piccadilly gardens"},
    "piccadilly": {"area_hint": "piccadilly gardens"},
    "castlefield": {"area_hint": "castlefield"},
    "didsbury": {"area_hint": "didsbury"},
    "chorlton": {"area_hint": "chorlton"},
    "fallowfield": {"area_hint": "fallowfield"},
    "hulme": {"area_hint": "hulme"},
    "oxford road": {"area_hint": "oxford road manchester"},
    "rusholme": {"area_hint": "rusholme"},
    "withington": {"area_hint": "withington"},
    "levenshulme": {"area_hint": "levenshulme"},
    "stretford": {"area_hint": "stretford"},
    "stockport": {"area_hint": "stockport"},
    "oldham": {"area_hint": "oldham"},
    "bolton": {"area_hint": "bolton"},
    "wigan": {"area_hint": "wigan"},
    "bury": {"area_hint": "bury"},
    "rochdale": {"area_hint": "rochdale"},
    # Liverpool districts
    "albert dock": {"area_hint": "albert dock", "route_feature": "waterfront"},
    "ropewalks": {"area_hint": "ropewalks"},
    "baltic triangle": {"area_hint": "baltic triangle"},
    "bold street": {"area_hint": "bold street"},
    "waterfront": {"area_hint": "liverpool waterfront", "route_feature": "waterfront"},
    "lime street": {"area_hint": "lime street liverpool"},
    "toxteth": {"area_hint": "toxteth"},
    "wavertree": {"area_hint": "wavertree"},
    "woolton": {"area_hint": "woolton"},
    "allerton": {"area_hint": "allerton liverpool"},
    "childwall": {"area_hint": "childwall"},
    "kensington": {"area_hint": "kensington liverpool"},
    # ---- Activity-rich combos ----
    "family friendly": {"attributes": ["child_friendly"]},
    "kid friendly": {"attributes": ["child_friendly"]},
    "late night": {"attributes": ["late_night"]},
    "open mic": {"categories": ["bar"], "attributes": ["live_music"]},
}

# Pre-sort by phrase length (longest first) for greedy matching.
_SORTED_COMPOUND_PHRASES = sorted(COMPOUND_PHRASES.keys(), key=len, reverse=True)

# ACTIVITY MAPPING

ACTIVITY_KEYWORDS = {
    "work": [
        "work",
        "working",
        "study",
        "studying",
        "laptop",
        "remote",
        "coding",
        "writing",
        "freelance",
    ],
    "reading": ["read", "reading", "book", "novel"],
    "meeting": ["meet", "meeting", "catch up", "date", "interview"],
    "exercise": ["exercise", "workout", "run", "jog", "cycle"],
    "relax": ["relax", "chill", "unwind", "rest", "sit", "hang out"],
    "socialize": [
        "socialize",
        "socialise",
        "hangout",
        "friends",
        "mates",
        "lads",
        "girls",
    ],
}

KEYWORD_TO_ACTIVITY = {}
for _act, _kws in ACTIVITY_KEYWORDS.items():
    for _kw in _kws:
        KEYWORD_TO_ACTIVITY[_kw.lower()] = _act


# TIMING KEYWORDS

TIMING_KEYWORDS = {
    "now": ["now", "open now", "currently open"],
    "morning": ["morning", "breakfast"],
    "lunch": ["lunch", "noon", "midday"],
    "afternoon": ["afternoon"],
    "evening": ["evening", "dinner"],
    "night": ["night", "late night"],
    "today": ["today"],
    "weekend": ["weekend", "saturday", "sunday"],
}


# DISTANCE PATTERNS
DISTANCE_PATTERNS = [
    (r"within (\d+)\s*(?:m|meter|meters|metre|metres)", lambda m: int(m.group(1))),
    (
        r"within (\d+)\s*(?:km|kilometer|kilometers|kilometre|kilometres)",
        lambda m: int(m.group(1)) * 1000,
    ),
    (r"(\d+)\s*(?:min|minute|minutes) walk", lambda m: int(m.group(1)) * 80),
    (r"nearby", lambda m: 500),
    (r"close by", lambda m: 500),
    (r"close", lambda m: 500),
    (r"near me", lambda m: 500),
]


# AREA CONSTRAINT PATTERNS
# Captures named district / neighbourhood expressions.
# The captured group becomes the Nominatim geocoding query.
# Ordered most-specific first.
AREA_PATTERNS = [
    # "in the northern quarter", "in the city centre area"
    r"\bin (?:the )?([a-z][a-z\s\-\']{2,30}?)(?:\s*$|\s+(?:area|district|neighbourhood|neighborhood|ward))",
    # "near Salford", "near the canal"
    r"\bnear (?:the )?([a-z][a-z\s\-\']{2,25})(?:\s*$|\s+(?:area|district))",
    # "around Didsbury"
    r"\baround (?:the )?([a-z][a-z\s\-\']{2,25})",
    # plain "in Didsbury" (simpler fallback, case-insensitive because already lowercased)
    r"\bin ([a-z][a-z\s\-]{2,25})(?:\s|$)",
]

# Stop-words that should NOT be geocoded as area constraints.
AREA_STOPWORDS = {
    "the",
    "a",
    "an",
    "here",
    "me",
    "us",
    "my",
    "our",
    "morning",
    "afternoon",
    "evening",
    "night",
    "day",
    "weekend",
    "area",
    "district",
    "neighbourhood",
    "neighborhood",
    "there",
    "this",
    "that",
    "somewhere",
    "time",
    "minutes",
    "hours",
    "walking distance",
}


# VIA-POINT / DESTINATION PATTERNS
# Detects an explicit destination for one-way route generation.


VIA_PATTERNS = [
    # "walk to Salford" / "walking to Deansgate"
    # Negative lookahead (?!a |an |the ) prevents "walk to a pub" from being
    # treated as a destination — articles signal a category, not a place name.
    r"\bwalk(?:ing)? to (?!a |an |the )([a-z][a-z\s\-\']{2,30})",
    r"\bpassing (?:through|via|by) ([a-z][a-z\s\-\']{2,25})",
    r"\bheading (?:towards?|to) ([a-z][a-z\s\-\']{2,25})",
    r"\bgoing (?:to|towards?) ([a-z][a-z\s\-\']{2,25})",
    r"\bon (?:my|the) way to ([a-z][a-z\s\-\']{2,25})",
    r"\bending (?:at|in|near) ([a-z][a-z\s\-\']{2,25})",
]

# "cafes from [start] to [destination]" — captures destination only
FROM_TO_PATTERN = (
    r"\bfrom\s+(?:[a-z][a-z\s\-\']{0,30}?)\s+to\s+([a-z][a-z\s\-\']{2,25})"
)


# LINEAR FEATURE KEYWORDS
# Single-word fallback for waterways / paths not caught by the
# compound phrase table above.


LINEAR_FEATURE_KEYWORDS = {
    "canal": ["canal", "towpath", "bridgewater", "rochdale canal", "ashton canal"],
    "river": ["river", "riverside", "irwell", "medlock", "mersey"],
    "park_path": ["park path", "through the park", "via the park"],
    "waterfront": ["waterfront", "quay", "quayside", "harbour"],
}

KEYWORD_TO_FEATURE = {}
for _feat, _kws in LINEAR_FEATURE_KEYWORDS.items():
    for _kw in _kws:
        KEYWORD_TO_FEATURE[_kw.lower()] = _feat
_SORTED_FEATURE_KEYWORDS = sorted(KEYWORD_TO_FEATURE.keys(), key=len, reverse=True)


# SPELL TOLERANCE — Levenshtein distance
def _levenshtein(s1: str, s2: str) -> int:
    """
    Compute Levenshtein edit distance between two strings.
    """
    if len(s1) < len(s2):
        return _levenshtein(s2, s1)
    if not s2:
        return len(s1)
    prev = list(range(len(s2) + 1))
    for i, c1 in enumerate(s1):
        curr = [i + 1]
        for j, c2 in enumerate(s2):
            cost = 0 if c1 == c2 else 1
            curr.append(min(prev[j + 1] + 1, curr[j] + 1, prev[j] + cost))
        prev = curr
    return prev[-1]


_FUZZY_TARGETS = {}
for _canon, _syns in CATEGORY_ONTOLOGY.items():
    for _s in _syns:
        if " " not in _s:
            _FUZZY_TARGETS[_s.lower()] = (_canon, "category")
for _attr, _kws in ATTRIBUTE_KEYWORDS.items():
    for _kw in _kws:
        if " " not in _kw:
            _FUZZY_TARGETS[_kw.lower()] = (_attr, "attribute")


def _fuzzy_match(token: str, max_distance: int = 2):
    """
    Find the closest known term to token within max_distance edits.
    Returns (canonical, slot_type, distance) or None.
    """
    if len(token) < 5:
        return None
    best = None
    best_dist = max_distance + 1
    for target, (canonical, slot_type) in _FUZZY_TARGETS.items():
        d = _levenshtein(token, target)
        if d < best_dist:
            best_dist = d
            best = (canonical, slot_type, d)
    return best if best_dist <= max_distance else None


# Pre-compile word-boundary patterns for every keyword so that
# single-word terms like "eat" do not match inside "seating" or "great",
# and "wi" does not match inside "with".
_WORD_BOUNDARY_CACHE: dict = {}


def _keyword_present(keyword: str, text: str) -> bool:
    """
    Return True iff keyword appears in text as a whole word (or phrase).
    """
    import re as _re

    if " " in keyword:
        return keyword in text
    if keyword not in _WORD_BOUNDARY_CACHE:
        _WORD_BOUNDARY_CACHE[keyword] = _re.compile(
            r"(?<![a-z\-])" + _re.escape(keyword) + r"(?:s|es|ing|ed|er)?(?![a-z\-])",
            _re.IGNORECASE,
        )
    return bool(_WORD_BOUNDARY_CACHE[keyword].search(text))


# NEGATION DETECTION
def _find_negated_positions(tokens: list) -> set:
    """
    Return the set of token indices that fall within a negation span.
    """
    negated = set()
    for i, token in enumerate(tokens):
        if token.lower() in NEGATION_TRIGGERS:
            for j in range(i + 1, min(i + 1 + NEGATION_SPAN, len(tokens))):
                negated.add(j)
    return negated


# AREA GEOCODING HELPER
def _geocode_area(place_name: str, context: str = "Manchester, UK") -> dict | None:
    """
    Geocode a named area / district to a centroid + radius_m.

    Uses Django's cache (Redis) with a 24-hour TTL so repeated queries
    for the same district hit the cache rather than Nominatim.

    Returns:
        { 'name': str, 'lat': float, 'lon': float, 'radius_m': int }
        or None if geocoding fails.
    """
    query = f"{place_name}, {context}"
    cache_key = f"area_constraint:{place_name.lower().replace(' ', '_')}"

    # Try cache first
    try:
        cached = django_cache.get(cache_key)
        if cached is not None:
            return cached
        _cache = django_cache
    except Exception:
        _cache = None

    try:
        r = _requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={
                "q": query,
                "format": "jsonv2",
                "limit": "1",
                "addressdetails": "1",
                "countrycodes": "gb",
            },
            headers={"User-Agent": "TakeMeForAWalk/1.0 (student project)"},
            timeout=5,
        )
        r.raise_for_status()
        results = r.json()
        if not results:
            logger.debug(f"[area_geocode] No results for '{query}'")
            return None

        hit = results[0]
        place_type = hit.get("type", "")
        osm_class = hit.get("class", "")

        if place_type in ("suburb", "neighbourhood", "quarter", "residential"):
            radius_m = 800
        elif place_type in ("city", "town", "municipality"):
            radius_m = 3000
        elif place_type in ("village", "hamlet", "locality"):
            radius_m = 600
        elif osm_class == "amenity":
            radius_m = 200
        else:
            radius_m = 1200

        result = {
            "name": hit.get("display_name", place_name).split(",")[0],
            "lat": float(hit["lat"]),
            "lon": float(hit["lon"]),
            "radius_m": radius_m,
        }

        if _cache:
            try:
                _cache.set(cache_key, result, 86400)
            except Exception:
                pass

        logger.debug(f"[area_geocode] '{place_name}' → {result}")
        return result

    except Exception as exc:
        logger.warning(f"[area_geocode] Failed for '{place_name}': {exc}")
        return None


# MAIN PARSER


def parse_discovery_query(
    query_text: str, lat: float = None, lon: float = None
) -> dict:
    """
    Parse a natural language query into structured search parameters.

    Returns a dict
    """
    if not query_text:
        return None

    query_lower = query_text.lower().strip()
    tokens = query_lower.split()

    # Derive geocoding context from user coordinates
    geocode_context = "Manchester, UK"  # default
    if lat is not None and lon is not None:
        try:
            region = detect_region(lat, lon)
            canonical = _get_canonical(region)
            region_name = REGIONS.get(canonical, REGIONS.get(region, {})).get(
                "name", "Manchester"
            )
            _REGION_GEOCODE_CONTEXT = {
                "Greater Manchester": "Manchester, UK",
                "Merseyside": "Liverpool, UK",
                "Cheshire": "Chester, UK",
                "Peak District": "Peak District, UK",
                "North West England": "North West England, UK",
            }
            geocode_context = _REGION_GEOCODE_CONTEXT.get(
                region_name, f"{region_name}, UK"
            )
        except Exception:
            pass  # fall back to Manchester default
    negated_positions = _find_negated_positions(tokens)

    result = {
        "categories": [],
        "negated_categories": [],
        "attributes": [],
        "negated_attributes": [],
        "activities": [],
        "timing": None,
        "max_distance_m": None,
        "query_text": query_text,
        "intent": "discover",
        "confidence": 0.0,
        "matched_terms": [],
        "fuzzy_corrections": [],
        "route_feature": None,
        "area_constraint": None,
        "destination": None,
        "compound_matches": [],
    }

    def _match_is_negated(keyword: str) -> bool:
        """Return True if every occurrence of keyword's first token is negated."""
        first_token = keyword.split()[0]
        positions = [i for i, t in enumerate(tokens) if t == first_token]
        if not positions:
            return False
        return all(p in negated_positions for p in positions)

    # STEP 1: Compound phrase extraction
    #
    # Phrases are matched longest-first against query_lower.
    # Matched text is blanked in working_query so downstream passes do
    # not double-count.  This is the key fix for queries like "beer
    # gardens near me" and "walk along the canal".
    working_query = query_lower

    for phrase in _SORTED_COMPOUND_PHRASES:
        if not _keyword_present(phrase, working_query):
            continue

        mapping = COMPOUND_PHRASES[phrase]
        negated = _match_is_negated(phrase)

        for cat in mapping.get("categories", []):
            target = result["negated_categories"] if negated else result["categories"]
            if cat not in target:
                target.append(cat)

        for attr in mapping.get("attributes", []):
            target = result["negated_attributes"] if negated else result["attributes"]
            if attr not in target:
                target.append(attr)

        if "route_feature" in mapping and result["route_feature"] is None:
            result["route_feature"] = mapping["route_feature"]

        result["compound_matches"].append(
            {
                "phrase": phrase,
                "mapping": mapping,
                "negated": negated,
            }
        )
        result["matched_terms"].append(
            {
                "input": phrase,
                "resolved": str(mapping),
                "slot": "compound",
                "confidence": CATEGORY_CONFIDENCE["compound_resolved"],
                "negated": negated,
            }
        )

        # Blank the matched span so token-level passes skip it
        working_query = working_query.replace(phrase, " " * len(phrase))

    # STEP 2: Category extraction (phrase-first, then single-token)
    sorted_cat_keywords = sorted(KEYWORD_TO_CATEGORY.keys(), key=len, reverse=True)
    matched_cat_terms = set()

    for keyword in sorted_cat_keywords:
        if not _keyword_present(keyword, working_query):
            continue
        canonical, tier = KEYWORD_TO_CATEGORY[keyword]
        confidence = CATEGORY_CONFIDENCE[tier]
        negated = _match_is_negated(keyword)
        target_list = result["negated_categories"] if negated else result["categories"]
        if canonical not in target_list:
            target_list.append(canonical)
            result["matched_terms"].append(
                {
                    "input": keyword,
                    "resolved": canonical,
                    "slot": "category",
                    "confidence": confidence,
                    "negated": negated,
                }
            )
            matched_cat_terms.update(keyword.split())

    # STEP 3: Attribute extraction
    sorted_attr_keywords = sorted(KEYWORD_TO_ATTRIBUTE.keys(), key=len, reverse=True)

    for keyword in sorted_attr_keywords:
        if not _keyword_present(keyword, working_query):
            continue
        attribute = KEYWORD_TO_ATTRIBUTE[keyword]
        confidence = CATEGORY_CONFIDENCE[
            "exact_phrase" if " " in keyword else "single_word"
        ]
        negated = _match_is_negated(keyword)
        target_list = result["negated_attributes"] if negated else result["attributes"]
        if attribute not in target_list:
            target_list.append(attribute)
            result["matched_terms"].append(
                {
                    "input": keyword,
                    "resolved": attribute,
                    "slot": "attribute",
                    "confidence": confidence,
                    "negated": negated,
                }
            )

    # STEP 4: Activity extraction
    sorted_act_keywords = sorted(KEYWORD_TO_ACTIVITY.keys(), key=len, reverse=True)
    for keyword in sorted_act_keywords:
        if not _keyword_present(keyword, working_query):
            continue
        activity = KEYWORD_TO_ACTIVITY[keyword]
        if activity not in result["activities"]:
            result["activities"].append(activity)
            result["matched_terms"].append(
                {
                    "input": keyword,
                    "resolved": activity,
                    "slot": "activity",
                    "confidence": 0.75,
                    "negated": False,
                }
            )

    # STEP 5: Linear feature extraction
    # Single-word fallback for waterway / path terms not already caught
    # by compound phrase table.  Runs on original query_lower.
    if result["route_feature"] is None:
        for keyword in _SORTED_FEATURE_KEYWORDS:
            if _keyword_present(keyword, query_lower):
                result["route_feature"] = KEYWORD_TO_FEATURE[keyword]
                result["matched_terms"].append(
                    {
                        "input": keyword,
                        "resolved": result["route_feature"],
                        "slot": "route_feature",
                        "confidence": 0.90,
                        "negated": False,
                    }
                )
                break

    # STEP 6: Spell-tolerance fallback (Levenshtein)
    # Only tokens that produced no extraction yet.
    already_matched = {m["input"] for m in result["matched_terms"]}
    tokens_from_working = working_query.split()

    for i, token in enumerate(tokens_from_working):
        if token in already_matched or len(token) < 4:
            continue

        fuzzy = _fuzzy_match(token, max_distance=2)
        if fuzzy is None:
            continue

        canonical, slot_type, edit_distance = fuzzy
        fuzzy_confidence = 0.70 - (edit_distance * 0.15)
        negated = i in negated_positions

        if slot_type == "category":
            target_list = (
                result["negated_categories"] if negated else result["categories"]
            )
            if canonical not in target_list:
                target_list.append(canonical)
                result["matched_terms"].append(
                    {
                        "input": token,
                        "resolved": canonical,
                        "slot": "category",
                        "confidence": fuzzy_confidence,
                        "negated": negated,
                    }
                )
                result["fuzzy_corrections"].append(
                    {
                        "input": token,
                        "corrected": canonical,
                        "distance": edit_distance,
                    }
                )
        elif slot_type == "attribute":
            target_list = (
                result["negated_attributes"] if negated else result["attributes"]
            )
            if canonical not in target_list:
                target_list.append(canonical)
                result["matched_terms"].append(
                    {
                        "input": token,
                        "resolved": canonical,
                        "slot": "attribute",
                        "confidence": fuzzy_confidence,
                        "negated": negated,
                    }
                )
                result["fuzzy_corrections"].append(
                    {
                        "input": token,
                        "corrected": canonical,
                        "distance": edit_distance,
                    }
                )

    # STEP 7: Timing extraction
    for timing, keywords in TIMING_KEYWORDS.items():
        for keyword in keywords:
            if keyword in query_lower:
                result["timing"] = timing
                break
        if result["timing"]:
            break

    # STEP 8: Distance extraction
    for pattern, extractor in DISTANCE_PATTERNS:
        match = re.search(pattern, query_lower)
        if match:
            result["max_distance_m"] = extractor(match)
            break

    # STEP 9: Area constraint extraction + geocoding
    area_candidate = None

    for cm in result["compound_matches"]:
        if "area_hint" in cm.get("mapping", {}):
            area_candidate = cm["mapping"]["area_hint"]
            break

    if area_candidate is None:
        for pattern in AREA_PATTERNS:
            m = re.search(pattern, query_lower)
            if m:
                candidate = m.group(1).strip().rstrip(".,!?")
                if candidate and candidate not in AREA_STOPWORDS and len(candidate) > 2:
                    area_candidate = candidate
                    break

    if area_candidate:
        geocoded = _geocode_area(area_candidate, context=geocode_context)
        if geocoded:
            result["area_constraint"] = geocoded
            result["matched_terms"].append(
                {
                    "input": area_candidate,
                    "resolved": f"area:{geocoded['name']}",
                    "slot": "area_constraint",
                    "confidence": 0.85,
                    "negated": False,
                }
            )

    # STEP 10: Via-point / destination detection
    destination_candidate = None

    m = re.search(FROM_TO_PATTERN, query_lower)
    if m:
        destination_candidate = m.group(1).strip()

    if destination_candidate is None:
        for pattern in VIA_PATTERNS:
            m = re.search(pattern, query_lower)
            if m:
                destination_candidate = m.group(1).strip().rstrip(".,!?")
                break

    if destination_candidate and destination_candidate not in AREA_STOPWORDS:
        geocoded_dest = _geocode_area(destination_candidate, context=geocode_context)
        if geocoded_dest:
            result["destination"] = {
                "name": geocoded_dest["name"],
                "lat": geocoded_dest["lat"],
                "lon": geocoded_dest["lon"],
            }
            result["matched_terms"].append(
                {
                    "input": destination_candidate,
                    "resolved": f"destination:{geocoded_dest['name']}",
                    "slot": "destination",
                    "confidence": 0.80,
                    "negated": False,
                }
            )

    # STEP 11: Overall confidence
    positive_terms = [m for m in result["matched_terms"] if not m.get("negated")]
    if positive_terms:
        result["confidence"] = round(
            sum(m["confidence"] for m in positive_terms) / len(positive_terms), 3
        )
    else:
        result["confidence"] = 0.0

    # STEP 11b: Semantic category fallback
    if (
        not result["categories"]
        and not result["route_feature"]
        and not result["destination"]
    ):
        try:
            semantic_cats = semantic_category_match(query_text, top_k=3, threshold=0.30)
            if semantic_cats:
                result["categories"] = semantic_cats
                result["semantic_fallback"] = True  # flag for logging/evaluation
        except Exception:
            pass  # never block the parser — graceful degradation

    # STEP 12: Intent classification
    if result["destination"]:
        result["intent"] = "one_way"
    elif result["route_feature"]:
        result["intent"] = "linear_feature"
    elif result["categories"] or result["attributes"]:
        result["intent"] = "discover"
    else:
        result["intent"] = "explore"

    return result


# ENRICHMENT — activity-based category suggestions
def get_time_range_for_timing(timing: str):
    """Convert timing keyword to (start_time, end_time) tuple."""
    now = datetime.now()
    if timing == "now":
        return (now.time(), None)
    elif timing == "morning":
        return (datetime_time(6, 0), datetime_time(12, 0))
    elif timing == "lunch":
        return (datetime_time(11, 30), datetime_time(14, 30))
    elif timing == "afternoon":
        return (datetime_time(12, 0), datetime_time(17, 0))
    elif timing == "evening":
        return (datetime_time(17, 0), datetime_time(22, 0))
    elif timing == "night":
        return (datetime_time(20, 0), datetime_time(23, 59))
    else:
        return (None, None)


def suggest_category_from_activity(activity: str) -> list:
    """Return suggested POI categories for a given activity."""
    activity_to_categories = {
        "work": ["cafe", "library"],
        "reading": ["library", "cafe", "park"],
        "meeting": ["cafe", "restaurant", "bar"],
        "exercise": ["park", "gym"],
        "relax": ["park"],
        "socialize": ["bar", "cafe", "restaurant"],
    }
    return activity_to_categories.get(activity, [])


def enrich_query_with_suggestions(parsed_query: dict) -> dict:
    """
    Enrich a parsed query with suggested categories inferred from activities
    and attributes.

    Also propagates area_constraint into max_distance_m so downstream
    POI search uses the geocoded radius when no explicit distance was given.
    """
    suggested = set()

    for activity in parsed_query.get("activities", []):
        suggested.update(suggest_category_from_activity(activity))

    attrs = parsed_query.get("attributes", [])
    if "wifi" in attrs:
        suggested.update(["cafe", "library"])
    if "outdoor" in attrs:
        if not existing.intersection({"bar", "cafe", "restaurant"}):
            suggested.update(["cafe", "restaurant"])
    if "quiet" in attrs:
        suggested.update(["library", "park"])
    if "live_music" in attrs:
        suggested.update(["bar", "restaurant"])
    if "child_friendly" in attrs:
        suggested.update(["park", "cafe", "restaurant"])
    if "breakfast" in attrs:
        suggested.update(["cafe", "restaurant"])
    if "lunch" in attrs:
        suggested.update(["restaurant", "cafe"])
    if "dinner" in attrs:
        suggested.update(["restaurant", "bar"])

    existing = set(parsed_query.get("categories", []))
    negated = set(parsed_query.get("negated_categories", []))
    suggested = suggested - existing - negated

    for cat in suggested:
        parsed_query["matched_terms"].append(
            {
                "input": "(inferred)",
                "resolved": cat,
                "slot": "category",
                "confidence": CATEGORY_CONFIDENCE["activity_inferred"],
                "negated": False,
            }
        )

    parsed_query["suggested_categories"] = list(suggested)

    # Propagate area constraint radius into max_distance_m if not already set
    area = parsed_query.get("area_constraint")
    if area and parsed_query.get("max_distance_m") is None:
        parsed_query["max_distance_m"] = area["radius_m"]

    return parsed_query


# CONVENIENCE: apply area_constraint to a preferences dict


def apply_area_constraint(parsed_query: dict, preferences: dict) -> dict:
    """
    If parsed_query contains an area_constraint, override reference_point
    and max_distance_m in preferences so POI search is centred on the
    geocoded district rather than the user's GPS location.

    Args:
        parsed_query:  Output of parse_discovery_query()
        preferences:   Dict being assembled for find_and_rank_pois()

    Returns:
        Updated preferences dict (mutated in-place and returned).
    """
    area = parsed_query.get("area_constraint")
    if area:
        preferences["reference_point"] = (area["lat"], area["lon"])
        preferences["max_distance_m"] = area["radius_m"]
        logger.debug(
            f"[parser] Area constraint applied: {area['name']} "
            f"({area['lat']:.4f}, {area['lon']:.4f}) r={area['radius_m']}m"
        )
    return preferences
