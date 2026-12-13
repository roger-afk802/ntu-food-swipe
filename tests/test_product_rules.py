from datetime import datetime
from random import Random

import pytest
from pydantic import ValidationError

from repositories.collection_repository import JsonCollectionRepository
from repositories.restaurant_repository import PRODUCT_RULES_PATH, JsonRestaurantRepository
from schemas import RecommendationRequest, Restaurant, RestaurantCollection, UserHistory, UserPreferences
from services.distance_provider import HaversineDistanceProvider
from services.opening_hours import TAIPEI, WEEKDAYS
from services.recommender import recommend_restaurants

NOW = datetime(2026, 11, 30, 19, 58, tzinfo=TAIPEI)
REQUEST = RecommendationRequest(latitude=25.017, longitude=121.539,
                                max_budget=200, max_walking_minutes=15)
PREFERENCES = UserPreferences(user_id="user-new", preferred_cuisines=["noodles"])
HISTORY = UserHistory(user_id="user-new")


def restaurant(restaurant_id, **overrides):
    return Restaurant.model_validate({
        "id": restaurant_id, "name": restaurant_id, "cuisines": ["noodles"],
        "latitude": REQUEST.latitude, "longitude": REQUEST.longitude,
        "is_open": True, "price_min": 100, **overrides,
    })


def request_with(**updates):
    return RecommendationRequest.model_validate(REQUEST.model_dump() | updates)


def recommend(restaurants, request=REQUEST, *, collection=None, history=HISTORY, provider=None):
    return recommend_restaurants(
        restaurants, request, PREFERENCES, history, NOW, Random(42),
        collection=collection, distance_provider=provider,
    )


def ids(result):
    return {item.restaurant.id for item in result.restaurants}


@pytest.mark.parametrize(("meal", "expected"), [
    ("dinner", {"multi", "unknown"}),
    ("breakfast", {"breakfast", "multi", "unknown"}),
    (None, {"breakfast", "multi", "unknown", "empty"}),
])
def test_meal_period(meal, expected):
    result = recommend([
        restaurant("breakfast", meal_periods=["breakfast"]),
        restaurant("multi", meal_periods=["breakfast", "dinner"]),
        restaurant("unknown"), restaurant("empty", meal_periods=[]),
    ], request_with(meal_period=meal))
    assert ids(result) == expected
    unknown = next(item for item in result.restaurants if item.restaurant.id == "unknown")
    assert ("meal_period_unknown" in unknown.warnings) == (meal is not None)


@pytest.mark.parametrize(("requirements", "expected"), [
    (["vegetarian"], {"some", "all"}),
    (["vegetarian", "no_pork"], {"all"}),
    (["vegan"], set()),
])
def test_dietary_requirements_require_explicit_all_tags(requirements, expected):
    result = recommend([
        restaurant("some", dietary_tags=["vegetarian"]),
        restaurant("all", dietary_tags=["vegetarian", "no_pork"]),
        restaurant("unknown"),
        restaurant("empty", dietary_tags=[]),
    ], request_with(dietary_requirements=requirements))
    assert ids(result) == expected
    assert result.diagnostics.exclusions["dietary_unknown"] == 1
    assert result.diagnostics.exclusions["dietary_mismatch"] == 3 - len(expected)


def test_schedule_takes_precedence_and_checks_arrival():
    schedule = {day: [{"start": "17:00", "end": "20:00"}] for day in WEEKDAYS}
    result = recommend([
        restaurant("closing", latitude=25.020, opening_hours=schedule),
        restaurant("schedule-open", is_open=False, opening_hours=schedule),
        restaurant("schedule-closed", opening_hours={day: [] for day in WEEKDAYS}),
        restaurant("legacy-open"),
        restaurant("legacy-unknown", is_open=None),
    ])
    assert ids(result) == {"schedule-open", "legacy-open", "legacy-unknown"}
    assert result.diagnostics.exclusions == {"closed_now": 1, "closed_at_arrival": 1}
    assert result.diagnostics.details == {"closed_now_schedule_conflict": 1}
    items = {item.restaurant.id: item for item in result.restaurants}
    confirmed = items["schedule-open"]
    assert confirmed.open_now is confirmed.open_at_arrival is True
    assert confirmed.arrival_at == NOW
    assert "opening_hours_conflict" in confirmed.warnings
    assert items["legacy-open"].open_at_arrival is None
    assert "arrival_open_status_unknown" in items["legacy-open"].warnings
    assert "open_status_unknown" in items["legacy-unknown"].warnings


@pytest.mark.parametrize("collection", [
    None,
    RestaurantCollection(id="target", user_id="other", name="私人", restaurant_ids=["ok"]),
    RestaurantCollection(id="different", user_id="user-new", name="其他", restaurant_ids=["ok"]),
])
def test_missing_or_foreign_collection_raises_same_error(collection):
    with pytest.raises(ValueError, match="collection not found for current user"):
        recommend([restaurant("ok")], request_with(collection_id="target"), collection=collection)


def test_collection_owner_lookup_and_empty_diagnostic():
    repository = JsonCollectionRepository()
    assert repository.list_for_user("unknown") == []
    collections = repository.list_for_user(PREFERENCES.user_id)
    assert {item.user_id for item in collections} == {PREFERENCES.user_id}
    empty = next(item for item in collections if not item.restaurant_ids)
    result = recommend([restaurant("outside")], request_with(collection_id=empty.id), collection=empty)
    assert result.restaurants == []
    assert result.diagnostics.remaining["collection"] == 0
    assert result.diagnostics.exclusions == {"outside_collection": 1}


def test_all_filters_apply_and_full_catalog_still_supports_history():
    class TrackingProvider(HaversineDistanceProvider):
        calls = []

        def estimate_batch(self, origin, destinations, **kwargs):
            self.calls.append([item.restaurant_id for item in destinations])
            return super().estimate_batch(origin, destinations, **kwargs)

    hours = {day: [{"start": "17:00", "end": "20:00"}] for day in WEEKDAYS}
    attributes = {"meal_periods": ["dinner"], "dietary_tags": ["vegetarian"], "opening_hours": hours}

    def candidate(restaurant_id, **overrides):
        return restaurant(restaurant_id, **(attributes | overrides))

    restaurants = [
        candidate("ok"), candidate("history"), candidate("wrong-meal", meal_periods=["breakfast"]),
        candidate("wrong-diet", dietary_tags=[]), candidate("closed", opening_hours=None, is_open=False),
        candidate("expensive", price_min=500), candidate("far", latitude=26),
        candidate("closing", latitude=25.020),
    ]
    collection = RestaurantCollection(
        id="owned", user_id="user-new", name="私人",
        restaurant_ids=["ok", "ok", "missing", *(item.id for item in restaurants[2:])],
    )
    request = request_with(meal_period="dinner", dietary_requirements=["vegetarian"], collection_id="owned")
    history = UserHistory(
        user_id="user-new",
        swipes=[{"restaurant_id": "history", "direction": "right", "timestamp": NOW}],
    )
    provider = TrackingProvider()
    result = recommend(restaurants, request, collection=collection, history=history, provider=provider)
    assert provider.calls == [["ok", "far", "closing"]]
    [item] = result.restaurants
    assert item.restaurant.id == "ok"
    assert item.score_breakdown.preference_score == 20
    assert item.score_breakdown.swipe_score == 3
    assert not item.is_exploration
    assert result.diagnostics.remaining == {
        "input": 8, "collection": 7, "meal_period": 6, "dietary": 5,
        "open_now": 4, "budget": 3, "walking": 2, "arrival": 1,
    }
    assert result == recommend(restaurants, request, collection=collection, history=history)


def test_product_fixture_keeps_base_restaurants_and_old_calls_work():
    base = JsonRestaurantRepository().list_restaurants()
    extended = JsonRestaurantRepository(product_details_path=PRODUCT_RULES_PATH).list_restaurants()
    assert len(base) == len(extended) == 30
    fields = {"meal_periods", "dietary_tags", "opening_hours"}
    assert [item.model_dump(exclude=fields) for item in base] == [
        item.model_dump(exclude=fields) for item in extended
    ]
    assert len(recommend(base).restaurants) == 10


@pytest.mark.parametrize("field,value", [
    ("meal_period", "brunch"), ("dietary_requirements", ["allergy_safe"]),
])
def test_request_rejects_unsupported_codes(field, value):
    with pytest.raises(ValidationError):
        request_with(**{field: value})


def test_request_and_response_schemas_expose_product_fields():
    from schemas import RecommendationResponse

    assert {"meal_period", "dietary_requirements", "collection_id"} <= (
        RecommendationRequest.model_json_schema()["properties"].keys()
    )
    schema = RecommendationResponse.model_json_schema()
    assert "diagnostics" in schema["properties"]
    assert {"open_now", "open_at_arrival", "arrival_at"} <= (
        schema["$defs"]["RecommendedRestaurant"]["properties"].keys()
    )
