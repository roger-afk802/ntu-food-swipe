import pytest

from experiments.pedestrian_policy import node_policy, way_policy


@pytest.mark.parametrize(("tags", "expected"), [
    ({"oneway": "yes"}, (True, True)),
    ({"junction": "roundabout", "oneway": "-1"}, (True, True)),
    ({"oneway:foot": "yes"}, (True, False)),
    ({"oneway:foot": "-1"}, (False, True)),
    ({"oneway": "yes", "oneway:foot": "no"}, (True, True)),
    ({"foot:forward": "no", "foot:backward": "yes"}, (False, True)),
    ({"foot:forward": "yes", "foot:backward": "no"}, (True, False)),
    ({"oneway:foot": "yes", "foot:forward": "no", "foot:backward": "yes"}, (False, False)),
    ({"foot": "no", "access": "yes"}, (False, False)),
    ({"access": "no"}, (False, False)),
    ({"access": "private"}, (False, False)),
    ({"foot": "yes", "access": "private"}, (True, True)),
    ({"foot:backward": "yes", "access": "no"}, (False, True)),
    ({"foot": "no", "foot:forward": "yes"}, (False, False)),
    ({"access": "customers"}, (False, False)),
    ({"access": "destination"}, (False, False)),
    ({"foot": "use_sidepath"}, (False, False)),
    ({"highway": "footway", "footway": "crossing", "foot": "designated"}, (True, True)),
    ({"service": "driveway"}, (False, False)),
    ({"service": "driveway", "access": "permissive"}, (True, True)),
])
def test_way_permissions(tags, expected):
    result = way_policy(tags)
    assert (result.forward, result.backward) == expected
    assert result.public_passage == any(expected)
    assert result.reasons


@pytest.mark.parametrize("tags", [
    {"foot": "yes", "foot:conditional": "no @ (22:00-06:00)"},
    {"access:conditional": "yes @ (Mo-Fr)"},
    {"oneway:foot": "reversible"},
    {"foot": "unrecognized"},
    {"service": "driveway"},
])
def test_uncertain_way_is_explained_and_blocked(tags):
    decision = way_policy(tags)
    assert decision.unknown and not decision.public_passage and decision.reasons


@pytest.mark.parametrize(("tags", "allowed", "unknown"), [
    ({"barrier": "gate", "foot": "no"}, False, False),
    ({"barrier": "gate", "foot": "yes", "access": "private"}, True, False),
    ({"barrier": "lift_gate"}, False, True),
    ({"barrier": "gate", "access": "yes", "opening_hours": "Mo-Fr 09:00-17:00"}, False, True),
    ({"barrier": "gate", "foot": "yes", "locked": "yes"}, False, False),
    ({"barrier": "bollard"}, True, False),
    ({"barrier": "kerb", "foot": "no"}, False, False),
    ({"highway": "crossing", "crossing": "traffic_signals"}, True, False),
    ({"access": "no"}, False, False),
])
def test_node_permissions(tags, allowed, unknown):
    decision = node_policy(tags)
    assert decision.forward == decision.backward == allowed
    assert decision.unknown == unknown


def test_filter_parallel_and_barrier_before_simplification_and_compaction(tmp_path):
    nx = pytest.importorskip("networkx")
    ox = pytest.importorskip("osmnx")
    pytest.importorskip("numpy")
    pytest.importorskip("scipy")
    from experiments.export_compact_network import compact_network, write_compact
    from experiments.lightweight_routing import load_compact_network
    from experiments.pedestrian_policy_experiment import prune

    graph = nx.MultiDiGraph(crs="EPSG:4326")
    for n in range(1, 7):
        graph.add_node(n, y=25, x=121 + n / 1000)
    for u, v, way, length in (
        (1, 2, 10, 1), (1, 2, 11, 5), (2, 3, 11, 6), (3, 4, 11, 7),
        (1, 5, 11, 1), (5, 4, 11, 1), (4, 6, 12, 1),
    ):
        graph.add_edge(u, v, osmid=way, reversed=False, length=length)
        graph.add_edge(v, u, osmid=way, reversed=True, length=length)
    ways = {10: way_policy({"access": "no"}), 11: way_policy({}),
            12: way_policy({"oneway:foot": "-1"})}
    nodes = {n: node_policy({"barrier": "gate", "foot": "no"} if n == 5 else {})
             for n in graph}
    counts, _ = prune(graph, ways, nodes)
    assert counts == {"way": 3, "node": 4}
    assert 5 not in graph and not graph.has_edge(4, 6) and graph.has_edge(6, 4)
    assert [edge["osmid"] for edge in graph[1][2].values()] == [11]
    simplified = ox.simplification.simplify_graph(graph)
    assert len(simplified) < len(graph)
    path = tmp_path / "compact.json"
    write_compact(compact_network(simplified, {}), path)
    compact = load_compact_network(path)
    for u in simplified:
        for v in simplified:
            for variant in (simplified, compact):
                a = nx.single_source_dijkstra_path_length(graph, u, weight="length")
                b = nx.single_source_dijkstra_path_length(variant, u, weight="length")
                assert a.get(v) == b.get(v)
    assert nx.shortest_path_length(compact, 1, 4, weight="length") == 18
