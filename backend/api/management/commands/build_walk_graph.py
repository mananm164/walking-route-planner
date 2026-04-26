from django.core.management.base import BaseCommand, CommandError
import os
import osmnx as ox
from shapely.geometry import box

DATA_DIR = "/app/data"


class Command(BaseCommand):
    help = (
        "Build and save a walking graph for a bbox.\n"
        "Usage: --bbox minLon,minLat,maxLon,maxLat --output filename.graphml\n"
        "Example: --bbox -3.15,53.30,-2.75,53.55 --output walk_merseyside.graphml"
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--bbox",
            required=True,
            help="minLon,minLat,maxLon,maxLat",
        )
        parser.add_argument(
            "--output",
            required=False,
            default="walk.graphml",
            help="Output filename placed in /app/data/. Default: walk.graphml",
        )

    def handle(self, *args, **opts):
        bbox = opts["bbox"]
        try:
            minx, miny, maxx, maxy = map(float, bbox.split(","))
        except Exception as e:
            raise CommandError(f"Bad bbox: {e}")

        output_filename = os.path.basename(opts["output"])
        graph_path = os.path.join(DATA_DIR, output_filename)

        os.makedirs(DATA_DIR, exist_ok=True)

        west, south, east, north = minx, miny, maxx, maxy
        poly = box(west, south, east, north)

        self.stdout.write(
            self.style.NOTICE(
                f"Downloading OSM walking graph for bbox "
                f"[{west}, {south}, {east}, {north}]..."
            )
        )
        try:
            G = ox.graph_from_polygon(poly, network_type="walk", simplify=True)
        except Exception as e:
            raise CommandError(f"Failed to download graph from polygon: {e}")

        try:
            G = ox.add_edge_lengths(G)
        except Exception:
            pass

        self.stdout.write(
            self.style.NOTICE(f"Nodes: {len(G.nodes)}  Edges: {len(G.edges)}")
        )
        self.stdout.write(self.style.NOTICE(f"Saving to {graph_path}..."))
        ox.save_graphml(G, graph_path)
        self.stdout.write(self.style.SUCCESS(f"Graph saved to {graph_path}"))
