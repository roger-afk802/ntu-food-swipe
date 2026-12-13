from math import degrees

from schemas import FilteredRestaurant, RecommendationRequest, Restaurant
from services.distance import EARTH_RADIUS_METERS, haversine_distance
from services.filtering import (
    BUDGET_FIT_UNKNOWN,
    OPEN_STATUS_UNKNOWN,
    filter_restaurants,
)


def make_restaurant(**overrides: object) -> Restaurant:
    data: dict[str, object] = {
        "id": "restaurant-test",
        "name": "Mock Restaurant",
        "cuisines": ["taiwanese"],
        "price_min": 50,
        "price_max": 100,
        "latitude": 25.017,
        "longitude": 121.539,
        "is_open": True,
    }
    data.update(overrides)
    return Restaurant.model_validate(data)


def make_request(**overrides: object) -> RecommendationRequest:
    data: dict[str, object] = {
        "max_budget": 100,
        "max_walking_minutes": 10,
        "latitude": 25.017,
        "longitude": 121.539,
    }
    data.update(overrides)
    return RecommendationRequest.model_validate(data)


def test_filtering_keeps_restaurants_with_budget_fit_and_drops_over_budget() -> None:
    within_budget = make_restaurant(id="within", price_min=100, price_max=200)
    over_budget = make_restaurant(id="over", price_min=101, price_max=200)

    results = filter_restaurants([within_budget, over_budget], make_request())

    assert [result.restaurant.id for result in results] == ["within"]


def test_filtering_marks_incomplete_price_information() -> None:
    max_known_within_budget = make_restaurant(
        id="max-known", price_min=None, price_max=100
    )
    max_known_over_budget = make_restaurant(
        id="max-over", price_min=None, price_max=101
    )
    price_unknown = make_restaurant(id="unknown", price_min=None, price_max=None)
    min_known_max_unknown = make_restaurant(
        id="min-known", price_min=100, price_max=None
    )

    results = filter_restaurants(
        [
            max_known_within_budget,
            max_known_over_budget,
            price_unknown,
            min_known_max_unknown,
        ],
        make_request(),
    )
    by_id = {result.restaurant.id: result for result in results}

    assert "max-known" in by_id
    assert BUDGET_FIT_UNKNOWN in by_id["max-over"].warnings
    assert BUDGET_FIT_UNKNOWN in by_id["unknown"].warnings
    assert BUDGET_FIT_UNKNOWN not in by_id["max-known"].warnings
    assert BUDGET_FIT_UNKNOWN not in by_id["min-known"].warnings


def test_filtering_excludes_closed_and_warns_when_open_status_unknown() -> None:
    open_restaurant = make_restaurant(id="open", is_open=True)
    closed_restaurant = make_restaurant(id="closed", is_open=False)
    unknown_restaurant = make_restaurant(id="unknown", is_open=None)

    results = filter_restaurants(
        [open_restaurant, closed_restaurant, unknown_restaurant],
        make_request(),
    )
    by_id = {result.restaurant.id: result for result in results}

    assert set(by_id) == {"open", "unknown"}
    assert OPEN_STATUS_UNKNOWN not in by_id["open"].warnings
    assert OPEN_STATUS_UNKNOWN in by_id["unknown"].warnings


def test_filtering_applies_walking_time_limit() -> None:
    nearby = make_restaurant(id="nearby", latitude=0, longitude=0)
    longitude_1000_meters_away = degrees(1000 / EARTH_RADIUS_METERS)
    too_far = make_restaurant(
        id="too-far",
        latitude=0,
        longitude=longitude_1000_meters_away,
    )
    request = make_request(latitude=0, longitude=0, max_walking_minutes=10)

    results = filter_restaurants([nearby, too_far], request)

    assert [result.restaurant.id for result in results] == ["nearby"]


def test_filtering_includes_exact_budget_and_walking_time_limits() -> None:
    restaurant = make_restaurant(
        price_min=100,
        price_max=100,
        latitude=0,
        longitude=degrees(750 / EARTH_RADIUS_METERS),
    )
    distance = haversine_distance(0, 0, restaurant.latitude, restaurant.longitude)
    request = make_request(
        max_budget=100,
        max_walking_minutes=distance / 75,
        latitude=0,
        longitude=0,
    )

    results = filter_restaurants([restaurant], request)

    assert len(results) == 1
    assert results[0].walking_minutes == request.max_walking_minutes


def test_filtering_applies_multiple_conditions_together() -> None:
    unknown_but_near = make_restaurant(
        id="unknown-near",
        is_open=None,
        price_min=None,
        price_max=None,
    )
    closed_near = make_restaurant(id="closed", is_open=False)
    over_budget_near = make_restaurant(
        id="over-budget", price_min=101, price_max=None
    )
    far_open = make_restaurant(
        id="far",
        latitude=0,
        longitude=degrees(2000 / EARTH_RADIUS_METERS),
    )
    results = filter_restaurants(
        [unknown_but_near, closed_near, over_budget_near, far_open],
        make_request(),
    )

    assert [result.restaurant.id for result in results] == ["unknown-near"]
    assert set(results[0].warnings) == {OPEN_STATUS_UNKNOWN, BUDGET_FIT_UNKNOWN}


def test_filtering_returns_empty_for_no_matches_or_empty_input() -> None:
    request = make_request()

    assert filter_restaurants([make_restaurant(is_open=False)], request) == []
    assert filter_restaurants([], request) == []


def test_filtering_does_not_modify_source_restaurant() -> None:
    restaurant = make_restaurant(is_open=None, price_min=None, price_max=None)
    original_data = restaurant.model_dump()

    results = filter_restaurants([restaurant], make_request())

    assert restaurant.model_dump() == original_data
    assert len(results) == 1
    assert isinstance(results[0], FilteredRestaurant)
    assert results[0].restaurant is restaurant


def test_estimated_price_bands_distinguish_budget_fit():
    from services.filtering import BUDGET_FIT_POSSIBLE, budget_fit

    band = make_restaurant(price_min=None, price_max=None, price_band="100_to_150")
    assert budget_fit(band, 99) == "over_budget"
    assert budget_fit(band, 100) == "possible"
    assert budget_fit(band, 150) == "supported"
    assert filter_restaurants([band], make_request(max_budget=99)) == []
    [match] = filter_restaurants([band], make_request(max_budget=100))
    assert BUDGET_FIT_POSSIBLE in match.warnings
    assert BUDGET_FIT_UNKNOWN not in match.warnings
    assert budget_fit(band.model_copy(update={"price_band": "500_plus"}), 1000) == "possible"
    assert budget_fit(band.model_copy(update={"price_band": "up_to_100"}), 80) == "possible"
    assert budget_fit(band.model_copy(update={"price_band": None}), 100) == "unknown"
