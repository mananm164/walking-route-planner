"""
Turn-by-turn directions generation from graph paths.

This module converts a sequence of graph nodes (from A* pathfinding) into
human-readable turn-by-turn navigation instructions.
"""

import math
from typing import List, Dict, Tuple, Optional


def calculate_bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """
    Calculate the compass bearing from point 1 to point 2.

    Args:
        lat1, lon1: Starting point coordinates (degrees)
        lat2, lon2: Ending point coordinates (degrees)

    Returns:
        Bearing in degrees (0-360, where 0=North, 90=East, 180=South, 270=West)
    """
    # Convert to radians
    lat1_rad = math.radians(lat1)
    lat2_rad = math.radians(lat2)
    dlon_rad = math.radians(lon2 - lon1)

    # Calculate bearing using formula
    x = math.sin(dlon_rad) * math.cos(lat2_rad)
    y = math.cos(lat1_rad) * math.sin(lat2_rad) - math.sin(lat1_rad) * math.cos(
        lat2_rad
    ) * math.cos(dlon_rad)

    bearing_rad = math.atan2(x, y)
    bearing_deg = math.degrees(bearing_rad)

    # Normalize to 0-360
    return (bearing_deg + 360) % 360


def calculate_turn_angle(bearing1: float, bearing2: float) -> float:
    """
    Calculate the turn angle between two bearings.

    Args:
        bearing1: Initial bearing (0-360)
        bearing2: New bearing (0-360)

    Returns:
        Turn angle in degrees (-180 to +180, where negative=left, positive=right)
    """
    angle = bearing2 - bearing1

    # Normalize to -180 to +180
    if angle > 180:
        angle -= 360
    elif angle < -180:
        angle += 360

    return angle


def classify_turn(angle: float) -> str:
    """
    Classify a turn angle into a human-readable turn type.

    Args:
        angle: Turn angle in degrees (-180 to +180)

    Returns:
        Turn classification: 'straight', 'slight left', 'left', 'sharp left',
                            'slight right', 'right', 'sharp right', 'u-turn'
    """
    abs_angle = abs(angle)

    if abs_angle < 15:
        return "straight"
    elif abs_angle > 160:
        return "u-turn"
    elif angle < 0:  # Left turns
        if abs_angle < 45:
            return "slight left"
        elif abs_angle < 120:
            return "left"
        else:
            return "sharp left"
    else:  # Right turns
        if abs_angle < 45:
            return "slight right"
        elif abs_angle < 120:
            return "right"
        else:
            return "sharp right"


def get_cardinal_direction(bearing: float) -> str:
    """
    Convert a compass bearing to a cardinal direction.

    Args:
        bearing: Bearing in degrees (0-360)

    Returns:
        Cardinal direction: 'north', 'northeast', 'east', 'southeast',
                           'south', 'southwest', 'west', 'northwest'
    """
    # Divide into 8 sectors (45 degrees each)
    directions = [
        "north",
        "northeast",
        "east",
        "southeast",
        "south",
        "southwest",
        "west",
        "northwest",
    ]

    # Add 22.5 to center the sectors, then divide by 45
    index = int((bearing + 22.5) / 45) % 8

    return directions[index]


def normalize_street_name(name):
    """
    Normalize street name - handle lists, None, etc.

    Args:
        name: Street name (str, list, or None)

    Returns:
        Normalized string or None
    """
    if not name:
        return None
    if isinstance(name, list):
        # Take the first non-empty name, or join if multiple distinct names
        names = [n for n in name if n]
        if not names:
            return None
        # If multiple names, use the first one (usually the main name)
        return names[0]
    return name


def generate_instruction(
    step_type: str,
    street_name: str = None,
    turn_type: str = None,
    direction: str = None,
    distance: float = None,
) -> str:
    """
    Generate a human-readable instruction string.

    Args:
        step_type: Type of step ('start', 'turn', 'continue', 'end')
        street_name: Name of the street (may be None for unnamed roads)
        turn_type: Type of turn ('left', 'right', 'slight left', etc.)
        direction: Cardinal direction ('north', 'east', etc.)
        distance: Distance in meters for 'continue' instructions

    Returns:
        Human-readable instruction string
    """
    # Normalize street name (handle lists, None)
    street_name = normalize_street_name(street_name)
    street_label = street_name if street_name else "unnamed road"

    if step_type == "start":
        if direction:
            if street_name:
                return f"Head {direction} on {street_label}"
            else:
                return f"Head {direction}"
        else:
            if street_name:
                return f"Start on {street_label}"
            else:
                return "Start walking"

    elif step_type == "turn":
        turn_verb = {
            "slight left": "Turn slightly left",
            "left": "Turn left",
            "sharp left": "Turn sharply left",
            "slight right": "Turn slightly right",
            "right": "Turn right",
            "sharp right": "Turn sharply right",
            "u-turn": "Make a U-turn",
        }.get(turn_type, "Turn")

        if street_name:
            return f"{turn_verb} onto {street_label}"
        else:
            return turn_verb

    elif step_type == "continue":
        if distance:
            if distance >= 1000:
                dist_str = f"{distance / 1000:.1f} km"
            else:
                dist_str = f"{int(distance)} meters"
            if street_name:
                return f"Continue on {street_label} for {dist_str}"
            else:
                return f"Continue for {dist_str}"
        else:
            if street_name:
                return f"Continue on {street_label}"
            else:
                return "Continue"

    elif step_type == "end":
        return "You have arrived at your destination"

    if street_name:
        return f"Proceed on {street_label}"
    else:
        return "Proceed"


def generate_directions(
    graph, node_path: List, walking_speed_mps: float = 1.4
) -> List[Dict]:
    """
    Generate turn-by-turn directions from a node path.

    This is the main function that converts a sequence of graph nodes
    into a list of navigation instructions with distances and times.

    Args:
        graph: NetworkX graph with node coordinates and edge metadata
        node_path: List of node IDs from pathfinding (e.g., A* result)
        walking_speed_mps: Average walking speed in meters per second
                          (default 1.4 m/s = 5 km/h = moderate pace)

    Returns:
        List of direction steps, each with:
        {
            "instruction": "Turn right onto King Street",
            "distance_m": 150.5,
            "duration_s": 108,
            "type": "turn",
            "turn_type": "right",
            "street_name": "King Street"
        }
    """
    if len(node_path) < 2:
        return []

    directions = []

    # Track accumulated distance and bearing for each segment
    segments = []

    for i in range(len(node_path) - 1):
        node_from = node_path[i]
        node_to = node_path[i + 1]

        # Get edge data
        edge_data = graph.get_edge_data(node_from, node_to)
        if not edge_data:
            continue

        # Get coordinates
        lat_from = graph.nodes[node_from].get("y")
        lon_from = graph.nodes[node_from].get("x")
        lat_to = graph.nodes[node_to].get("y")
        lon_to = graph.nodes[node_to].get("x")

        if None in (lat_from, lon_from, lat_to, lon_to):
            continue

        # Calculate bearing for this segment
        bearing = calculate_bearing(lat_from, lon_from, lat_to, lon_to)

        # Get edge metadata
        distance = edge_data.get("length", 0)
        street_name = edge_data.get("name", None)

        segments.append(
            {
                "node_from": node_from,
                "node_to": node_to,
                "bearing": bearing,
                "distance": distance,
                "street_name": street_name,
                "lat_from": lat_from,
                "lon_from": lon_from,
                "lat_to": lat_to,
                "lon_to": lon_to,
            }
        )

    if not segments:
        return []

    # Group consecutive segments on the same street
    grouped_segments = []
    current_group = [segments[0]]

    for seg in segments[1:]:
        prev_seg = current_group[-1]

        # Normalize street names for comparison
        curr_name = normalize_street_name(seg["street_name"])
        prev_name = normalize_street_name(prev_seg["street_name"])

        # Check if this segment is on the same street
        same_street = curr_name and prev_name and curr_name == prev_name

        # Calculate bearing change
        bearing_change = calculate_turn_angle(prev_seg["bearing"], seg["bearing"])
        turn_classification = classify_turn(bearing_change)

        # If it's the same street and going relatively straight, merge
        if same_street and turn_classification == "straight":
            current_group.append(seg)
        else:
            # Start new group
            grouped_segments.append(current_group)
            current_group = [seg]

    # Add the last group
    if current_group:
        grouped_segments.append(current_group)

    # Generate instructions from grouped segments
    for i, group in enumerate(grouped_segments):
        first_seg = group[0]
        last_seg = group[-1]

        # Calculate total distance for this group
        total_distance = sum(seg["distance"] for seg in group)
        duration = int(total_distance / walking_speed_mps)

        # Normalize street name
        street_name = normalize_street_name(first_seg["street_name"])

        # Determine instruction type
        if i == 0:
            # Starting instruction
            initial_direction = get_cardinal_direction(first_seg["bearing"])
            instruction = generate_instruction(
                "start", street_name=street_name, direction=initial_direction
            )

            directions.append(
                {
                    "instruction": instruction,
                    "distance_m": round(total_distance, 1),
                    "duration_s": duration,
                    "type": "start",
                    "street_name": street_name,
                }
            )

        else:
            # Calculate turn from previous group
            prev_group = grouped_segments[i - 1]
            prev_bearing = prev_group[-1]["bearing"]
            curr_bearing = first_seg["bearing"]

            turn_angle = calculate_turn_angle(prev_bearing, curr_bearing)
            turn_classification = classify_turn(turn_angle)

            if turn_classification != "straight":
                # It's an actual turn
                instruction = generate_instruction(
                    "turn", street_name=street_name, turn_type=turn_classification
                )

                directions.append(
                    {
                        "instruction": instruction,
                        "distance_m": round(total_distance, 1),
                        "duration_s": duration,
                        "type": "turn",
                        "turn_type": turn_classification,
                        "street_name": street_name,
                    }
                )
            else:
                # Continue straight (usually when street name changes)
                instruction = generate_instruction(
                    "continue", street_name=street_name, distance=total_distance
                )

                directions.append(
                    {
                        "instruction": instruction,
                        "distance_m": round(total_distance, 1),
                        "duration_s": duration,
                        "type": "continue",
                        "street_name": street_name,
                    }
                )

    # Add final "arrival" instruction
    if directions:
        directions.append(
            {
                "instruction": "You have arrived at your destination",
                "distance_m": 0,
                "duration_s": 0,
                "type": "end",
            }
        )

    # Post-process: Merge consecutive "continue" on unnamed roads
    # This reduces noise from many tiny unnamed segments
    directions = _merge_unnamed_continues(directions)

    return directions


def _merge_unnamed_continues(directions: List[Dict]) -> List[Dict]:
    """
    Merge consecutive 'continue' instructions on unnamed roads.

    This reduces clutter when there are many small unnamed segments.
    For example, instead of:
      - Continue on unnamed road for 3m
      - Continue on unnamed road for 5m
      - Continue on unnamed road for 2m
    We get:
      - Continue on unnamed road for 10m

    Args:
        directions: List of direction steps

    Returns:
        Cleaned up list with merged consecutive unnamed continues
    """
    if not directions:
        return directions

    merged = []
    i = 0

    while i < len(directions):
        current = directions[i]

        # Check if this is a continue on unnamed road
        if current.get("type") == "continue" and (
            not current.get("street_name")
            or normalize_street_name(current.get("street_name")) is None
        ):
            # Accumulate distance from consecutive unnamed continues
            total_distance = current.get("distance_m", 0)
            total_duration = current.get("duration_s", 0)
            j = i + 1

            while j < len(directions):
                next_dir = directions[j]
                if next_dir.get("type") == "continue" and (
                    not next_dir.get("street_name")
                    or normalize_street_name(next_dir.get("street_name")) is None
                ):
                    total_distance += next_dir.get("distance_m", 0)
                    total_duration += next_dir.get("duration_s", 0)
                    j += 1
                else:
                    break

            # Create merged instruction
            if total_distance > 0:
                instruction = generate_instruction(
                    "continue", street_name=None, distance=total_distance
                )
                merged.append(
                    {
                        "instruction": instruction,
                        "distance_m": round(total_distance, 1),
                        "duration_s": total_duration,
                        "type": "continue",
                        "street_name": None,
                    }
                )

            i = j  # Skip all merged segments
        else:
            # Not a mergeable continue, keep as-is
            merged.append(current)
            i += 1

    return merged
