"""
Geometry utilities for POI corridor queries.
"""

from typing import List, Tuple
from django.contrib.gis.geos import LineString, Point
import math


def calculate_linestring_length_m(ls: LineString) -> float:
    """
    Calculate approximate length of LineString in meters.
    Uses simple Haversine for each segment.
    """
    coords = list(ls.coords)
    total_m = 0.0

    for i in range(len(coords) - 1):
        lon1, lat1 = coords[i]
        lon2, lat2 = coords[i + 1]
        total_m += haversine_m(lat1, lon1, lat2, lon2)

    return total_m


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """
    Calculate distance between two points in meters using Haversine formula.
    """
    R = 6371000  # Earth radius in meters

    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)

    a = (
        math.sin(delta_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2
    )

    c = 2 * math.asin(math.sqrt(a))

    return R * c


def segment_linestring(
    ls: LineString, segment_length_m: float = 500.0, overlap_m: float = 50.0
) -> List[LineString]:
    """
    Split a LineString into overlapping segments.

    Args:
        ls: LineString to segment
        segment_length_m: Target length of each segment in meters
        overlap_m: Overlap between segments to avoid missing POIs at boundaries

    Returns:
        List of LineString segments

    Strategy:
        1. Calculate total route length
        2. If < segment_length_m, return original
        3. Otherwise, split into ~segment_length_m chunks with overlap
        4. Use coordinate interpolation to create smooth segments
    """
    coords = list(ls.coords)

    if len(coords) < 2:
        return [ls]

    # Calculate cumulative distances along the route
    cumulative_distances = [0.0]
    for i in range(len(coords) - 1):
        lon1, lat1 = coords[i]
        lon2, lat2 = coords[i + 1]
        segment_dist = haversine_m(lat1, lon1, lat2, lon2)
        cumulative_distances.append(cumulative_distances[-1] + segment_dist)

    total_length = cumulative_distances[-1]

    # If route is short, no need to segment
    if total_length <= segment_length_m:
        return [ls]

    # Calculate segment boundaries
    segments = []
    step_size = segment_length_m - overlap_m  # Effective step between segment starts

    current_start = 0.0
    while current_start < total_length:
        segment_end = min(current_start + segment_length_m, total_length)

        # Extract coordinates for this segment
        segment_coords = extract_segment_coords(
            coords, cumulative_distances, current_start, segment_end
        )

        if len(segment_coords) >= 2:
            segments.append(LineString(segment_coords, srid=4326))

        # Move to next segment start
        current_start += step_size

        # Break if we've covered the whole route
        if segment_end >= total_length:
            break

    return segments


def extract_segment_coords(
    coords: List[Tuple[float, float]],
    cumulative_distances: List[float],
    start_m: float,
    end_m: float,
) -> List[Tuple[float, float]]:
    """
    Extract coordinates between start_m and end_m along the route.
    Interpolates intermediate points if needed.
    """
    segment_coords = []

    for i in range(len(coords) - 1):
        dist_start = cumulative_distances[i]
        dist_end = cumulative_distances[i + 1]

        # Check if this edge intersects our segment
        if dist_end < start_m:
            continue  # Before our segment
        if dist_start > end_m:
            break  # After our segment

        # Add start point if this is the first edge in segment
        if dist_start >= start_m and len(segment_coords) == 0:
            segment_coords.append(coords[i])

        # Interpolate start point if needed
        elif dist_start < start_m < dist_end and len(segment_coords) == 0:
            frac = (start_m - dist_start) / (dist_end - dist_start)
            interp_coord = interpolate_point(coords[i], coords[i + 1], frac)
            segment_coords.append(interp_coord)

        # Add end point
        if dist_end <= end_m:
            segment_coords.append(coords[i + 1])
        else:
            # Interpolate end point
            frac = (end_m - dist_start) / (dist_end - dist_start)
            interp_coord = interpolate_point(coords[i], coords[i + 1], frac)
            segment_coords.append(interp_coord)
            break

    return segment_coords


def interpolate_point(
    p1: Tuple[float, float], p2: Tuple[float, float], fraction: float
) -> Tuple[float, float]:
    """
    Linear interpolation between two points.

    Args:
        p1: (lon, lat) of start point
        p2: (lon, lat) of end point
        fraction: 0.0 to 1.0, position along line

    Returns:
        Interpolated (lon, lat)
    """
    lon = p1[0] + fraction * (p2[0] - p1[0])
    lat = p1[1] + fraction * (p2[1] - p1[1])
    return (lon, lat)


def merge_poi_features(feature_lists: List[List[dict]]) -> List[dict]:
    """
    Merge multiple lists of POI features, removing duplicates.

    Args:
        feature_lists: List of lists of GeoJSON features

    Returns:
        Deduplicated list of features, sorted by distance_to_route_m

    Deduplication strategy:
        - Use POI ID as unique key
        - Keep the version with smallest distance_to_route_m
    """
    seen_ids = {}  # poi_id -> feature

    for feature_list in feature_lists:
        for feature in feature_list:
            poi_id = feature.get("properties", {}).get("id")

            if poi_id is None:
                continue  # Skip features without ID

            # Keep the closest version of this POI
            if poi_id not in seen_ids:
                seen_ids[poi_id] = feature
            else:
                existing_dist = (
                    seen_ids[poi_id]
                    .get("properties", {})
                    .get("distance_to_route_m", float("inf"))
                )
                new_dist = feature.get("properties", {}).get(
                    "distance_to_route_m", float("inf")
                )

                if new_dist < existing_dist:
                    seen_ids[poi_id] = feature

    # Convert back to list and sort by distance
    merged = list(seen_ids.values())
    merged.sort(key=lambda f: f.get("properties", {}).get("distance_to_route_m", 0))

    return merged
