import json
import math
from random import Random

import networkx as nx
import pytest

from schemas import UserHistory, UserPreferences
from services import distance_provider as providers
from services.distance import estimate_walking_minutes, haversine_distance
from services.distance_provider import (
    DistanceDestination,
    DistanceProviderUnavailable,
    HaversineDistanceProvider,
    WalkingNetworkDistanceProvider,
    get_distance_provider,
)
from services.recommender import recommend_restaurants
from test_recommender import NOW, REQUEST, restaurant

ORIGIN = (25.017, 121.5391)
DESTINATION = (25.018, 121.5391)
ROAD_END = (25.018, 121.539)


@pytest.fixture
def network(tmp_path, monkeypatch):
    # Node 3 is directly at the destination, but has no incident edges.
    payload = {
        "format_version": 1,
        "metadata": {
            "format_version": 1, "crs": "EPSG:4326", "directed": True,
            "original_nodes": 5, "original_edges": 2, "compact_nodes": 5,
            "compact_edges": 2, "merged_parallel_edges": 0,
        },
        "nodes": [[1, 25.017, 121.539], [2, *ROAD_END], [3, *DESTINATION],
                  [4, 25.019, 121.539], [5, 25.020, 121.539]],
        "edges": [[1, 2, 120.0], [4, 5, 120.0]],
    }
    path = tmp_path / "graph.json"
    path.write_text(json.dumps(payload))
    monkeypatch.setattr(providers, "C_CONTENT_SHA256", providers.walking_network_checksum(payload))
    return path


def test_haversine_matches_original_and_keeps_input_order():
    first, second = HaversineDistanceProvider().estimate_batch(
        ORIGIN, [DistanceDestination("first", DESTINATION), DistanceDestination("second", ORIGIN)]
    )
    assert first.distance_meters == haversine_distance(*ORIGIN, *DESTINATION)
    assert first.walking_minutes == estimate_walking_minutes(first.distance_meters)
    assert first.distance_method == "haversine"
    assert (first.restaurant_id, second.restaurant_id, second.distance_meters) == ("first", "second", 0)


def test_index_is_shared_by_path_and_excludes_only_isolated_nodes(network):
    provider = WalkingNetworkDistanceProvider(network)
    router = provider.ensure_available()
    assert WalkingNetworkDistanceProvider(network).ensure_available() is router
    assert 3 in router.graph
    assert router.snap_coordinates([DESTINATION, (25.019, 121.539)])[0].node == 2
    assert router.snap_coordinates([(25.019, 121.539)])[0].node == 4


def test_both_connectors_and_cutoff_precision(network):
    provider = WalkingNetworkDistanceProvider(network)
    items = [DistanceDestination("candidate", DESTINATION)]
    start_snap = haversine_distance(*ORIGIN, 25.017, 121.539)
    end_snap = haversine_distance(*DESTINATION, *ROAD_END)
    meters = start_snap + 120 + end_snap
    minutes = estimate_walking_minutes(meters)
    [boundary] = provider.estimate_batch(ORIGIN, items, max_walking_minutes=minutes)
    [below] = provider.estimate_batch(ORIGIN, items, max_walking_minutes=math.nextafter(minutes, 0))
    assert boundary.status == "ok"
    assert (boundary.origin_snap_m, boundary.destination_snap_m) == (start_snap, end_snap)
    assert (boundary.distance_meters, boundary.walking_minutes) == (meters, minutes)
    assert (below.status, below.distance_meters, below.walking_minutes) == ("beyond_cutoff", None, None)


@pytest.mark.parametrize("limit,status", [(None, "unreachable"), (10, "unreachable_or_beyond_cutoff")])
def test_no_path_and_snap_failures(network, limit, status):
    provider = WalkingNetworkDistanceProvider(network)
    disconnected, too_far = provider.estimate_batch(
        ORIGIN, [DistanceDestination("disconnected", (25.019, 121.539)),
                 DistanceDestination("too far", (26, 121.539))],
        max_walking_minutes=limit,
    )
    assert (disconnected.status, disconnected.distance_meters) == (status, None)
    assert too_far.status == "snap_too_far"
    assert too_far.warnings == ("destination_snap_too_far",)
    [bad_start] = provider.estimate_batch((26, 121.539), [DistanceDestination("end", DESTINATION)])
    assert bad_start.walking_minutes is None
    assert bad_start.warnings == ("origin_snap_too_far",)


@pytest.mark.parametrize("content", [None, "{", '{"metadata": {}, "nodes": [], "edges": []}'])
def test_missing_corrupt_and_wrong_network_are_explicit(tmp_path, monkeypatch, content):
    path = tmp_path / "invalid.json"
    if content is not None:
        path.write_text(content)
    monkeypatch.setenv("DISTANCE_METHOD", "walking_network")
    monkeypatch.setenv("WALKING_NETWORK_PATH", str(path))
    with pytest.raises(DistanceProviderUnavailable, match="Walking network"):
        get_distance_provider()
    [result] = WalkingNetworkDistanceProvider(path).estimate_batch(
        ORIGIN, [DistanceDestination("candidate", DESTINATION)]
    )
    assert result.status == "network_unavailable"
    assert result.distance_meters is result.walking_minutes is None
    with pytest.raises(DistanceProviderUnavailable):
        recommend_restaurants([restaurant("candidate")], REQUEST, UserPreferences(user_id="new", preferred_cuisines=[]),
                              UserHistory(user_id="new"), NOW)


def test_checksum_keeps_weights_and_provenance(network):
    payload = json.loads(network.read_bytes())
    expected = providers.walking_network_checksum(payload)
    payload["nodes"].reverse()
    payload["metadata"]["converted_at"] = "different export time"
    payload["metadata"]["graphml_sha256"] = "different GraphML serialization"
    assert providers.walking_network_checksum(payload) == expected
    payload["edges"][0][2] += 1
    assert providers.walking_network_checksum(payload) != expected
    payload["edges"][0][2] -= 1
    payload["metadata"]["source"] = "different source"
    assert providers.walking_network_checksum(payload) != expected


def test_recommendation_calls_one_dijkstra_preserves_scores_and_exploration(network, monkeypatch):
    provider = WalkingNetworkDistanceProvider(network)
    calls = []
    run_dijkstra = nx.single_source_dijkstra_path_length

    def track(*args, **kwargs):
        calls.append(kwargs)
        return run_dijkstra(*args, **kwargs)

    monkeypatch.setattr(nx, "single_source_dijkstra_path_length", track)
    request = REQUEST.model_copy(update={"latitude": ORIGIN[0], "longitude": ORIGIN[1]})
    candidates = [
        restaurant(str(i), latitude=DESTINATION[0], longitude=DESTINATION[1],
                   is_open=None, price_min=None)
        for i in range(13)
    ] + [restaurant("closed", is_open=False), restaurant("expensive", price_min=201)]
    preferences = UserPreferences(user_id="new", preferred_cuisines=["noodles"])
    history = UserHistory(user_id="new")

    def recommend(items, distance_provider):
        return recommend_restaurants(items, request, preferences, history, NOW, Random(42),
                                     distance_provider=distance_provider)

    walking = recommend(candidates, provider)
    assert len(calls) == 1 and calls[0]["cutoff"] >= 1125
    assert walking == recommend(candidates, provider)
    straight = recommend(candidates, HaversineDistanceProvider())
    assert walking.eligible_count == straight.eligible_count == 13
    assert [item.restaurant.id for item in walking.restaurants] == [
        item.restaurant.id for item in straight.restaurants
    ]
    assert [item.is_exploration for item in walking.restaurants] == [False] * 6 + [True] * 4
    for item, baseline in zip(walking.restaurants, straight.restaurants, strict=True):
        assert item.distance_method == "walking_network"
        assert item.score_breakdown == baseline.score_breakdown
        assert item.reasons == baseline.reasons
        assert item.warnings == ["open_status_unknown", "budget_fit_unknown"]
    assert recommend([], provider).eligible_count == 0
    assert recommend([restaurant("closed", is_open=False)], provider).eligible_count == 0
    assert len(calls) == 2
