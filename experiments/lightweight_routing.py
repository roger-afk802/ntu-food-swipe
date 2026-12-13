"""CLI and compatibility imports for the lightweight routing experiment."""

import argparse
from pathlib import Path

from services.routing_common import SNAP_LIMIT, Coordinate, Route, Snap, route_from_snaps
from services.walking_network import (
    COMPACT_PATH, CRS, DIRECTORY, FORMAT_VERSION, TIE_TOLERANCE,
    LightweightRouting, load_compact_network, unit_vectors, validate_coordinate,
    validate_length,
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path, default=COMPACT_PATH)
    parser.add_argument("--origin", type=float, nargs=2, required=True, metavar=("LAT", "LON"))
    parser.add_argument("--destination", type=float, nargs=2, action="append", required=True,
                        metavar=("LAT", "LON"))
    parser.add_argument("--cutoff", type=float)
    args = parser.parse_args()
    try:
        graph = load_compact_network(args.graph)
        router = LightweightRouting(graph)
        print(graph.graph["metadata"].get("attribution", ""))
        routes = router.route_batch(tuple(args.origin), [tuple(point) for point in args.destination],
                                    cutoff=args.cutoff)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    for point, route in zip(args.destination, routes):
        print(point, route, f"total_m={route.total_m}, walking_minutes={route.walking_minutes}")


if __name__ == "__main__":
    main()
