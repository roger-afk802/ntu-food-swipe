from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from config import Settings
from dependencies import get_restaurants, utc_now
from main import create_app
from services.walking_network import LightweightRouting
from schemas import Restaurant
from test_distance_provider import network  # offline compact graph fixture

DEV = Settings(environment="development", enable_dev_auth=True,
               cors_origins=("http://localhost:5173",))
HEADERS = {"X-Dev-User-Id": "user-new"}
OTHER = {"X-Dev-User-Id": "user-active"}
NOW = datetime(2026, 12, 4, 10, tzinfo=timezone.utc)
REQUEST = {"latitude": 25.017, "longitude": 121.539, "max_budget": 200,
           "max_walking_minutes": 15}


def make_client(settings=DEV):
    app = create_app(settings)
    app.dependency_overrides[utc_now] = lambda: NOW
    return TestClient(app, headers=HEADERS)


@pytest.fixture
def client():
    return make_client()


@pytest.mark.parametrize("settings,headers", [
    (Settings(), HEADERS),
    (Settings(enable_dev_auth=True), HEADERS),
    (Settings(environment="development"), HEADERS),
    (DEV, {}),
    (DEV, {"X-Dev-User-Id": "missing"}),
])
def test_auth_rejects_missing_invalid_or_disabled_identity(settings, headers):
    client = TestClient(create_app(settings))
    assert client.get("/health").json() == {"status": "ok"}
    response = client.get("/api/me", headers=headers)
    assert response.status_code == 401
    assert "error" in response.json()


@pytest.mark.parametrize("invalid", [
    {"max_budget": 0}, {"latitude": 91}, {"longitude": -181}, {"meal_period": "brunch"},
    {"dietary_requirements": ["unknown"]}, {"user_id": "user-active"}, {"distance_method": "walking_network"},
    {"max_walking_minutes": "Infinity"},
])
def test_invalid_recommendation_request(client, invalid):
    response = client.post("/api/recommendations", json=REQUEST | invalid)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_input"


def test_recommendation_empty_is_success(client):
    result = client.post("/api/recommendations", json=REQUEST | {"collection_id": "new-empty"})
    assert result.status_code == 200
    assert result.json()["restaurants"] == []
    assert result.json()["diagnostics"]["remaining"]["collection"] == 0


def test_complete_flow(client):
    assert client.get("/api/me").json()["user_id"] == "user-new"
    assert client.get("/api/me", headers=OTHER).json()["user_id"] == "user-active"
    created = client.post("/api/collections", json={"name": "Test", "restaurant_ids": ["restaurant-005"]})
    assert created.status_code == 201
    collection = created.json()
    collection_url = "/api/collections/" + collection["id"]
    request = REQUEST | {"collection_id": collection["id"]}

    def score():
        res = client.post("/api/recommendations", json=request)
        assert res.status_code == 200
        [card] = res.json()["restaurants"]
        assert card["restaurant"]["id"] == "restaurant-005"
        assert card["distance_method"] == "haversine"
        assert card["arrival_at"] and card["open_at_arrival"] is True
        return card["score_breakdown"]

    before = score()
    cuisine = next(item for item in client.post("/api/recommendations", json=request).json()["restaurants"]
                   )["restaurant"]["cuisines"][0]
    assert client.post("/api/preferences", json={
        "preferred_cuisines": [cuisine], "preferred_budget": 200,
    }).status_code == 200
    assert score()["preference_score"] > before["preference_score"]
    swipe = {"restaurant_id": "restaurant-005", "direction": "right", "event_id": "s1"}
    first = client.post("/api/swipes", json=swipe)
    assert first.status_code == 200
    assert client.post("/api/swipes", json=swipe).json() == first.json()
    assert client.post("/api/swipes", json=swipe | {"direction": "left"}).status_code == 409
    assert score()["swipe_score"] > before["swipe_score"]
    assert client.post("/api/swipes", json=swipe | {"event_id": "s2", "direction": "left"}).status_code == 200
    assert client.get("/api/me").json()["swipe_count"] == 2
    assert client.get("/api/me").json()["visit_count"] == 0

    selection = {"restaurant_id": "restaurant-005", "event_id": "select-1"}
    chosen = client.post("/api/visits/select", json=selection)
    assert chosen.status_code == 200
    assert chosen.json()["status"] == "selected"
    assert client.post("/api/visits/select", json=selection).json() == chosen.json()
    assert client.post("/api/visits/select", json=selection | {"restaurant_id": "restaurant-004"}).status_code == 409
    assert score()["recent_meal_score"] == before["recent_meal_score"]
    review = {"visit_id": chosen.json()["visit_id"], "rating": 5, "comment": "mock"}
    assert client.post("/api/reviews", json=review, headers=OTHER).status_code == 404
    saved = client.post("/api/reviews", json=review)
    assert saved.status_code == 200 and saved.json()["restaurant_id"] == "restaurant-005"
    assert client.post("/api/reviews", json=review).json() == saved.json()
    assert client.post("/api/reviews", json=review | {"rating": 4}).status_code == 409
    assert score()["rating_score"] > before["rating_score"]
    assert client.get("/api/me").json()["review_count"] == 1

    assert collection not in client.get("/api/collections", headers=OTHER).json()
    assert client.post("/api/recommendations", headers=OTHER, json=request).status_code == 404
    assert client.patch(collection_url, headers=OTHER, json={"name": "private"}).status_code == 404
    assert client.delete(collection_url, headers=OTHER).status_code == 404
    assert client.patch(collection_url, json={"name": "renamed"}).json()["name"] == "renamed"
    deleted = client.delete(collection_url)
    assert deleted.status_code == 204 and not deleted.content
    assert client.post("/api/recommendations", json=request).status_code == 404
    assert make_client().get("/api/me").json()["swipe_count"] == 0


@pytest.mark.parametrize("path,body,code", [
    ("/swipes", {"event_id": "e", "restaurant_id": "unknown", "direction": "left"}, 404),
    ("/swipes", {"event_id": "e", "restaurant_id": "restaurant-005", "direction": "down"}, 422),
    ("/visits/select", {"restaurant_id": "restaurant-005"}, 422),
    ("/reviews", {"visit_id": "x", "rating": 6}, 422),
    ("/collections", {"name": " ", "restaurant_ids": []}, 422),
    ("/collections", {"name": "X", "restaurant_ids": ["missing"]}, 404),
    ("/collections", {"name": "X", "restaurant_ids": ["restaurant-005"] * 2}, 422),
])
def test_activity_validation(client, path, body, code):
    assert client.post("/api" + path, json=body).status_code == code


def test_patch_validates_optional_fields(client):
    for data in ({}, {"name": None}, {"restaurant_ids": ["restaurant-005"] * 2}):
        assert client.patch("/api/collections/new-empty", json=data).status_code == 422
    response = client.patch("/api/collections/new-empty", json={"restaurant_ids": ["restaurant-005"]})
    assert response.json()["restaurant_ids"] == ["restaurant-005"]
    assert client.patch("/api/collections/new-empty", json={"restaurant_ids": []}).status_code == 200


def test_concurrent_swipe_retry_records_once(client):
    event = {"event_id": "race", "restaurant_id": "restaurant-005", "direction": "right"}
    with ThreadPoolExecutor(max_workers=6) as executor:
        responses = list(executor.map(lambda _: client.post("/api/swipes", json=event), range(12)))
    assert all(response.status_code == 200 and response.json() == responses[0].json()
               for response in responses)
    assert client.get("/api/me").json()["swipe_count"] == 1


def test_walking_network_loads_once_and_returns_routing_mode(network, monkeypatch):
    initialized = []
    original = LightweightRouting.__init__

    def track(self, *args, **kwargs):
        initialized.append(1)
        original(self, *args, **kwargs)

    monkeypatch.setattr(LightweightRouting, "__init__", track)
    settings = Settings(environment="development", enable_dev_auth=True,
                        distance_method="walking_network", walking_network_path=network)
    client = make_client(settings)
    restaurant = Restaurant(id="fixture", name="Fixture", cuisines=[], is_open=True,
                            latitude=25.018, longitude=121.5391)
    client.app.state.restaurants = SimpleNamespace(list_restaurants=lambda: [restaurant])
    for _ in range(2):
        response = client.post("/api/recommendations", json=REQUEST)
        assert response.status_code == 200
        cards = response.json()["restaurants"]
        assert cards and all(card["distance_method"] == "walking_network" for card in cards)
    assert initialized == [1]


@pytest.mark.parametrize("path", [None, Path("/private/missing-network.json")])
def test_walking_network_unavailable_is_sanitized(path):
    settings = Settings(environment="development", enable_dev_auth=True,
                        distance_method="walking_network", walking_network_path=path)
    response = make_client(settings).post("/api/recommendations", json=REQUEST)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "distance_unavailable"
    assert "/private" not in response.text


def test_cors_and_openapi(client):
    headers = {"Access-Control-Request-Method": "POST",
               "Access-Control-Request-Headers": "content-type, x-dev-user-id"}
    allowed = client.options("/api/preferences", headers=headers | {"Origin": "http://localhost:5173"})
    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:5173"
    refused = client.options("/api/preferences", headers=headers | {"Origin": "https://example.org"})
    assert refused.status_code == 400
    assert "access-control-allow-origin" not in refused.headers
    schema = client.get("/openapi.json").json()
    assert set(schema["paths"]) == {
        "/health", "/api/me", "/api/preferences", "/api/recommendations", "/api/swipes",
        "/api/visits/select", "/api/reviews", "/api/collections", "/api/collections/{collection_id}",
        "/api/restaurants/{restaurant_id}/google-place",
    }
    assert schema["components"]["securitySchemes"]["APIKeyHeader"]["name"] == "X-Dev-User-Id"
    assert schema["paths"]["/api/recommendations"]["post"]["responses"]["503"]
    assert client.get("/docs").status_code == client.get("/redoc").status_code == 200


def test_unexpected_error_hides_internal_details():
    app = create_app(DEV)

    def broken_catalog():
        raise RuntimeError("/private/internal-data secret")

    app.dependency_overrides[get_restaurants] = broken_catalog
    client = TestClient(app, headers=HEADERS, raise_server_exceptions=False)
    response = client.post("/api/recommendations", json=REQUEST)
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert "/private" not in response.text


@pytest.mark.parametrize("counts", [
    None, [], {"restaurant-005": -1}, {"restaurant-005": 1.5}, {"restaurant-005": 1.0},
    {"restaurant-005": True}, {"restaurant-005": "1"}, {"restaurant-005": 1_000_001},
    {"invalid id": 2}, {"x" * 129: 1}, {f"r{i}": 1 for i in range(1025)},
])
def test_recommendation_rejects_invalid_exposure_counts(client, counts):
    response = client.post("/api/recommendations", json=REQUEST | {"session_exposure_counts": counts})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_input"


def test_recommendation_exposure_is_optional_and_request_local(client, monkeypatch):
    from random import Random

    import services.selection as selection

    monkeypatch.setattr(selection, "Random", lambda: Random(42))

    def request(counts=None, headers=HEADERS):
        body = REQUEST if counts is None else REQUEST | {"session_exposure_counts": counts}
        response = client.post("/api/recommendations", json=body, headers=headers)
        assert response.status_code == 200
        return response.json()

    baseline = request()
    assert request({}) == baseline
    other_baseline = request(headers=OTHER)
    first = baseline["restaurants"][0]
    penalized = request({first["restaurant"]["id"]: 1_000_000, "missing": 1})
    assert penalized["eligible_count"] == baseline["eligible_count"]
    assert penalized["diagnostics"] == baseline["diagnostics"]
    assert penalized["restaurants"][0]["restaurant"]["id"] != first["restaurant"]["id"]
    assert request() == baseline
    assert request(headers=OTHER) == other_baseline


def test_chain_exemptions_use_only_current_users_private_collections(monkeypatch):
    monkeypatch.setenv("MAJOR_CHAIN_LIMIT", "0")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("ENABLE_DEV_AUTH", "1")
    settings = Settings.from_env()
    assert settings.major_chain_limit == 0
    client = make_client(settings)
    chains = ["chain-one", "chain-two"]
    restaurants = [
        Restaurant(id=identity, name=name, cuisines=cuisines, latitude=25.017, longitude=121.539)
        for identity, name, cuisines in [
            (chains[0], "麥當勞", ["american"]), (chains[1], "摩斯漢堡", ["american"]),
            *((f"local-{i}", f"本地店 {i}", []) for i in range(10)),
        ]
    ]
    client.app.dependency_overrides[get_restaurants] = lambda: SimpleNamespace(list_restaurants=lambda: restaurants)

    collection = client.post("/api/collections", json={"name": "收藏", "restaurant_ids": chains}).json()
    assert client.post("/api/preferences", json={"preferred_cuisines": ["american"]}).status_code == 200

    def ids(response):
        assert response.status_code == 200
        return {item["restaurant"]["id"] for item in response.json()["restaurants"]}

    assert set(chains) <= ids(client.post("/api/recommendations", json=REQUEST))
    assert set(chains).isdisjoint(ids(client.post("/api/recommendations", json=REQUEST, headers=OTHER)))
    selected_request = REQUEST | {"collection_id": collection["id"]}
    assert ids(client.post("/api/recommendations", json=selected_request)) == set(chains)
    assert client.post("/api/recommendations", json=selected_request, headers=OTHER).status_code == 404


@pytest.mark.parametrize("rounds", [None, [], {"invalid id": 2}, {"r": 0}, {"r": True}, {"r": 1_000_001}])
def test_recommendation_rejects_invalid_recent_rounds(client, rounds):
    response = client.post("/api/recommendations", json=REQUEST | {"session_last_exposure_rounds": rounds})
    assert response.status_code == 422


def test_recommendation_routes_from_the_exact_submitted_gps_origin():
    from dependencies import get_provider
    from services.distance_provider import HaversineDistanceProvider

    origins = []

    class RecordingProvider(HaversineDistanceProvider):
        def estimate_batch(self, origin, destinations, *, max_walking_minutes=None):
            origins.append(origin)
            return super().estimate_batch(origin, destinations, max_walking_minutes=max_walking_minutes)

    client = make_client()
    client.app.dependency_overrides[get_provider] = lambda: RecordingProvider()
    gps = {"latitude": 25.014312345678, "longitude": 121.543598765432}

    response = client.post("/api/recommendations", json=REQUEST | gps)

    assert response.status_code == 200
    assert origins == [(gps["latitude"], gps["longitude"])]
