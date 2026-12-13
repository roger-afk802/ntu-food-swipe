"""Batch distance providers for recommendation."""

import hashlib
import json
import math
import os
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from threading import Lock
from typing import Literal, Protocol

from services.distance import (
    WALKING_SPEED_METERS_PER_MINUTE,
    Coordinate,
    DistanceMethod,
    estimate_walking_minutes,
    haversine_distance,
)

DistanceStatus = Literal[
    "ok", "beyond_cutoff", "snap_too_far", "unreachable",
    "unreachable_or_beyond_cutoff", "network_unavailable",
]
C_CONTENT_SHA256 = "522e6e01093d4b6acbee7642216bddb0a92b7f598d2e50af27853504caa7ab17"
_LOAD_LOCK = Lock()


@dataclass(frozen=True)
class DistanceDestination:
    restaurant_id: str
    coordinate: Coordinate


@dataclass(frozen=True)
class DistanceResult:
    restaurant_id: str
    distance_meters: float | None
    walking_minutes: float | None
    distance_method: DistanceMethod
    status: DistanceStatus
    warnings: tuple[str, ...] = ()
    origin_snap_m: float | None = None
    destination_snap_m: float | None = None


class DistanceProvider(Protocol):
    def estimate_batch(
        self, origin: Coordinate, destinations: list[DistanceDestination], *,
        max_walking_minutes: float | None = None,
    ) -> list[DistanceResult]:
        """Return one result per destination in input order."""
        ...


class DistanceProviderUnavailable(RuntimeError):
    """The configured walking network cannot be used."""


def _validate_limit(limit: float | None) -> None:
    if limit is not None and (math.isnan(limit) or limit < 0):
        raise ValueError("max_walking_minutes must be nonnegative")


class HaversineDistanceProvider:
    def estimate_batch(
        self, origin: Coordinate, destinations: list[DistanceDestination], *,
        max_walking_minutes: float | None = None,
    ) -> list[DistanceResult]:
        _validate_limit(max_walking_minutes)
        results = []
        for item in destinations:
            distance = haversine_distance(*origin, *item.coordinate)
            minutes = estimate_walking_minutes(distance)
            if max_walking_minutes is not None and minutes > max_walking_minutes:
                results.append(DistanceResult(item.restaurant_id, None, None, "haversine", "beyond_cutoff"))
            else:
                results.append(DistanceResult(item.restaurant_id, distance, minutes, "haversine", "ok"))
        return results


def walking_network_checksum(payload: dict) -> str:
    """Fingerprint the C snapshot, independent of export time and GraphML serialization."""
    metadata = dict(payload["metadata"])
    metadata.pop("converted_at", None)
    metadata.pop("graphml_sha256", None)
    normalized = {
        **payload, "metadata": metadata,
        "nodes": sorted(payload["nodes"]), "edges": sorted(payload["edges"]),
    }
    encoded = json.dumps(normalized, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


@cache
def _load_walking_network(path: Path):
    # Keep the base Haversine installation free of optional routing dependencies.
    from services.walking_network import LightweightRouting, build_compact_graph

    payload = json.loads(path.read_bytes())
    if walking_network_checksum(payload) != C_CONTENT_SHA256:
        raise ValueError("checksum does not match the approved C (OSMnx walk) snapshot")
    return LightweightRouting(build_compact_graph(payload), exclude_isolated=True)


class WalkingNetworkDistanceProvider:
    def __init__(self, path: Path):
        self.path = Path(path).expanduser().resolve()

    def ensure_available(self):
        try:
            with _LOAD_LOCK:
                return _load_walking_network(self.path)
        except (OSError, ValueError, KeyError, TypeError, ImportError) as exc:
            raise DistanceProviderUnavailable(f"Walking network {self.path}: {exc}") from exc

    def estimate_batch(
        self, origin: Coordinate, destinations: list[DistanceDestination], *,
        max_walking_minutes: float | None = None,
    ) -> list[DistanceResult]:
        _validate_limit(max_walking_minutes)
        if not destinations:
            return []
        try:
            router = self.ensure_available()
        except DistanceProviderUnavailable as exc:
            return [
                DistanceResult(item.restaurant_id, None, None, "walking_network",
                               "network_unavailable", (str(exc),))
                for item in destinations
            ]

        cutoff = None
        if max_walking_minutes is not None:
            meters = max_walking_minutes * WALKING_SPEED_METERS_PER_MINUTE
            # Round the search bound outward. The final check uses unrounded minutes.
            outward = math.nextafter(meters, math.inf)
            if math.isfinite(outward):
                cutoff = outward
        routes = router.route_batch(origin, [item.coordinate for item in destinations], cutoff=cutoff)
        results = []
        for item, route in zip(destinations, routes, strict=True):
            distance, minutes = route.total_m, route.walking_minutes
            status = "ok" if minutes is not None else route.status
            if minutes is not None and max_walking_minutes is not None and minutes > max_walking_minutes:
                status, distance, minutes = "beyond_cutoff", None, None
            results.append(DistanceResult(
                item.restaurant_id, distance, minutes, "walking_network", status,
                route.warnings, route.origin_snap_m, route.destination_snap_m,
            ))
        return results


def get_distance_provider(method: str | None = None) -> DistanceProvider:
    method = os.environ.get("DISTANCE_METHOD", "haversine") if method is None else method
    if method == "haversine":
        return HaversineDistanceProvider()
    if method != "walking_network":
        raise ValueError(f"Unsupported DISTANCE_METHOD: {method}")
    path = os.environ.get("WALKING_NETWORK_PATH")
    if not path:
        raise DistanceProviderUnavailable("Walking network requires WALKING_NETWORK_PATH")
    provider = WalkingNetworkDistanceProvider(Path(path))
    provider.ensure_available()
    return provider
