from datetime import datetime, timezone
from random import Random

import pytest

from schemas import RecommendationRequest, Restaurant, UserHistory, UserPreferences
from services.recommender import recommend_restaurants

NOW = datetime(2026, 11, 30, 4, tzinfo=timezone.utc)
REQUEST = RecommendationRequest(
    max_budget=200, max_walking_minutes=15, latitude=25.017, longitude=121.539
)


def restaurant(restaurant_id, **overrides):
    fields = {
        "id": restaurant_id,
        "name": restaurant_id,
        "cuisines": ["noodles"],
        "latitude": REQUEST.latitude,
        "longitude": REQUEST.longitude,
        "price_min": 100,
        "is_open": True,
    }
    return Restaurant(**(fields | overrides))


def test_full_recommendation_filters_all_slots_and_preserves_warnings():
    eligible = [
        restaurant(str(index), is_open=None, price_min=None) for index in range(11)
    ]
    excluded = [
        restaurant("expensive", price_min=201),
        restaurant("closed", is_open=False),
        restaurant("far", latitude=26),
    ]
    preferences = UserPreferences(user_id="new", preferred_cuisines=[])
    history = UserHistory(user_id="new")

    result = recommend_restaurants(
        eligible + excluded, REQUEST, preferences, history, NOW, Random(42)
    ).restaurants

    assert len({item.restaurant.id for item in result}) == 10
    assert {item.restaurant.id for item in result} <= {item.id for item in eligible}
    assert [item.is_exploration for item in result] == [False] * 6 + [True] * 4
    for item in result:
        assert item.warnings == ["open_status_unknown", "budget_fit_unknown"]
        assert item.score == 0
        assert item.walking_minutes == 0


def test_personalization_uses_history_from_filtered_restaurants():
    restaurants = [restaurant("eligible"), restaurant("previous", is_open=False)]
    active = UserPreferences(user_id="active", preferred_cuisines=["noodles"])
    history = UserHistory(
        user_id="active",
        swipes=[{"restaurant_id": "previous", "direction": "right", "timestamp": NOW}],
    )
    newcomer = UserPreferences(user_id="new", preferred_cuisines=[])

    [personalized] = recommend_restaurants(
        restaurants, REQUEST, active, history, NOW
    ).restaurants
    [neutral] = recommend_restaurants(
        restaurants, REQUEST, newcomer, UserHistory(user_id="new"), NOW
    ).restaurants

    assert personalized.restaurant.id == neutral.restaurant.id == "eligible"
    assert personalized.score_breakdown.preference_score == 20
    assert personalized.score_breakdown.swipe_score == 3
    assert personalized.score == 23
    assert neutral.score == 0


def test_no_eligible_restaurants_returns_empty_response():
    result = recommend_restaurants(
        [restaurant("closed", is_open=False)],
        REQUEST,
        UserPreferences(user_id="new", preferred_cuisines=[]),
        UserHistory(user_id="new"),
        NOW,
    )
    assert result.restaurants == []


@pytest.mark.parametrize("eligible", [True, False])
@pytest.mark.parametrize("invalid_input", ["user", "timezone"])
def test_validates_inputs_even_when_no_restaurants_pass(eligible, invalid_input):
    preferences = UserPreferences(user_id="new", preferred_cuisines=[])
    history = UserHistory(user_id="other" if invalid_input == "user" else "new")
    now = NOW.replace(tzinfo=None) if invalid_input == "timezone" else NOW
    message = "same user" if invalid_input == "user" else "timezone-aware"

    with pytest.raises(ValueError, match=message):
        recommend_restaurants(
            [restaurant("candidate", is_open=eligible)], REQUEST, preferences, history, now
        )


def test_seed_reproduces_full_pipeline_without_mutating_inputs():
    restaurants = [restaurant(str(index)) for index in range(15)]
    preferences = UserPreferences(user_id="active", preferred_cuisines=["noodles"])
    history = UserHistory(
        user_id="active",
        ratings=[{"restaurant_id": "0", "rating": 5, "timestamp": NOW}],
        meals=[{"restaurant_id": "0", "timestamp": NOW}],
    )
    models = [*restaurants, REQUEST, preferences, history]
    snapshots = [model.model_dump() for model in models]

    result = recommend_restaurants(restaurants, REQUEST, preferences, history, NOW, Random(42))
    assert result == recommend_restaurants(
        restaurants, REQUEST, preferences, history, NOW, Random(42)
    )
    assert [model.model_dump() for model in [*restaurants, REQUEST, preferences, history]] == snapshots
