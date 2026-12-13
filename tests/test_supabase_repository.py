from contextlib import contextmanager
from datetime import datetime, timezone
from dataclasses import replace
import json

from fastapi.testclient import TestClient
import httpx
import pytest

from config import Settings
from dependencies import get_provider, utc_now
from main import create_app
from services.distance_provider import HaversineDistanceProvider, WalkingNetworkDistanceProvider

A = "00000000-0000-4000-8000-000000000001"
B = "00000000-0000-4000-8000-000000000002"
RESTAURANT = "osm:node:555"
INTERNAL_ID = "00000000-0000-4000-8000-000000000055"
COLLECTION = "00000000-0000-4000-8000-000000000056"
VISIT = "00000000-0000-4000-8000-000000000057"
TIMESTAMP = "2026-12-08T12:00:00Z"
TOKEN = "Bearer session-A"
KEY = "sb_publishable_test"
SETTINGS = Settings(repository_backend="supabase", supabase_url="https://mock.supabase.co",
                    supabase_publishable_key=KEY)


@contextmanager
def client_using(handler, settings=SETTINGS, provider=None):
    app = create_app(settings)
    if provider is not None:
        app.dependency_overrides[get_provider] = lambda: provider
    app.dependency_overrides[utc_now] = lambda: datetime(2026, 12, 9, tzinfo=timezone.utc)
    with TestClient(app) as client, httpx.Client(transport=httpx.MockTransport(handler)) as upstream:
        app.state.supabase.client = upstream
        yield client


class DataAPI:
    """HTTP doubles for PostgREST surfaces. State survives replacement of the FastAPI app."""

    def __init__(self):
        self.preferences = {}
        self.swipes = {}
        self.visits = {}
        self.reviews = {}
        self.collections = {}
        self.auth_checks = 0
        self.seen = []

    def __call__(self, request):
        assert request.headers["apikey"] == KEY
        token = request.headers["Authorization"]
        if token not in (TOKEN, "Bearer session-B"):
            return httpx.Response(401, json={"message": "Expired JWT or invalid signature"})
        actor = A if token == TOKEN else B
        path = request.url.path.removeprefix("/rest/v1/")
        method = request.method
        params = request.url.params
        body = json.loads(request.content) if request.content else {}
        self.seen.append((actor, method, path, dict(params), body))

        if path == "/auth/v1/user":
            self.auth_checks += 1
            return httpx.Response(200, json={"id": actor})
        if method == "GET" and int(params.get("offset", 0)):
            return httpx.Response(200, json=[])
        if path == "profiles":
            assert params["id"] == f"eq.{actor}"
            return httpx.Response(200, json=[{"id": actor}])
        if path == "restaurants":
            if params["select"] == "public_id":
                return httpx.Response(200, json=[{"public_id": RESTAURANT}])
            assert "provenance" not in params["select"]
            assert "price_band" in params["select"].split(",")
            return httpx.Response(200, json=[{
                "public_id": RESTAURANT, "name": "Synthetic café", "cuisines": ["taiwanese"],
                "latitude": 25.017, "longitude": 121.539, "opening_hours_stale": True,
                "opening_hours": {"monday": [{"start": "00:00", "end": "00:01"}]},
            }])
        if path == "user_preferences":
            if method == "POST":
                assert body.pop("user_id") == actor
            else:
                assert params["user_id"] == f"eq.{actor}"
            if method == "PATCH" and actor not in self.preferences:
                return httpx.Response(200, json=[])
            if method != "GET":
                self.preferences[actor] = body
            return httpx.Response(200, json=[self.preferences[actor]] if actor in self.preferences else [])
        if path in ("swipe_records", "visits", "reviews"):
            assert params["user_id"] == f"eq.{actor}"
            if params.get("status") == "eq.completed":
                return httpx.Response(200, json=[])
            stored = {"swipe_records": self.swipes, "visits": self.visits, "reviews": self.reviews}[path]
            return httpx.Response(200, json=[row for (owner, _), row in stored.items() if owner == actor])
        if path == "rpc/foodie_record_swipe":
            assert body["restaurant"] == RESTAURANT and "user_id" not in body
            row = {"restaurant_id": INTERNAL_ID, "direction": body["swipe_direction"], "created_at": TIMESTAMP}
            prior = self.swipes.setdefault((actor, body["event"]), row)
            return httpx.Response(200, json=prior) if row == prior else httpx.Response(409, json={"code": "PT409"})
        if path == "rpc/foodie_select_visit":
            row = {"restaurant_id": INTERNAL_ID, "id": VISIT, "selected_at": TIMESTAMP}
            return httpx.Response(200, json=[self.visits.setdefault((actor, VISIT), row)])
        if path == "rpc/foodie_record_review":
            visit = body["visit"]
            if (actor, visit) not in self.visits:
                return httpx.Response(404, json={"code": "PT404"})
            row = {"visit_id": visit, "restaurant_id": INTERNAL_ID, "rating": body["stars"],
                   "comment": body["review_text"], "created_at": TIMESTAMP}
            return httpx.Response(200, json=self.reviews.setdefault((actor, visit), row))
        if path == "rpc/foodie_restaurant_public_ids":
            assert body["restaurant_keys"] == [INTERNAL_ID]
            return httpx.Response(200, json=[{"restaurant_key": INTERNAL_ID, "public_id": RESTAURANT}])
        if path == "rpc/foodie_save_collection":
            old = self.collections.get(actor)
            if body["target_collection"] and not old:
                return httpx.Response(404, json={"code": "PT404"})
            row = {"id": COLLECTION, "user_id": actor, "name": body["new_name"] or old["name"],
                   "restaurant_ids": (body["public_ids"] if body["public_ids"] is not None
                                      else old["restaurant_ids"])}
            self.collections[actor] = row
            return httpx.Response(200, json=row)
        if path == "collections":
            assert params["owner_id"] == f"eq.{actor}"
            row = self.collections.get(actor)
            if method == "DELETE" and row:
                del self.collections[actor]
            return httpx.Response(200, json=[row] if row else [])
        if path == "collection_restaurants":
            assert params["owner_id"] == f"eq.{actor}"
            return httpx.Response(200, json=[
                {"collection_id": COLLECTION, "restaurant_id": INTERNAL_ID}
                for _ in self.collections[actor]["restaurant_ids"]
            ])
        raise AssertionError(path)


def test_supabase_api_crud_rpc_restart_and_account_isolation():
    api = DataAPI()
    owner = {"Authorization": TOKEN, "X-Dev-User-Id": B}
    other = {"Authorization": "Bearer session-B"}
    preference = {"preferred_cuisines": ["taiwanese"], "preferred_budget": 170}
    with client_using(api) as client:
        assert client.get("/api/me", headers=owner).json()["user_id"] == A
        assert client.post("/api/preferences", headers=owner, json=preference).status_code == 200
        assert client.post("/api/preferences", headers=owner, json=preference).status_code == 200
        assert client.post("/api/preferences", headers=owner, json=preference | {"user_id": B}).status_code == 422
        swipe = {"restaurant_id": RESTAURANT, "event_id": "one", "direction": "right"}
        first = client.post("/api/swipes", headers=owner, json=swipe)
        assert first.status_code == 200
        assert client.post("/api/swipes", headers=owner, json=swipe).json() == first.json()
        assert client.post("/api/swipes", headers=owner, json=swipe | {"direction": "left"}).status_code == 409
        visit = {"restaurant_id": RESTAURANT, "event_id": "selected"}
        first = client.post("/api/visits/select", headers=owner, json=visit)
        assert first.status_code == 200
        assert client.post("/api/visits/select", headers=owner, json=visit).json() == first.json()
        review = {"visit_id": first.json()["visit_id"], "rating": 5, "comment": "Synthetic"}
        first = client.post("/api/reviews", headers=owner, json=review)
        assert first.json()["restaurant_id"] == RESTAURANT
        assert client.post("/api/reviews", headers=owner, json=review).json() == first.json()
        assert client.post("/api/reviews", headers=other, json=review).status_code == 404
        added = client.post("/api/collections", headers=owner, json={"name": "First", "restaurant_ids": [RESTAURANT]})
        assert added.status_code == 201
        assert client.patch(f"/api/collections/{COLLECTION}", headers=other, json={"name": "No"}).status_code == 404
        renamed = client.patch(f"/api/collections/{COLLECTION}", headers=owner, json={"name": "Renamed"})
        assert renamed.json()["restaurant_ids"] == [RESTAURANT]
        assert client.get("/api/collections", headers=other).json() == []

    with client_using(api) as client:
        state = client.get("/api/me", headers=owner).json()
        assert state["restaurant_data_source"] == "real"
        assert state["preferences"] == preference | {"user_id": A}
        assert (state["swipe_count"], state["visit_count"], state["review_count"]) == (1, 1, 1)
        assert client.get("/api/collections", headers=owner).json()[0]["name"] == "Renamed"
        request = {"latitude": 25.017, "longitude": 121.539, "max_budget": 200,
                   "max_walking_minutes": 15, "collection_id": COLLECTION}
        selected = client.post("/api/recommendations", headers=owner, json=request).json()["restaurants"]
        assert selected[0]["restaurant"]["id"] == RESTAURANT
        assert selected[0]["restaurant"]["opening_hours"] is None
        for key in ("swipe_score", "rating_score", "preference_score"):
            assert selected[0]["score_breakdown"][key] > 0
        assert client.delete(f"/api/collections/{COLLECTION}", headers=other).status_code == 404
        assert client.delete(f"/api/collections/{COLLECTION}", headers=owner).status_code == 204
        assert client.get("/api/collections", headers=owner).json() == []


@pytest.mark.parametrize("token", [None, "Bearer invalid-jwt", "Bearer expired-jwt"])
def test_supabase_rejects_unverified_identity_without_rest_calls(token):
    api = DataAPI()
    headers = {"X-Dev-User-Id": A}
    if token:
        headers["Authorization"] = token
    with client_using(api) as client:
        assert client.get("/api/me", headers=headers).status_code == 401
    assert not api.seen


def test_supabase_network_errors_return_redacted_503():
    def offline(request):
        raise httpx.ConnectError("upstream contains a private detail", request=request)

    with client_using(offline) as client:
        result = client.get("/api/me", headers={"Authorization": TOKEN})
        assert result.status_code == 503
        assert result.json()["error"]["code"] == "storage_unavailable"
        assert "private detail" not in result.text


def test_supabase_cannot_use_dev_auth_or_admin_key():
    with pytest.raises(ValueError, match="Dev Auth"):
        Settings(repository_backend="supabase", supabase_url=SETTINGS.supabase_url,
                 supabase_publishable_key=KEY, enable_dev_auth=True)
    with pytest.raises(ValueError, match="publishable"):
        Settings(repository_backend="supabase", supabase_url=SETTINGS.supabase_url,
                 supabase_publishable_key="sb_secret_test")


@pytest.fixture
def hybrid(tmp_path, monkeypatch):
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps({
        "format_version": 1, "dataset_version": "2026-12-08-osm-expanded",
        "restaurants": [{
            "id": RESTAURANT, "name": "Local complete catalog", "latitude": 25.017, "longitude": 121.539,
            "cuisines": ["taiwanese"], "price_min": 140, "price_max": 180, "meal_periods": ["lunch"],
            "real_data": {"price_status": "estimated", "meal_periods_status": "inferred"},
        }],
    }))
    monkeypatch.setattr(WalkingNetworkDistanceProvider, "ensure_available", lambda _: None)
    return replace(SETTINGS, repository_backend="hybrid", real_catalog_path=path,
                   distance_method="walking_network", walking_network_path=tmp_path / "network.json")


def test_hybrid_uses_local_catalog_and_remote_identity_and_activity(hybrid):
    api = DataAPI()
    owner = {"Authorization": TOKEN}
    request = {"latitude": 25.017, "longitude": 121.539, "meal_period": "lunch",
               "max_budget": 130, "max_walking_minutes": 15}
    with client_using(api, hybrid, HaversineDistanceProvider()) as client:
        assert client.post("/api/recommendations", json=request).status_code == 401
        limited = client.post("/api/recommendations", headers=owner, json=request).json()
        assert limited["eligible_count"] == 0
        result = client.post("/api/recommendations", headers=owner,
                             json=request | {"max_budget": 160}).json()
        [card] = result["restaurants"]
        assert card["restaurant"]["name"] == "Local complete catalog"
        assert "budget_fit_possible" in card["warnings"]
        save = client.post("/api/collections", headers=owner, json={"name": "Saved", "restaurant_ids": [RESTAURANT]})
        assert save.status_code == 201
        picked = client.post("/api/visits/select", headers=owner,
                             json={"event_id": "selected", "restaurant_id": RESTAURANT}).json()
        assert client.post("/api/reviews", headers=owner,
                           json={"visit_id": picked["visit_id"], "rating": 4}).json()["restaurant_id"] == RESTAURANT
        lookups = [params["select"] for _, _, path, params, _ in api.seen if path == "restaurants"]
        assert lookups == ["public_id", "public_id"]  # one inventory, including the empty second page


def test_hybrid_rejects_catalog_mismatch_and_anonymous_auth_session(hybrid):
    upstream = DataAPI()

    def handler(request):
        if request.url.path.endswith("/auth/v1/user") and request.headers["Authorization"] == "Bearer guest":
            return httpx.Response(200, json={"id": A, "is_anonymous": True})
        if request.url.path.endswith("/restaurants"):
            return httpx.Response(200, json=[])
        return upstream(request)

    with client_using(handler, hybrid, HaversineDistanceProvider()) as client:
        request = {"latitude": 25.017, "longitude": 121.539, "max_budget": 200, "max_walking_minutes": 15}
        response = client.post("/api/recommendations", headers={"Authorization": TOKEN}, json=request)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "storage_unavailable"
        assert client.get("/api/me", headers={"Authorization": "Bearer guest"}).status_code == 401
