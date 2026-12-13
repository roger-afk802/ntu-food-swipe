"""Load and query the compact walking network with NetworkX and SciPy."""

import json
from sys import float_info
from pathlib import Path

import networkx as nx
import numpy as np
from scipy.spatial import cKDTree

from services.routing_common import SNAP_LIMIT, Coordinate, Route, Snap, route_from_snaps
from services.distance import haversine_distance

FORMAT_VERSION = 1
CRS = "EPSG:4326"
DIRECTORY = Path(__file__).resolve().parents[1] / "data" / "routing"
COMPACT_PATH = DIRECTORY / "walking_network.compact.json"
# Treat chord distances this close as indistinguishable at float64 precision.
TIE_TOLERANCE = 16 * np.finfo(np.float64).eps


def validate_coordinate(latitude: float, longitude: float) -> None:
    if (
        type(latitude) not in (float, int)
        or type(longitude) not in (float, int)
        or not -90 <= latitude <= 90
        or not -180 <= longitude <= 180
    ):
        raise ValueError("invalid latitude or longitude")


def validate_length(length: float) -> None:
    if type(length) not in (float, int) or not 0 <= length <= float_info.max:
        raise ValueError("edge length must be finite and nonnegative")


def _rows(payload: dict, key: str):
    rows = payload.get(key)
    if not isinstance(rows, list):
        raise ValueError(f"{key} must be an array")
    for row in rows:
        if not isinstance(row, list) or len(row) != 3:
            raise ValueError(f"each {key} row must contain three values")
        yield row


def load_compact_network(path: Path = COMPACT_PATH) -> nx.DiGraph:
    with path.open(encoding="utf-8") as source:
        payload = json.load(source)
    return build_compact_graph(payload)


def build_compact_graph(payload: dict) -> nx.DiGraph:
    if not isinstance(payload, dict) or type(payload.get("format_version")) is not int:
        raise ValueError("invalid compact format_version")
    if payload["format_version"] != FORMAT_VERSION:
        raise ValueError("unsupported compact format_version")
    metadata = payload.get("metadata")
    if (
        not isinstance(metadata, dict)
        or metadata.get("crs") != CRS
        or metadata.get("directed") is not True
        or type(metadata.get("format_version")) is not int
        or metadata.get("format_version") != FORMAT_VERSION
    ):
        raise ValueError("expected directed EPSG:4326 compact metadata")

    graph = nx.DiGraph(crs=CRS, metadata=metadata)
    for node, latitude, longitude in _rows(payload, "nodes"):
        if type(node) is not int or node in graph:
            raise ValueError("invalid or duplicate node ID")
        validate_coordinate(latitude, longitude)
        graph.add_node(node, y=latitude, x=longitude)

    for source, target, length in _rows(payload, "edges"):
        if any(type(node) is not int or node not in graph for node in (source, target)):
            raise ValueError("invalid edge endpoint")
        if graph.has_edge(source, target):
            raise ValueError("duplicate compact edge")
        validate_length(length)
        graph.add_edge(source, target, length=length)

    counts = ("original_nodes", "original_edges", "compact_nodes", "compact_edges",
              "merged_parallel_edges")
    if any(type(metadata.get(key)) is not int or metadata[key] < 0 for key in counts):
        raise ValueError("invalid metadata counts")
    if (
        not graph
        or metadata["original_nodes"] != len(graph)
        or metadata["compact_nodes"] != len(graph)
        or metadata["compact_edges"] != graph.number_of_edges()
        or metadata["original_edges"] != metadata["compact_edges"] + metadata["merged_parallel_edges"]
    ):
        raise ValueError("metadata does not match compact network counts")
    return graph


def unit_vectors(points: list[Coordinate]) -> np.ndarray:
    if not points:
        return np.empty((0, 3))
    for point in points:
        validate_coordinate(*point)
    latitude, longitude = np.radians(points).T
    scale = np.cos(latitude)
    # Canonicalize longitude aliases and the poles before computing vectors.
    longitude[longitude == np.pi] = -np.pi
    scale[np.abs(latitude) == np.pi / 2] = 0.0
    return np.column_stack((scale * np.cos(longitude), scale * np.sin(longitude),
                            np.sin(latitude)))


class LightweightRouting:
    """Build a reusable index for a validated graph. Keep the graph read-only."""

    def __init__(self, graph: nx.DiGraph, *, exclude_isolated: bool = False):
        if not graph or not graph.is_directed() or graph.is_multigraph() or graph.graph.get("crs") != CRS:
            raise ValueError("expected a nonempty directed EPSG:4326 graph")
        self.graph = graph
        self._nodes = sorted(node for node in graph if not exclude_isolated or graph.degree(node))
        if not self._nodes:
            raise ValueError("walking network has no indexable nodes")
        self._points = [(graph.nodes[node]["y"], graph.nodes[node]["x"]) for node in self._nodes]
        self._tree = cKDTree(unit_vectors(self._points))

    def snap_coordinates(self, points: list[Coordinate]) -> list[Snap]:
        if not points:
            return []
        vectors = unit_vectors(points)
        distances, indices = self._tree.query(vectors, k=2)
        results = []
        for point, vector, (nearest, second), (index, _) in zip(
            points, vectors, distances, indices, strict=True
        ):
            if second - nearest <= TIE_TOLERANCE:
                # The node list is sorted by ID, so the lowest tied index wins.
                radius = np.nextafter(nearest + TIE_TOLERANCE, np.inf)
                index = min(self._tree.query_ball_point(vector, radius))
            results.append(Snap(self._nodes[index], haversine_distance(*point, *self._points[index])))
        return results

    def route_batch(
        self, origin: Coordinate, destinations: list[Coordinate], *,
        snap_limit: float = SNAP_LIMIT, cutoff: float | None = None,
    ) -> list[Route]:
        return route_from_snaps(
            self.graph, origin, destinations, self.snap_coordinates([origin, *destinations]),
            snap_limit=snap_limit, cutoff=cutoff,
        )
