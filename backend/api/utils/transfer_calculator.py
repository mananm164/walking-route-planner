"""
Transfer Connection Calculator
Computes walking connections between nearby transit stops
"""

from django.contrib.gis.measure import D
from django.contrib.gis.db.models.functions import Distance
from transit.models import TransitStop, TransferConnection

# Walking speed: 1.4 m/s (average walking pace, ~5 km/h)
WALKING_SPEED_MS = 1.4


def compute_all_transfers(max_distance_m=500, batch_size=1000):
    """
    Compute transfer connections for all stops

    Args:
        max_distance_m: Maximum walking distance between stops (default 500m)
        batch_size: How many transfers to create at once

    Returns:
        Number of transfer connections created
    """

    print(f"Computing transfer connections (max distance: {max_distance_m}m)...")

    # Clear existing transfers
    TransferConnection.objects.all().delete()
    print("Cleared existing transfer connections")

    stops = TransitStop.objects.all()
    total_stops = stops.count()
    transfers = []
    total_created = 0

    print(f"Processing {total_stops} stops")

    for idx, stop in enumerate(stops, 1):
        # Find nearby stops within walking distance
        nearby_stops = (
            TransitStop.objects.filter(geom__dwithin=(stop.geom, D(m=max_distance_m)))
            .exclude(stop_id=stop.stop_id)
            .annotate(distance=Distance("geom", stop.geom))
            .order_by("distance")
        )

        # Create transfer connection for each nearby stop
        for nearby_stop in nearby_stops:
            distance_m = nearby_stop.distance.m
            walk_time_s = int(distance_m / WALKING_SPEED_MS)

            transfers.append(
                TransferConnection(
                    from_stop=stop,
                    to_stop=nearby_stop,
                    distance_m=distance_m,
                    walk_time_seconds=walk_time_s,
                )
            )

            # Batch insert
            if len(transfers) >= batch_size:
                TransferConnection.objects.bulk_create(transfers, ignore_conflicts=True)
                total_created += len(transfers)
                transfers = []
                print(
                    f"  Progress: {idx}/{total_stops} stops processed, {total_created} transfers created",
                    end="\r",
                )

    # Insert remaining
    if transfers:
        TransferConnection.objects.bulk_create(transfers, ignore_conflicts=True)
        total_created += len(transfers)

    print(f"\n Created {total_created} transfer connections")
    return total_created


def get_transfers_from_stop(stop_id, max_time_seconds=None):
    """
    Get all transfer connections from a specific stop

    Args:
        stop_id: Stop ID to get transfers from
        max_time_seconds: Optional maximum walking time filter

    Returns:
        QuerySet of TransferConnection objects
    """

    transfers = TransferConnection.objects.filter(from_stop_id=stop_id)

    if max_time_seconds:
        transfers = transfers.filter(walk_time_seconds__lte=max_time_seconds)

    return transfers.select_related("to_stop")
