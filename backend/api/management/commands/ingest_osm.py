from django.core.management.base import BaseCommand, CommandError
from django.contrib.gis.geos import GEOSGeometry
from django.db import transaction
from api.models import Route
from shapely.geometry import box

import os
import osmnx as ox
import geopandas as gpd

# Highway tags accepted
KEEP_HIGHWAYS = {
    "footway",
    "path",
    "track",
    "steps",
    "bridleway",
    "cycleway",
    "living_street",
    "pedestrian",
    "residential",
    "service",
}


class Command(BaseCommand):
    help = (
        "Ingest OSM walkable ways for a bbox.\n"
        "Usage: manage.py ingest_osm --bbox '-2.27,53.46,-2.20,53.49'  (minLon,minLat,maxLon,maxLat)"
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--bbox",
            type=str,
            required=True,
            help="minLon,minLat,maxLon,maxLat (W,S,E,N)",
        )

    def handle(self, *args, **options):
        bbox_str = options["bbox"]
        try:
            min_lon, min_lat, max_lon, max_lat = map(float, bbox_str.split(","))
        except Exception as e:
            raise CommandError(f"Invalid --bbox '{bbox_str}': {e}")

        # Directions as N, S , E , W
        north, south, east, west = max_lat, min_lat, max_lon, min_lon

        self.stdout.write(
            self.style.NOTICE(
                f"Downloading OSM edges for bbox W{west},S{south},E{east},N{north}..."
            )
        )

        poly = box(west, south, east, north)  # (minx, miny, maxx, maxy)
        G = ox.graph_from_polygon(poly, network_type="walk", simplify=True)

        # Convert into geo-data frames
        g_nodes, g_edges = ox.graph_to_gdfs(G)
        if g_edges.empty:
            self.stdout.write(self.style.WARNING("No edges returned for this bbox."))
            return

        # Keep desired highway types
        def keep_row(hw):
            if isinstance(hw, list):
                return any(h in KEEP_HIGHWAYS for h in hw)
            return hw in KEEP_HIGHWAYS

        g_edges = g_edges[g_edges["highway"].apply(keep_row)]

        # Ensure WGS84
        if g_edges.crs and g_edges.crs.to_string().lower() not in (
            "epsg:4326",
            "wgs84",
        ):
            g_edges = g_edges.to_crs(4326)

        created, skipped = 0, 0
        self.stdout.write(self.style.NOTICE(f"Saving {len(g_edges)} edges to Route..."))

        with transaction.atomic():
            for _, row in g_edges.iterrows():
                geom = row.get("geometry", None)
                if geom is None:
                    continue

                osm_id = None
                # OSMnx edges have 'osmid' (can be list for merged edges)
                osmid_val = row.get("osmid", None)
                if isinstance(osmid_val, list) and osmid_val:
                    osm_id = int(osmid_val[0])
                elif isinstance(osmid_val, (int, float)):
                    osm_id = int(osmid_val)

                # Avoid duplicates by osm_id (if we have one)
                if (
                    osm_id
                    and Route.objects.filter(osm_id=osm_id, source="osm").exists()
                ):
                    skipped += 1
                    continue

                # Convert Shapely -> WKT -> GEOSGeometry
                geos = GEOSGeometry(geom.wkt, srid=4326)

                # length estimate in meters (approx): let OSMnx provide length if present
                length_m = (
                    float(row.get("length", 0.0))
                    if row.get("length", None) is not None
                    else geos.length * 111_000
                )

                Route.objects.create(
                    name=row.get("name") or "",
                    geom=geos,
                    length_m=length_m,
                    is_loop=False,  # edges are not loops
                    source="osm",
                    osm_id=osm_id,
                )
                created += 1

        self.stdout.write(
            self.style.SUCCESS(f"Done. Created {created}, skipped {skipped} existing.")
        )
