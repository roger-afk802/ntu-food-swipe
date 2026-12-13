"""Standalone walking-network experiment. Coordinates are (latitude, longitude)."""

import argparse
import json
import math
import resource
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from random import Random
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

import networkx as nx
import osmnx as ox
from pyproj import CRS

from experiments.routing_common import SNAP_LIMIT, Coordinate, Route, Snap, route_from_snaps
from services.distance import haversine_distance

CENTER = (25.017, 121.539)
DOWNLOAD_METERS = 2500
DOWNLOAD_TIMEOUT = 150
DIRECTORY = Path(__file__).resolve().parents[1] / "data" / "routing"
MODULE = "experiments.walking_network_poc"
ATTRIBUTION = "© OpenStreetMap contributors | ODbL | https://www.openstreetmap.org/copyright"
# Wikidata coordinate statements converted to decimal degrees. See README links.
LANDMARKS = (
    ("臺大總圖 (Q10927199)", (25.017250, 121.540417)),
    ("公館捷運站 (Q708397)", (25.014772, 121.534254)),
    ("臺大綜合體育館 (Q10927226)", (25.021609, 121.535176)),
    ("臺大新生教學館 (Q10927206)", (25.019722, 121.538333)),
    ("臺灣科技大學 (Q699543)", (25.013686, 121.540536)),
)


def _require_geographic_crs(graph: nx.MultiDiGraph) -> None:
    crs = graph.graph.get("crs")
    if crs is None or not CRS.from_user_input(crs).equals(CRS.from_epsg(4326)):
        raise ValueError("expected an unprojected EPSG:4326 graph")


def validate_graph(graph: nx.MultiDiGraph) -> None:
    if not isinstance(graph, nx.MultiDiGraph) or not graph:
        raise ValueError("expected a nonempty directed MultiDiGraph")
    _require_geographic_crs(graph)
    for _, data in graph.nodes(data=True):
        haversine_distance(data["y"], data["x"], *CENTER)
    for _, _, data in graph.edges(data=True):
        length = data.get("length")
        if not isinstance(length, (int, float)) or not math.isfinite(length) or length < 0:
            raise ValueError("each edge needs a finite, nonnegative length in meters")


def snap_coordinates(graph: nx.MultiDiGraph, points: list[Coordinate]) -> list[Snap]:
    """Snap a batch of WGS84 coordinates using OSMnx's geographic node index."""
    _require_geographic_crs(graph)
    if not points:
        return []
    for point in points:
        haversine_distance(*point, *point)
    latitudes, longitudes = zip(*points)
    nodes, distances = ox.distance.nearest_nodes(
        graph, X=list(longitudes), Y=list(latitudes), return_dist=True
    )
    return [Snap(int(node), float(distance)) for node, distance in zip(nodes, distances)]


def route_batch(
    graph: nx.MultiDiGraph,
    origin: Coordinate,
    destinations: list[Coordinate],
    *,
    snap_limit: float = SNAP_LIMIT,
    cutoff: float | None = None,
) -> list[Route]:
    """Route on a validated graph. Cutoff bounds total estimated meters."""
    return route_from_snaps(
        graph, origin, destinations, snap_coordinates(graph, [origin, *destinations]),
        snap_limit=snap_limit, cutoff=cutoff,
    )


def download_worker(target: Path) -> None:
    ox.settings.cache_folder = DIRECTORY / "cache"
    ox.settings.use_cache = True
    ox.settings.requests_timeout = 90
    # Keep OSMnx's direction handling instead of forcing all walk edges both ways.
    ox.settings.bidirectional_network_types = []
    settings = {
        "dist": DOWNLOAD_METERS,
        "dist_type": "bbox",
        "network_type": "walk",
        "simplify": True,
        "retain_all": True,
        "truncate_by_edge": False,
    }
    started = perf_counter()
    graph = ox.graph.graph_from_point(CENTER, **settings)
    elapsed = perf_counter() - started
    validate_graph(graph)
    ox.io.save_graphml(graph, target / "walking_network.graphml")
    metadata = {
        "source": "OpenStreetMap via Overpass",
        "attribution": ATTRIBUTION,
        "downloaded_at": datetime.now(timezone.utc).isoformat(),
        "center_latitude": CENTER[0],
        "center_longitude": CENTER[1],
        "osmnx": ox.__version__,
        "networkx": nx.__version__,
        "nodes": len(graph),
        "edges": graph.number_of_edges(),
        "crs": str(graph.graph["crs"]),
        "graph_acquisition_seconds": elapsed,
        "settings": {
            **settings,
            "overpass_url": ox.settings.overpass_url,
            "requests_timeout": ox.settings.requests_timeout,
            "overpass_rate_limit": ox.settings.overpass_rate_limit,
            "bidirectional_network_types": ox.settings.bidirectional_network_types,
            "use_cache": ox.settings.use_cache,
            "process_timeout": DOWNLOAD_TIMEOUT,
        },
    }
    (target / "metadata.json").write_text(json.dumps(metadata, indent=2, ensure_ascii=False))


def load_network(download: bool) -> nx.MultiDiGraph:
    graph_path = DIRECTORY / "walking_network.graphml"
    if not graph_path.exists():
        if not download:
            raise FileNotFoundError(f"缺少 {graph_path}，請使用 --download")
        DIRECTORY.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=DIRECTORY) as temporary:
            subprocess.run(
                [sys.executable, "-m", MODULE, "--download-worker", temporary],
                check=True, timeout=DOWNLOAD_TIMEOUT,
            )
            staged = Path(temporary)
            if not graph_path.exists():
                (staged / "metadata.json").replace(DIRECTORY / "metadata.json")
                (staged / graph_path.name).replace(graph_path)
    graph = ox.io.load_graphml(graph_path)
    validate_graph(graph)
    return graph


def show_routes(labels: list[str], routes: list[Route]) -> None:
    print("測試點 | 直線 m | Graph m | 起點接線 m | 終點接線 m | 總估算 m | 直線 min | 路網 min | 倍率 | 狀態及警告")
    for label, item in zip(labels, routes):
        values = (item.haversine_m, item.graph_m, item.origin_snap_m,
                  item.destination_snap_m, item.total_m, item.straight_minutes,
                  item.walking_minutes, item.ratio)
        numbers = " | ".join("—" if value is None else f"{value:.2f}" for value in values)
        print(f"{label} | {numbers} | {', '.join((item.status, *item.warnings))}")


def benchmark(graph: nx.MultiDiGraph, mock_points: list[Coordinate]) -> None:
    nodes = Random(42).sample(sorted(graph.nodes), 100)
    coordinates = [(graph.nodes[node]["y"], graph.nodes[node]["x"]) for node in nodes]
    graph_path = DIRECTORY / "walking_network.graphml"
    source = snap_coordinates(graph, [CENTER])[0].node

    def report(label, operation):
        times = []
        for _ in range(5):
            start = perf_counter()
            operation()
            times.append((perf_counter() - start) * 1000)
        print(f"{label}: {median(times):.2f} ms ({min(times):.2f}–{max(times):.2f})")

    report("GraphML 載入", lambda: ox.io.load_graphml(graph_path))
    report("Nearest Node，101 點", lambda: snap_coordinates(graph, [CENTER, *coordinates]))
    for cutoff in (None, 1125.0):
        report(f"Dijkstra graph cutoff={cutoff}", lambda: nx.single_source_dijkstra_path_length(
            graph, source, cutoff=cutoff, weight="length"
        ))
        for points in (mock_points, coordinates):
            report(f"批次 {len(points)} 點，總距離 cutoff={cutoff}",
                   lambda: route_batch(graph, CENTER, points, cutoff=cutoff))
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    rss_bytes = rss if sys.platform == "darwin" else rss * 1024
    print(f"程序峰值 RSS：{rss_bytes / 1024**2:.2f} MiB")


def main() -> None:
    from repositories.restaurant_repository import JsonRestaurantRepository

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true", help="只在本機缺少 GraphML 時下載")
    parser.add_argument("--benchmark", action="store_true")
    parser.add_argument("--mock-restaurants", action="store_true")
    parser.add_argument("--cutoff", type=float, help="包含兩端接線的總距離上限，單位為公尺")
    parser.add_argument("--snap-limit", type=float, default=SNAP_LIMIT)
    parser.add_argument("--download-worker", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        if args.download_worker is not None:
            download_worker(args.download_worker)
            return
        graph = load_network(args.download)
        graph_path = DIRECTORY / "walking_network.graphml"
        print(ATTRIBUTION)
        print(f"起點測試座標 {CENTER}。兩端接線為直線估算，無法確認步行通行。")
        print(f"節點 {len(graph)}，道路邊 {graph.number_of_edges()}，GraphML {graph_path.stat().st_size} bytes")
        metadata = DIRECTORY / "metadata.json"
        if metadata.exists():
            print(metadata.read_text())
        restaurants = JsonRestaurantRepository().list_restaurants()
        points = [(item.latitude, item.longitude) for item in restaurants]
        labels = [f"模擬 {item.id}" for item in restaurants]
        if args.mock_restaurants:
            points_to_show, labels_to_show = points, labels
        else:
            labels_to_show = [f"{label} {point}" for label, point in LANDMARKS]
            points_to_show = [point for _, point in LANDMARKS]
        show_routes(labels_to_show, route_batch(
            graph, CENTER, points_to_show, cutoff=args.cutoff, snap_limit=args.snap_limit
        ))
        if args.benchmark:
            benchmark(graph, points)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"路網實驗失敗：{exc}\n")


if __name__ == "__main__":
    main()
