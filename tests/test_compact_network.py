import json
from copy import deepcopy

import pytest

nx = pytest.importorskip("networkx")
pytest.importorskip("numpy")
pytest.importorskip("scipy")

from experiments.export_compact_network import compact_network, write_compact
from experiments.lightweight_routing import load_compact_network


@pytest.fixture
def graph():
    graph = nx.MultiDiGraph(crs="epsg:4326")
    graph.add_node(42, y=25.0170000001, x=121.539)
    graph.add_node(11, y=25.018, x=121.541)
    graph.add_node(666, y=25.019, x=121.542)
    graph.add_edge(42, 11, length=120.00000000001)
    graph.add_edge(42, 11, length=150)
    graph.add_edge(11, 42, length=200)
    graph.add_edge(11, 11, length=0)
    return graph


def test_compact_round_trip_and_shortest_paths(graph, tmp_path):
    original = deepcopy(nx.node_link_data(graph, edges="edges"))
    payload = compact_network(graph, {"source": "fixture"})
    destination = tmp_path / "network.json"
    write_compact(payload, destination)
    result = load_compact_network(destination)
    assert result.is_directed() and not result.is_multigraph()
    assert dict(result.nodes(data=True)) == dict(graph.nodes(data=True))
    assert result[42][11]["length"] == 120.00000000001
    assert result[11][42]["length"] == 200
    assert result[11][11]["length"] == 0
    assert result.degree[666] == 0
    assert payload["metadata"]["merged_parallel_edges"] == 1
    for node in graph:
        assert nx.single_source_dijkstra_path_length(
            graph, node, weight="length"
        ) == nx.single_source_dijkstra_path_length(result, node, weight="length")
    assert nx.node_link_data(graph, edges="edges") == original


@pytest.mark.parametrize(
    ("section", "key", "value"),
    [
        (None, "format_version", 2),
        ("metadata", "crs", "EPSG:3857"),
        ("metadata", "directed", 1),
        ("metadata", "compact_nodes", 23),
        ("metadata", "original_edges", 100),
        ("metadata", "format_version", True),
        (None, "nodes", [[1, 0, 0], [1, 1, 1]]),
        (None, "nodes", [[1, 91, 0]]),
        (None, "nodes", [[1, 0, float("nan")]]),
        (None, "nodes", [[True, 0, 0]]),
        (None, "edges", [[42, 999, 1]]),
        (None, "edges", [[42, 11, -1]]),
        (None, "edges", [[42, 11, float("inf")]]),
        (None, "edges", [[42, 11, True]]),
        (None, "edges", [[42, 11, 3], [42, 11, 4]]),
        (None, "edges", [[42, 11]]),
    ],
)
def test_rejects_invalid_payload(graph, tmp_path, section, key, value):
    payload = compact_network(graph, {})
    target = payload if section is None else payload[section]
    target[key] = value
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(payload))
    with pytest.raises(ValueError):
        load_compact_network(path)


@pytest.mark.parametrize("length", [-1, float("inf"), float("nan"), None, "1"])
def test_export_rejects_invalid_length(graph, length):
    graph[42][11][0]["length"] = length
    with pytest.raises(ValueError, match="length"):
        compact_network(graph, {})


def test_safe_write_preserves_original_on_serialization_failure(tmp_path):
    path = tmp_path / "network.json"
    write_compact({"valid": 1}, path)
    with pytest.raises(ValueError):
        write_compact({"partial": float("nan")}, path)
    assert path.read_text() == '{"valid":1}'
    assert list(tmp_path.iterdir()) == [path]
