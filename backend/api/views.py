from rest_framework import viewsets
from rest_framework.response import Response
from django.http import JsonResponse
from rest_framework.views import APIView
from rest_framework import status


from django.db.models import Exists, OuterRef, Func
from django.contrib.gis.measure import D
from django.contrib.gis.geos import Polygon
from django.contrib.gis.db.models import PointField

from .models import POI, Route
from .serializers import (
    POISerializer,
    RouteSerializer,
    GeocodeSearchQuerySerializer,
    GeocodeReverseQuerySerializer,
)

import json, urllib.parse, urllib.request

NOMINATIM_BASE = "https://nominatim.openstreetmap.org"


class GeocodeSearchView(APIView):
    """
    GET /api/geocode/search?query=oxford road manchester
    Returns up to 8 search suggestions with lat/lng.
    """

    def get(self, request):
        s = GeocodeSearchQuerySerializer(data=request.query_params)
        s.is_valid(raise_exception=True)
        q = s.validated_data["query"]

        url = f"{NOMINATIM_BASE}/search?{urllib.parse.urlencode({'q': q, 'format': 'jsonv2', 'addressdetails': 1, 'limit': 8})}"
        req = urllib.request.Request(
            url, headers={"User-Agent": "TakeMeForAWalk/1.0 (student project)"}
        )

        with urllib.request.urlopen(req, timeout=6) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        results = [
            {
                "name": item.get("display_name"),
                "lat": float(item["lat"]),
                "lng": float(item["lon"]),
                "type": item.get("type"),
                "class": item.get("class"),
            }
            for item in data
        ]
        return Response({"results": results})


class GeocodeReverseView(APIView):
    """
    GET /api/geocode/reverse?lat=53.48&lng=-2.24
    Turns a coordinate (e.g., live location) into a label you can display.
    """

    def get(self, request):
        s = GeocodeReverseQuerySerializer(data=request.query_params)
        s.is_valid(raise_exception=True)
        lat = s.validated_data["lat"]
        lng = s.validated_data["lng"]

        url = f"{NOMINATIM_BASE}/reverse?{urllib.parse.urlencode({'lat': lat, 'lon': lng, 'format': 'jsonv2'})}"
        req = urllib.request.Request(
            url, headers={"User-Agent": "TakeMeForAWalk/1.0 (student project)"}
        )

        with urllib.request.urlopen(req, timeout=6) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        label = data.get("display_name")
        return Response({"name": label, "lat": lat, "lng": lng})


class EndPoint(Func):
    function = "ST_EndPoint"
    output_field = PointField()  # SRID inferred from the input geometry


# Create your views here.
def health(_):
    return JsonResponse({"status": "ok"})


class POIViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Query params:
      - kind=pub|cafe|viewpoint|station (case-insensitive)
      - bbox=minLon,minLat,maxLon,maxLat
      - limit=100 (default 100, max 500)
    """

    serializer_class = POISerializer

    def get_queryset(self):
        qs = POI.objects.all()

        kind = self.request.query_params.get("kind")
        if kind:
            qs = qs.filter(kind__iexact=kind)

        bbox = self.request.query_params.get("bbox")

        if bbox:
            try:
                minx, miny, maxx, maxy = map(float, bbox.split(","))
                qs = qs.filter(
                    geom__intersects=Polygon.from_bbox((minx, miny, maxx, maxy))
                )
            except Exception:
                pass

        limit = int(self.request.query_params.get("limit", 100))
        return qs[: min(limit, 500)]


class RouteViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Query params:
      - source=osm|manual
      - time_min=120            (minutes)
      - pace_m_per_min=75       (meters per minute; default 80)
      - min_length=             (meters, optional explicit)
      - max_length=             (meters, optional explicit; overrides time_min if given)
      - is_loop=true|false
      - bbox=minLon,minLat,maxLon,maxLat
      - near_poi_kind=pub|cafe|...         (match POI.kind case-insensitive)
      - near_poi_radius_m=400              (meters; default 400)
      - order=length|-length               (default: -id)
      - limit=100 (max 500)
    """

    serializer_class = RouteSerializer

    def _to_float(self, val, default=None):
        try:
            return float(val)
        except (TypeError, ValueError):
            return default

    def get_queryset(self):
        qs = Route.objects.all()

        # 1) Source filter
        source = self.request.query_params.get("source")
        if source:
            qs = qs.filter(source=source)

        # 2) Time -> distance derivation
        # If max_length (meters) explicitly provided, it wins.
        max_length = self._to_float(self.request.query_params.get("max_length"))

        if max_length is None:
            time_min = self._to_float(self.request.query_params.get("time_min"))
            pace = self._to_float(self.request.query_params.get("pace_m_per_min"), 80.0)
            if time_min is not None:
                max_length = pace * time_min  # meters

        if max_length is not None:
            qs = qs.filter(length_m__lte=max_length)

        # Optional explicit min_length (meters)
        min_length = self._to_float(self.request.query_params.get("min_length"))
        if min_length is not None:
            qs = qs.filter(length_m__gte=min_length)

        # 3) Loop filter
        is_loop = self.request.query_params.get("is_loop")
        if is_loop in {"true", "false"}:
            qs = qs.filter(is_loop=(is_loop == "true"))

        # 4) BBox filter (minLon,minLat,maxLon,maxLat)
        bbox = self.request.query_params.get("bbox")
        if bbox:
            try:
                minx, miny, maxx, maxy = map(float, bbox.split(","))
                qs = qs.filter(
                    geom__intersects=Polygon.from_bbox((minx, miny, maxx, maxy))
                )
            except Exception:
                pass  # ignore malformed bbox

        # --- 5) "Pub at the end" style filter – near_poi_kind within radius of route end
        near_kind = self.request.query_params.get("near_poi_kind")
        radius_m = self._to_float(
            self.request.query_params.get("near_poi_radius_m"), 400.0
        )

        if near_kind:
            # Use EndPoint(OuterRef('geom')) to compute each route's end geometry in SQL.
            endpoint = EndPoint(OuterRef("geom"))
            poi_nearby = POI.objects.filter(kind__iexact=near_kind).filter(
                geom__dwithin=(endpoint, D(m=radius_m))
            )  # spherical meters on WGS84
            qs = qs.annotate(_has_poi=Exists(poi_nearby)).filter(_has_poi=True)

        # 6) Ordering
        order = self.request.query_params.get("order")
        if order == "length":
            qs = qs.order_by("length_m")
        elif order == "-length":
            qs = qs.order_by("-length_m")
        else:
            qs = qs.order_by("-id")

        # 7) Limit
        limit = int(self.request.query_params.get("limit", 100))
        return qs[: min(limit, 500)]
