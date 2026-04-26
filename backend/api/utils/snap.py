from dataclasses import dataclass
from typing import Optional
from django.contrib.gis.geos import Point
from django.contrib.gis.db.models.functions import Distance, Transform
from ..models import Node  # adjust if your model is named differently


@dataclass
class SnapResult:
    node_id: int
    snapped_lat: float
    snapped_lng: float
    meters: float


def snap_to_nearest_node(
    lat: float, lng: float, max_meters: float = 150.0
) -> Optional[SnapResult]:
    p4326 = Point(lng, lat, srid=4326)
    # Work in meters using WebMercator
    qs = Node.objects.annotate(
        dist_m=Distance(Transform("geom", 3857), Transform(p4326, 3857))
    ).order_by("dist_m")
    n = qs.first()
    if not n:
        return None
    meters = float(n.dist_m.m)
    if meters > max_meters:
        return None
    # Assuming Node.geom is 4326 (lon/lat)
    return SnapResult(
        node_id=n.id, snapped_lat=n.geom.y, snapped_lng=n.geom.x, meters=meters
    )
