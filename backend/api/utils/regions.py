"""
Region detection and management for TakeMeForAWalk.

Covers: Greater Manchester, Merseyside, Cheshire.
Regions are checked in order of specificity — smallest first — so
manchester_city_centre takes priority over greater_manchester, etc.
"""

from typing import Dict, List

REGIONS: Dict[str, Dict] = {
    # --- Manchester ---
    "manchester_city_centre": {
        "name": "Manchester City Centre",
        "bbox": [-2.32, 53.46, -2.19, 53.50],
        "center": [53.4808, -2.2374],
        "description": "Piccadilly, Northern Quarter, Deansgate, Ancoats",
        "color": "#E74C3C",
    },
    "greater_manchester": {
        "name": "Greater Manchester",
        "bbox": [-2.75, 53.33, -1.90, 53.67],
        "center": [53.48, -2.24],
        "description": "All 10 GM boroughs: Bolton, Bury, Manchester, Oldham, "
        "Rochdale, Salford, Stockport, Tameside, Trafford, Wigan",
        "color": "#3498DB",
    },
    # --- Merseyside ---
    "liverpool_city_centre": {
        "name": "Liverpool City Centre",
        "bbox": [-3.02, 53.39, -2.95, 53.43],
        "center": [53.4084, -2.9916],
        "description": "Liverpool waterfront, city centre, Baltic Triangle",
        "color": "#8E44AD",
    },
    "merseyside": {
        "name": "Merseyside",
        "bbox": [-3.15, 53.30, -2.75, 53.55],
        "center": [53.41, -2.99],
        "description": "Liverpool, Wirral, Knowsley, St Helens, Sefton",
        "color": "#9B59B6",
    },
    # --- Cheshire ---
    "cheshire": {
        "name": "Cheshire",
        "bbox": [-2.95, 53.00, -2.00, 53.40],
        "center": [53.19, -2.55],
        "description": "Chester, Warrington, Macclesfield, Crewe, Wilmslow",
        "color": "#27AE60",
    },
    # --- Fallback ---
    "north_west_england": {
        "name": "North West England",
        "bbox": [-3.20, 52.95, -1.50, 53.75],
        "center": [53.45, -2.35],
        "description": "Broad fallback covering all project areas",
        "color": "#95A5A6",
    },
}

# Graph file paths per region.
# City-centre sub-regions share their parent region's graph.
GRAPH_FILES = {
    "greater_manchester": {
        "graphml": "/app/data/walk_greater_manchester.graphml",
        "pickle": "/app/data/walk_greater_manchester.pkl",
    },
    "manchester_city_centre": {
        "graphml": "/app/data/walk_greater_manchester.graphml",
        "pickle": "/app/data/walk_greater_manchester.pkl",
    },
    "merseyside": {
        "graphml": "/app/data/walk_merseyside.graphml",
        "pickle": "/app/data/walk_merseyside.pkl",
    },
    "liverpool_city_centre": {
        "graphml": "/app/data/walk_merseyside.graphml",
        "pickle": "/app/data/walk_merseyside.pkl",
    },
    "cheshire": {
        "graphml": "/app/data/walk_cheshire.graphml",
        "pickle": "/app/data/walk_cheshire.pkl",
    },
    "north_west_england": {
        "graphml": "/app/data/walk_greater_manchester.graphml",
        "pickle": "/app/data/walk_greater_manchester.pkl",
    },
}


# Check order: most specific first, broad fallback last
_REGION_CHECK_ORDER = [
    "manchester_city_centre",
    "liverpool_city_centre",
    "greater_manchester",
    "merseyside",
    "cheshire",
    "north_west_england",
]


def point_in_bbox(lat: float, lon: float, bbox: List[float]) -> bool:
    """Return True if (lat, lon) falls inside bbox [west, south, east, north]."""
    west, south, east, north = bbox
    return west <= lon <= east and south <= lat <= north


def detect_region(lat: float, lon: float) -> str:
    """
    Return the most specific region ID containing (lat, lon).
    Falls back to 'north_west_england' if nothing matches.
    """
    for region_id in _REGION_CHECK_ORDER:
        if point_in_bbox(lat, lon, REGIONS[region_id]["bbox"]):
            return region_id
    return "north_west_england"


def get_region_info(region_id: str) -> Dict:
    """Return config dict for region_id, defaulting to manchester_city_centre."""
    return REGIONS.get(region_id, REGIONS["manchester_city_centre"])


def get_all_regions() -> Dict[str, Dict]:
    return REGIONS.copy()


def get_region_bbox(region_id: str) -> List[float]:
    """Return bbox [west, south, east, north] for region_id."""
    return get_region_info(region_id)["bbox"]


def bbox_to_overpass_query(bbox: List[float]) -> str:
    """
    Convert [west, south, east, north] bbox to Overpass format string.
    """
    west, south, east, north = bbox
    return f"({south},{west},{north},{east})"


def expand_bbox(bbox: List[float], margin_degrees: float = 0.05) -> List[float]:
    """Expand bbox by margin_degrees in each direction."""
    west, south, east, north = bbox
    return [
        west - margin_degrees,
        south - margin_degrees,
        east + margin_degrees,
        north + margin_degrees,
    ]


def calculate_region_area_km2(region_id: str) -> float:
    """Approximate area in km² (accurate enough for UK latitudes)."""
    west, south, east, north = get_region_bbox(region_id)
    lat_km = (north - south) * 111
    lon_km = (east - west) * 69  # ~69 km/degree at 53°N
    return lat_km * lon_km


def get_regions_summary() -> str:
    lines = ["TakeMeForAWalk — Region Coverage", "=" * 60]
    for region_id in _REGION_CHECK_ORDER:
        cfg = REGIONS[region_id]
        area = calculate_region_area_km2(region_id)
        lines += [
            f"\n{region_id.upper()}",
            f"  Name:   {cfg['name']}",
            f"  Desc:   {cfg['description']}",
            f"  Centre: {cfg['center'][0]:.4f}, {cfg['center'][1]:.4f}",
            f"  Area:   ~{area:.0f} km²",
            f"  Bbox:   {cfg['bbox']}",
        ]
    return "\n".join(lines)


if __name__ == "__main__":
    print(get_regions_summary())
