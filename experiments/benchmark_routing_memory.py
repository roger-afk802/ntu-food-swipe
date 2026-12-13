"""Profile and compare the two routing runtimes in fresh Python processes."""

import argparse
import ctypes
import gc
import hashlib
import json
import math
import os
import platform
import resource
import subprocess
import sys
from pathlib import Path
from random import Random
from statistics import median
from time import perf_counter

MODULE = "experiments.benchmark_routing_memory"
ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / "data" / "routing"
GRAPHML = DIRECTORY / "walking_network.graphml"
COMPACT = DIRECTORY / "walking_network.compact.json"
CENTER = (25.017, 121.539)
SEED = 42
CUTOFF = 1125.0
ATOL, RTOL = 1e-9, 1e-12
SNAP_RADIUS_RTOL = 2e-6
MIB = 1024**2


def current_rss() -> float | None:
    if sys.platform == "darwin":
        proc_pidinfo = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidinfo
        proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64,
                                 ctypes.c_void_p, ctypes.c_int]
        # PROC_PIDTASKINFO: virtual_size then resident_size (both uint64).
        fields = (ctypes.c_uint64 * 32)()
        if proc_pidinfo(os.getpid(), 4, 0, fields, ctypes.sizeof(fields)) >= 16:
            return fields[1] / MIB
    elif sys.platform.startswith("linux"):
        resident_pages = int(Path("/proc/self/statm").read_text().split()[1])
        return resident_pages * os.sysconf("SC_PAGE_SIZE") / MIB
    return None


def peak_rss() -> float | None:
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        return value / MIB
    if sys.platform.startswith("linux"):
        return value * 1024 / MIB
    return None


def fixture_points(graph):
    rows = json.loads((ROOT / "data" / "restaurants.json").read_text(encoding="utf-8"))
    mock = [(row["latitude"], row["longitude"]) for row in rows]
    nodes = Random(SEED).sample(sorted(graph), 100)
    sample = [(graph.nodes[node]["y"], graph.nodes[node]["x"]) for node in nodes]
    return mock, sample


def worker(mode: str) -> dict:
    times, rss = {}, {"initial": current_rss()}

    def measure(label, operation):
        start = perf_counter()
        result = operation()
        times[label] = (perf_counter() - start) * 1000
        return result

    cold_start = perf_counter()
    start = perf_counter()
    if mode in {"osmnx-import", "osmnx"}:
        import osmnx as ox
    if mode == "osmnx":
        import networkx as nx
        from experiments import walking_network_poc as poc
    elif mode == "light":
        import networkx as nx
        from experiments.lightweight_routing import LightweightRouting, load_compact_network
    times["import"] = (perf_counter() - start) * 1000
    rss["import"] = current_rss()
    if mode in {"blank", "osmnx-import"}:
        gc.collect()
        rss["stable"] = current_rss()
        return {"ms": times, "rss_mib": rss, "peak_mib": peak_rss()}

    if mode == "osmnx":
        graph = measure("load_graph", lambda: ox.io.load_graphml(GRAPHML))
        rss["load_graph"] = current_rss()
        measure("validate_graph", lambda: poc.validate_graph(graph))
        rss["validated_graph"] = current_rss()
        snap = lambda points: poc.snap_coordinates(graph, points)
        route = lambda points, cutoff: poc.route_batch(graph, CENTER, points, cutoff=cutoff)
    else:
        graph = measure("load_graph", lambda: load_compact_network(COMPACT))
        rss["load_graph"] = current_rss()
        engine = measure("build_index", lambda: LightweightRouting(graph))
        rss["build_index"] = current_rss()
        snap = engine.snap_coordinates
        route = lambda points, cutoff: engine.route_batch(CENTER, points, cutoff=cutoff)
    times["cold_ready"] = (perf_counter() - cold_start) * 1000

    mock, sample = fixture_points(graph)
    route(mock, None)  # Warm both paths before timed queries.
    measure("warm_snap_101", lambda: snap([CENTER, *sample]))
    source = snap([CENTER])[0].node
    for cutoff in (None, CUTOFF):
        label = "cutoff" if cutoff is not None else "full"
        measure(f"warm_dijkstra_{label}", lambda: nx.single_source_dijkstra_path_length(
            graph, source, weight="length", cutoff=cutoff
        ))
        for points in (mock, sample):
            measure(f"warm_batch_{len(points)}_{label}", lambda: route(points, cutoff))

    rss["query"] = current_rss()
    if mode == "osmnx":
        # The original API builds and discards a BallTree inside each snap.
        # Sample its constructor separately, outside all timed warm queries.
        constructor = ox.distance.BallTree

        def observed_index(*args, **kwargs):
            tree = measure("build_index", lambda: constructor(*args, **kwargs))
            rss["build_index"] = current_rss()
            return tree

        ox.distance.BallTree = observed_index
        try:
            snap([CENTER, *sample])
        finally:
            ox.distance.BallTree = constructor
    gc.collect()
    rss["stable"] = current_rss()
    return {"ms": times, "rss_mib": rss, "peak_mib": peak_rss()}


def compare() -> dict:
    import networkx as nx
    import osmnx as ox
    from experiments import walking_network_poc as poc
    from experiments.lightweight_routing import LightweightRouting, load_compact_network
    from experiments.routing_common import route_from_snaps
    from services.distance import haversine_distance

    original = ox.io.load_graphml(GRAPHML)
    compact = load_compact_network(COMPACT)
    with GRAPHML.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    if digest != compact.graph["metadata"]["graphml_sha256"]:
        raise ValueError("compact network was exported from a different GraphML")
    if set(original) != set(compact) or any(
        (original.nodes[node]["y"], original.nodes[node]["x"])
        != (compact.nodes[node]["y"], compact.nodes[node]["x"]) for node in original
    ):
        raise ValueError("node or coordinate mismatch")
    expected = {}
    for u, v, attrs in original.edges(data=True):
        expected[u, v] = min(attrs["length"], expected.get((u, v), math.inf))
    if expected != {(u, v): attrs["length"] for u, v, attrs in compact.edges(data=True)}:
        raise ValueError("directed edges or minimum lengths differ")

    def equivalent(a, b, absolute=ATOL, relative=RTOL):
        if a is None or b is None:
            return a is b
        return math.isclose(a, b, rel_tol=relative, abs_tol=absolute)

    map_sizes = []
    map_maximum = 0.0
    for source in Random(SEED).sample(sorted(original), 10):
        before = nx.single_source_dijkstra_path_length(original, source, weight="length")
        after = nx.single_source_dijkstra_path_length(compact, source, weight="length")
        if before.keys() != after.keys() or any(not equivalent(before[n], after[n]) for n in before):
            raise ValueError(f"shortest-path map mismatch at node {source}")
        map_sizes.append(len(before))
        map_maximum = max(map_maximum, max(abs(before[n] - after[n]) for n in before))

    engine = LightweightRouting(compact)
    mock, sample = fixture_points(original)
    points = [p for _, p in poc.LANDMARKS] + mock + sample
    original_snaps = poc.snap_coordinates(original, [CENTER, *points])
    compact_snaps = engine.snap_coordinates([CENTER, *points])
    differences = []
    for index, (point, prior, current) in enumerate(zip([CENTER, *points], original_snaps, compact_snaps)):
        if prior.node != current.node:
            coordinates = [(original.nodes[n]["y"], original.nodes[n]["x"])
                           for n in (prior.node, current.node)]
            distances = [haversine_distance(*point, *node) for node in coordinates]
            reason = ("same_position" if coordinates[0] == coordinates[1] else
                      "equidistant" if equivalent(*distances, absolute=5e-8) else "mismatch")
            differences.append({"index": index, "point": point, "nodes": [prior.node, current.node],
                                "node_points": coordinates, "reason": reason})
        if not equivalent(prior.meters, current.meters, relative=SNAP_RADIUS_RTOL):
            raise ValueError(f"snap distance mismatch at {point}")
    if any(item["reason"] == "mismatch" for item in differences):
        raise ValueError(f"nearest-node mismatches: {differences}")

    route_differences = []
    maxima = dict.fromkeys(("graph_m", "total_m", "walking_minutes",
                            "origin_snap_m", "destination_snap_m"), 0.0)
    tied_destinations = {item["index"] - 1 for item in differences}
    for cutoff in (None, CUTOFF):
        prior_routes = poc.route_batch(original, CENTER, points, cutoff=cutoff)
        current_routes = engine.route_batch(CENTER, points, cutoff=cutoff)
        for i, (prior, current) in enumerate(zip(prior_routes, current_routes)):
            deviations = []
            if (prior.status, prior.warnings) != (current.status, current.warnings):
                deviations.append("status_or_warnings")
            for field in maxima:
                a, b = getattr(prior, field), getattr(current, field)
                if a is not None and b is not None:
                    maxima[field] = max(maxima[field], abs(a - b))
                tolerance = RTOL if field == "graph_m" else SNAP_RADIUS_RTOL
                if not equivalent(a, b, relative=tolerance):
                    deviations.append(field)
            if deviations:
                if i not in tied_destinations and -1 not in tied_destinations:
                    raise ValueError(f"unexplained route mismatch at {points[i]}: {deviations}")
                route_differences.append({"index": i + 1, "point": points[i], "cutoff": cutoff,
                                          "fields": deviations,
                                          "original": [prior.status, prior.total_m],
                                          "compact": [current.status, current.total_m]})

    # Compare edge inclusion at the exact cutoff using the same snaps in both
    # graphs, isolating graph behavior from OSMnx's different Earth radius.
    boundary_checks = 0
    for point, snap in zip(points, compact_snaps[1:]):
        snaps = [compact_snaps[0], snap]
        [result] = route_from_snaps(compact, CENTER, [point], snaps, snap_limit=150)
        if result.status != "reachable" or not result.total_m:
            continue
        for cutoff in (result.total_m, math.nextafter(result.total_m, 0.0)):
            before = route_from_snaps(original, CENTER, [point], snaps, snap_limit=150, cutoff=cutoff)
            after = route_from_snaps(compact, CENTER, [point], snaps, snap_limit=150, cutoff=cutoff)
            if before != after or (after[0].status == "reachable") != (cutoff == result.total_m):
                raise ValueError(f"cutoff boundary mismatch at {point}")
            boundary_checks += 1

    return {"road_atol": ATOL, "road_rtol": RTOL, "snap_rtol": SNAP_RADIUS_RTOL,
            "map_sizes": map_sizes, "map_max_abs_m": map_maximum,
            "route_cases": len(points) * 2, "snap_cases": len(points) + 1,
            "snap_id_differences": differences, "route_differences": route_differences,
            "boundary_checks": boundary_checks, "route_max_abs_differences": maxima,
            "graphml_sha256": digest}


def describe(values):
    return {"median": median(values), "min": min(values), "max": max(values)}


def profile(runs: int) -> dict:
    from importlib.metadata import version

    results = {mode: [] for mode in ("blank", "osmnx-import", "osmnx", "light")}
    for _ in range(runs):
        for mode in results:
            start = perf_counter()
            output = subprocess.check_output(
                [sys.executable, "-m", MODULE, "--worker", mode], text=True, timeout=120
            )
            elapsed = (perf_counter() - start) * 1000
            record = json.loads(output)
            record["ms"]["process_elapsed"] = elapsed
            results[mode].append(record)
    summary = {}
    for mode, records in results.items():
        summary[mode] = {
            section: {key: (None if any(value is None for value in values) else describe(values))
                      for key in records[0][section]
                      if (values := [record[section][key] for record in records])}
            for section in ("ms", "rss_mib")
        }
        peaks = [record["peak_mib"] for record in records]
        summary[mode]["peak_mib"] = None if any(value is None for value in peaks) else describe(peaks)
    return {
        "environment": {"python": sys.version, "platform": platform.platform(),
                        "packages": {name: version(name) for name in ("osmnx", "networkx", "numpy", "scipy")}},
        "conditions": {"runs": runs, "seed": SEED, "origin": CENTER, "cutoff_m": CUTOFF,
                       "speed_m_per_min": 75, "snap_limit_m": 150,
                       "destinations": "5 Wikidata places, 30 mock restaurants, 100 sampled OSM nodes",
                       "rss": "current: proc_pidinfo on macOS or /proc/self/statm on Linux; peak: getrusage",
                       "graphml_bytes": GRAPHML.stat().st_size, "compact_bytes": COMPACT.stat().st_size},
        "raw": results, "summary": summary, "consistency": compare(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--output", type=Path, default=DIRECTORY / "routing-benchmark.json")
    parser.add_argument("--worker", choices=("blank", "osmnx-import", "osmnx", "light"),
                        help=argparse.SUPPRESS)
    if (args := parser.parse_args()).worker:
        print(json.dumps(worker(args.worker)))
        return
    if args.runs < 5:
        parser.error("--runs must be at least 5")
    report = profile(args.runs)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    print(json.dumps(report["consistency"], ensure_ascii=False, indent=2))
    print(f"Full report: {args.output}")


if __name__ == "__main__":
    main()
