import math
import subprocess
import sys

import pytest

nx = pytest.importorskip("networkx")
pytest.importorskip("numpy")
pytest.importorskip("scipy")

from experiments.lightweight_routing import LightweightRouting, unit_vectors
from services.distance import haversine_distance


def make_graph(*points):
    graph = nx.DiGraph(crs="EPSG:4326")
    for node, latitude, longitude in points:
        graph.add_node(node, y=latitude, x=longitude)
    return graph


def test_spherical_coordinates_and_antimeridian():
    vectors = unit_vectors([(0, 0), (0, 90), (90, 42), (-90, -170)])
    assert vectors.flatten().tolist() == pytest.approx([1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, -1])
    engine = LightweightRouting(make_graph((1, 0, 179.9), (2, 0, -179.8), (3, 0, 0)))
    assert [snap.node for snap in engine.snap_coordinates([(0, -179.99), (0, 0)])] == [1, 3]
    assert engine.snap_coordinates([]) == []


def test_duplicate_coordinates_and_equidistant_ties():
    graph = make_graph((9, 0, 1), (7, 0, -1), (3, 0, 1))
    snaps = LightweightRouting(graph).snap_coordinates([(0, 1), (0, 0)])
    assert [snap.node for snap in snaps] == [3, 3]
    assert snaps[0].meters == 0
    assert snaps[1].meters == haversine_distance(0, 0, 0, 1)


@pytest.mark.parametrize("point", [(91, 0), (0, 181), (float("nan"), 0)])
def test_invalid_query_coordinates(point):
    engine = LightweightRouting(make_graph((1, 0, 0)))
    with pytest.raises(ValueError):
        engine.snap_coordinates([point])


def test_singleton_index_and_identical_query():
    engine = LightweightRouting(make_graph((1, 25.017, 121.539)))
    point = (25.0171, 121.539)
    [result] = engine.route_batch(point, [point], cutoff=0)
    assert result.status == "same_coordinate"
    assert result.origin_snap_m > 0
    assert result.total_m == result.walking_minutes == 0
    assert result.ratio is None


def test_batch_search_and_cutoff(graph_search_counter):
    graph = make_graph((1, 0, 0), (2, 0, 0.001), (3, 0, 0.002))
    graph.add_edge(1, 2, length=120)
    engine = LightweightRouting(graph)
    origin, target = (0.0001, 0), (0.0002, 0.001)
    result, missing, too_far = engine.route_batch(origin, [target, (0, 0.002), (1, 0)])
    assert graph_search_counter == [1]
    assert result.graph_m == 120
    assert result.total_m == result.origin_snap_m + 120 + result.destination_snap_m
    assert result.walking_minutes == result.total_m / 75
    assert missing.status == "unreachable" and missing.total_m is None
    assert too_far.warnings == ("destination_snap_too_far",)
    assert engine.route_batch(origin, [target], cutoff=result.total_m) == [result]
    [bottom] = engine.route_batch(origin, [target], cutoff=math.nextafter(result.total_m, 0))
    assert bottom.status == "beyond_cutoff" and bottom.total_m is None
    [far_origin] = engine.route_batch((1, 0), [target])
    assert far_origin.warnings == ("origin_snap_too_far",)
    assert graph.number_of_edges() == 1


@pytest.fixture
def graph_search_counter(monkeypatch):
    old = nx.single_source_dijkstra_path_length
    calls = []

    def counted(graph, source, **kwargs):
        calls.append(source)
        return old(graph, source, **kwargs)

    monkeypatch.setattr(nx, "single_source_dijkstra_path_length", counted)
    return calls


def test_import_has_no_gis_or_io_side_effects():
    completed = subprocess.run([sys.executable, "-c", """
import sys
from pathlib import Path
import subprocess
original_open = Path.open
def guarded_open(path, *args, **kwargs):
    assert "routing" not in path.parts, "routing data was opened on import"
    return original_open(path, *args, **kwargs)
def fail(*args, **kwargs):
    raise AssertionError("a subprocess was started on import")
Path.open = guarded_open
subprocess.Popen = fail
import experiments.lightweight_routing
import experiments.benchmark_routing_memory
assert not {'osmnx', 'geopandas', 'shapely', 'pyproj', 'sklearn'} & sys.modules.keys()
"""], capture_output=True, text=True, timeout=30)
    assert completed.returncode == 0, completed.stderr
