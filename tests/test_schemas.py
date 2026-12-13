from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from schemas import (
    MealRecord,
    RatingRecord,
    RecommendationRequest,
    Restaurant,
    SwipeRecord,
    UserHistory,
    UserPreferences,
)


def valid_restaurant_data() -> dict[str, object]:
    return {
        "id": "restaurant-001",
        "name": "Mock Restaurant",
        "cuisines": ["taiwanese"],
        "latitude": 25.017,
        "longitude": 121.539,
    }


def test_restaurant_optional_fields_default_to_none() -> None:
    restaurant = Restaurant.model_validate(valid_restaurant_data())

    assert restaurant.price_min is None
    assert restaurant.price_max is None
    assert restaurant.is_open is None
    assert restaurant.address is None
    assert restaurant.image_url is None
    assert restaurant.google_place_id is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"price_min": -1},
        {"price_max": -1},
        {"price_min": 200, "price_max": 100},
    ],
)
def test_restaurant_rejects_invalid_prices(
    overrides: dict[str, int],
) -> None:
    with pytest.raises(ValidationError):
        Restaurant.model_validate({**valid_restaurant_data(), **overrides})


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("latitude", -91),
        ("latitude", 91),
        ("longitude", -181),
        ("longitude", 181),
    ],
)
def test_restaurant_rejects_invalid_coordinates(field: str, value: int) -> None:
    with pytest.raises(ValidationError):
        Restaurant.model_validate({**valid_restaurant_data(), field: value})


@pytest.mark.parametrize(
    "overrides",
    [
        {"max_budget": 0},
        {"max_budget": -1},
        {"max_walking_minutes": 0},
        {"max_walking_minutes": -1},
        {"latitude": -91},
        {"latitude": 91},
        {"longitude": -181},
        {"longitude": 181},
    ],
)
def test_recommendation_request_rejects_invalid_values(
    overrides: dict[str, int],
) -> None:
    request = {
        "max_budget": 100,
        "max_walking_minutes": 15,
        "latitude": 25.017,
        "longitude": 121.539,
    }
    with pytest.raises(ValidationError):
        RecommendationRequest.model_validate({**request, **overrides})


def test_preferred_budget_must_be_positive_when_provided() -> None:
    with pytest.raises(ValidationError):
        UserPreferences.model_validate(
            {
                "user_id": "user-001",
                "preferred_cuisines": [],
                "preferred_budget": 0,
            }
        )


@pytest.mark.parametrize("record_type", [SwipeRecord, RatingRecord, MealRecord])
def test_history_timestamps_must_be_timezone_aware(record_type: type) -> None:
    record_data: dict[str, object] = {
        "restaurant_id": "restaurant-001",
        "timestamp": datetime(2026, 11, 30, 12, 0),
    }
    if record_type is SwipeRecord:
        record_data["direction"] = "right"
    elif record_type is RatingRecord:
        record_data["rating"] = 5

    with pytest.raises(ValidationError):
        record_type.model_validate(record_data)


def test_history_accepts_aware_timestamps_and_defaults_to_empty_lists() -> None:
    timestamp = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    swipe = SwipeRecord(
        restaurant_id="restaurant-001",
        direction="right",
        timestamp=timestamp,
    )
    history = UserHistory(user_id="user-001")

    assert swipe.timestamp.utcoffset() is not None
    assert history.swipes == []
    assert history.ratings == []
    assert history.meals == []


@pytest.mark.parametrize("rating", [0, 6])
def test_rating_must_be_between_one_and_five(rating: int) -> None:
    with pytest.raises(ValidationError):
        RatingRecord(
            restaurant_id="restaurant-001",
            rating=rating,
            timestamp=datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc),
        )
