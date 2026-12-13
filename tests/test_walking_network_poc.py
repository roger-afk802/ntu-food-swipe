import subprocess
import sys
from copy import deepcopy

import pytest

nx = pytest.importorskip("networkx")
pytest.importorskip("osmnx")

from experiments import walking_network_poc as poc

A = (25.017, 121.539)
B = (25.017, 121.540)
C = (25.017, 121.541)
ISLAND = (25.018, 121.541)


@pytest.fixture
def graph():
    network = nx.MultiDiGraph(crs="EPSG:4326")
    for node, (lat, lon) in enumerate((A, B, C, ISLAND)):
        network.add_node(node, x=lon, y=lat)
    network.add_edge(0, 1, length=160)
    network.add_edge(0, 1, length=100)
    network.add_edge(1, 2, length=120)
    network.add_edge(0, 2, length=250)
    poc.validate_graph(network)
    return network


def test_weighted_parallel_edges_and_batch_use_one_search(graph, monkeypatch):
    search = nx.single_source_dijkstra_path_length
    calls = []

    def counted(*args, **kwargs):
        calls.append(kwargs)
        return search(*args, **kwargs)

    monkeypatch.setattr(nx, "single_source_dijkstra_path_length", counted)
    original = deepcopy(nx.node_link_data(graph, edges="edges"))
    first, second, island = poc.route_batch(graph, A, [B, C, ISLAND])
    assert len(calls) == 1
    assert (first.graph_m, second.graph_m) == (100, 220)
    assert second.walking_minutes == pytest.approx(220 / 75)
    assert second.straight_minutes == pytest.approx(second.haversine_m / 75)
    assert second.ratio == pytest.approx(220 / second.haversine_m)
    assert island.status == "unreachable"
    assert island.graph_m is island.total_m is island.walking_minutes is None
    assert nx.node_link_data(graph, edges="edges") == original


def test_directed_edges_are_not_reversed(graph):
    [result] = poc.route_batch(graph, C, [A])
    assert result.status == "unreachable"


def test_same_off_node_coordinate_does_not_add_connectors(graph):
    point = (25.0171, A[1])
    [result] = poc.route_batch(graph, point, [point], cutoff=0)
    assert result.status == "same_coordinate"
    assert result.origin_snap_m > 0 and result.destination_snap_m > 0
    assert result.graph_m == result.total_m == result.walking_minutes == 0
    assert result.haversine_m == result.straight_minutes == 0
    assert result.ratio is None


def test_connectors_and_cutoff_boundary(graph):
    origin = (25.0171, A[1])
    end = (25.0172, B[1])
    [result] = poc.route_batch(graph, origin, [end])
    assert result.graph_m == 100
    assert result.origin_snap_m == pytest.approx(11.12, abs=0.02)
    assert result.destination_snap_m == pytest.approx(22.24, abs=0.02)
    total = result.total_m
    assert total == pytest.approx(sum((100, result.origin_snap_m, result.destination_snap_m)))
    assert poc.route_batch(graph, origin, [end], cutoff=total) == [result]
    [over] = poc.route_batch(graph, origin, [end], cutoff=total - 0.1)
    assert over.status == "beyond_cutoff"
    assert over.total_m is None
    [unknown] = poc.route_batch(graph, origin, [end], cutoff=50)
    assert unknown.status == "unreachable_or_beyond_cutoff"


@pytest.mark.parametrize("point", [(91, 0), (0, 181), (float("nan"), 0)])
def test_invalid_coordinates(graph, point):
    with pytest.raises(ValueError):
        poc.route_batch(graph, A, [point])
    with pytest.raises(ValueError):
        poc.route_batch(graph, point, [A])


def test_snap_limit_warns_for_both_ends(graph):
    point = (25.018, A[1])
    [origin] = poc.route_batch(graph, point, [B], snap_limit=10)
    [destination] = poc.route_batch(graph, A, [point], snap_limit=10)
    assert origin.status == destination.status == "snap_too_far"
    assert origin.warnings == ("origin_snap_too_far",)
    assert destination.warnings == ("destination_snap_too_far",)
    assert origin.total_m is destination.total_m is None


@pytest.mark.parametrize("weight", [None, -1, float("nan"), float("inf")])
def test_invalid_edge_weights(graph, weight):
    graph.edges[0, 1, 0]["length"] = weight
    with pytest.raises(ValueError, match="length"):
        poc.validate_graph(graph)


def test_cache_reused_and_missing_cache_requires_download(graph, tmp_path, monkeypatch):
    monkeypatch.setattr(poc, "DIRECTORY", tmp_path)
    with pytest.raises(FileNotFoundError, match="--download"):
        poc.load_network(False)
    poc.ox.io.save_graphml(graph, tmp_path / "walking_network.graphml")

    def fail(*args, **kwargs):
        pytest.fail("cached graph should not start a download")

    monkeypatch.setattr(poc.subprocess, "run", fail)
    assert poc.load_network(True).number_of_edges() == 4


def test_failed_download_does_not_publish_partial_graph(tmp_path, monkeypatch):
    monkeypatch.setattr(poc, "DIRECTORY", tmp_path)

    def fail(command, *, check, timeout):
        assert check and timeout == poc.DOWNLOAD_TIMEOUT
        from pathlib import Path

        (Path(command[-1]) / "walking_network.graphml").write_text("partial")
        raise subprocess.TimeoutExpired(command, timeout)

    monkeypatch.setattr(poc.subprocess, "run", fail)
    with pytest.raises(subprocess.TimeoutExpired):
        poc.load_network(True)
    assert list(tmp_path.iterdir()) == []


def test_import_starts_no_download():
    subprocess.run(
        [sys.executable, "-c", """
import osmnx as ox
def fail(*args, **kwargs):
    raise AssertionError("attempted download")
ox.graph.graph_from_point = fail
import experiments.walking_network_poc
"""], check=True, timeout=30,
    )
