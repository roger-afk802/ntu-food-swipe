"""Shared distance estimates for walking-network routing."""

import math
from dataclasses import dataclass

import networkx as nx

from services.distance import Coordinate, estimate_walking_minutes, haversine_distance

SNAP_LIMIT = 150.0


@dataclass(frozen=True)
class Snap:
    node: int
    meters: float


@dataclass(frozen=True)
class Route:
    haversine_m: float
    origin_snap_m: float
    destination_snap_m: float
    graph_m: float | None
    status: str
    warnings: tuple[str, ...] = ()

    @property
    def total_m(self) -> float | None:
        if self.graph_m is None:
            return None
        if self.status == "same_coordinate":
            return 0.0
        return self.origin_snap_m + self.graph_m + self.destination_snap_m

    @property
    def straight_minutes(self) -> float:
        return estimate_walking_minutes(self.haversine_m)

    @property
    def walking_minutes(self) -> float | None:
        total = self.total_m
        return None if total is None else estimate_walking_minutes(total)

    @property
    def ratio(self) -> float | None:
        total = self.total_m
        return total / self.haversine_m if total is not None and self.haversine_m else None


def route_from_snaps(
    graph: nx.DiGraph,
    origin: Coordinate,
    destinations: list[Coordinate],
    snaps: list[Snap],
    *,
    snap_limit: float = SNAP_LIMIT,
    cutoff: float | None = None,
) -> list[Route]:
    """Route on a validated graph. Cutoff bounds total estimated meters."""
    for value in (snap_limit, cutoff):
        if value is not None and (not math.isfinite(value) or value < 0):
            raise ValueError("snap limit and cutoff must be finite and nonnegative")
    start, *ends = snaps
    distances = {}
    if ends and start.meters <= snap_limit and (cutoff is None or start.meters <= cutoff):
        # A route within the total cutoff cannot have a longer graph segment.
        # Check both connectors afterward, without rounding the search budget.
        distances = nx.single_source_dijkstra_path_length(
            graph, start.node, cutoff=cutoff, weight="length"
        )

    routes = []
    for point, end in zip(destinations, ends):
        straight = haversine_distance(*origin, *point)
        road = distances.get(end.node)
        warnings = tuple(
            warning for exceeded, warning in (
                (start.meters > snap_limit, "origin_snap_too_far"),
                (end.meters > snap_limit, "destination_snap_too_far"),
            ) if exceeded
        )
        if warnings:
            status, road = "snap_too_far", None
        elif origin == point:
            status, road = "same_coordinate", 0.0
        elif road is None:
            status = "unreachable" if cutoff is None else "unreachable_or_beyond_cutoff"
        elif cutoff is not None and start.meters + road + end.meters > cutoff:
            status, road = "beyond_cutoff", None
        else:
            status = "reachable"
        routes.append(Route(straight, start.meters, end.meters, road, status, warnings))
    return routes
