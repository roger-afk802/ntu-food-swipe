from datetime import datetime, timedelta, timezone

import pytest

from schemas import (
    FilteredRestaurant,
    MealRecord,
    RatingRecord,
    Restaurant,
    ScoredRestaurant,
    SwipeRecord,
    UserHistory,
    UserPreferences,
)
from services.scoring import (
    MATCHES_PREFERRED_CUISINE,
    NEGATIVE_CUISINE_SWIPE_HISTORY,
    NEGATIVE_PAST_RATING,
    POSITIVE_CUISINE_SWIPE_HISTORY,
    POSITIVE_PAST_RATING,
    RECENTLY_VISITED,
    score_restaurants,
)

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)


def make_restaurant(
    restaurant_id: str = "candidate",
    cuisines: list[str] | None = None,
) -> Restaurant:
    return Restaurant(
        id=restaurant_id,
        name=f"Mock {restaurant_id}",
        cuisines=["thai"] if cuisines is None else cuisines,
        latitude=25.017,
        longitude=121.539,
    )


def make_candidate(
    restaurant: Restaurant,
    warnings: list[str] | None = None,
) -> FilteredRestaurant:
    return FilteredRestaurant(
        restaurant=restaurant,
        distance_meters=250,
        walking_minutes=250 / 75,
        warnings=[] if warnings is None else warnings,
    )


def make_preferences(
    preferred_cuisines: list[str] | None = None,
    user_id: str = "user-001",
) -> UserPreferences:
    return UserPreferences(
        user_id=user_id,
        preferred_cuisines=(
            [] if preferred_cuisines is None else preferred_cuisines
        ),
    )


def make_history(
    *,
    swipes: list[SwipeRecord] | None = None,
    ratings: list[RatingRecord] | None = None,
    meals: list[MealRecord] | None = None,
    user_id: str = "user-001",
) -> UserHistory:
    return UserHistory(
        user_id=user_id,
        swipes=[] if swipes is None else swipes,
        ratings=[] if ratings is None else ratings,
        meals=[] if meals is None else meals,
    )


def make_swipe(
    restaurant_id: str,
    direction: str,
    timestamp: datetime = NOW - timedelta(days=1),
) -> SwipeRecord:
    return SwipeRecord(
        restaurant_id=restaurant_id,
        direction=direction,
        timestamp=timestamp,
    )


def make_rating(
    restaurant_id: str,
    rating: int,
    timestamp: datetime = NOW - timedelta(days=1),
) -> RatingRecord:
    return RatingRecord(
        restaurant_id=restaurant_id,
        rating=rating,
        timestamp=timestamp,
    )


def make_meal(
    restaurant_id: str,
    timestamp: datetime,
) -> MealRecord:
    return MealRecord(restaurant_id=restaurant_id, timestamp=timestamp)


def score_one(
    restaurant: Restaurant,
    *,
    all_restaurants: list[Restaurant] | None = None,
    preferences: UserPreferences | None = None,
    history: UserHistory | None = None,
    now: datetime = NOW,
) -> ScoredRestaurant:
    all_items = [restaurant] if all_restaurants is None else all_restaurants
    results = score_restaurants(
        [make_candidate(restaurant)],
        all_items,
        make_preferences() if preferences is None else preferences,
        make_history() if history is None else history,
        now,
    )
    return results[0]


def test_preference_match_scores_once_for_multiple_matching_cuisines() -> None:
    restaurant = make_restaurant(cuisines=["thai", "noodles"])
    result = score_one(
        restaurant,
        preferences=make_preferences(["thai", "noodles", "thai"]),
    )

    assert result.score_breakdown.preference_score == 20
    assert result.reasons == [MATCHES_PREFERRED_CUISINE]


def test_preference_mismatch_and_empty_preferences_score_zero() -> None:
    restaurant = make_restaurant(cuisines=["thai"])

    mismatch = score_one(
        restaurant,
        preferences=make_preferences(["japanese"]),
    )
    empty = score_one(restaurant, preferences=make_preferences())

    assert mismatch.score_breakdown.preference_score == 0
    assert empty.score_breakdown.preference_score == 0


@pytest.mark.parametrize(
    ("direction", "expected_score"),
    [("right", 3), ("left", -1)],
)
def test_matching_cuisine_swipes_affect_score_once(
    direction: str,
    expected_score: int,
) -> None:
    candidate = make_restaurant(cuisines=["thai", "noodles"])
    swiped = make_restaurant("swiped", cuisines=["thai", "noodles"])
    history = make_history(swipes=[make_swipe("swiped", direction)])

    result = score_one(
        candidate,
        all_restaurants=[candidate, swiped],
        history=history,
    )

    assert result.score_breakdown.swipe_score == expected_score


def test_unrelated_cuisine_swipes_do_not_affect_score() -> None:
    candidate = make_restaurant(cuisines=["thai"])
    swiped = make_restaurant("swiped", cuisines=["japanese", "noodles"])
    history = make_history(swipes=[make_swipe("swiped", "right")])

    result = score_one(
        candidate,
        all_restaurants=[candidate, swiped],
        history=history,
    )

    assert result.score_breakdown.swipe_score == 0


@pytest.mark.parametrize(
    ("direction", "count", "expected_score"),
    [("right", 10, 15), ("left", 20, -15)],
)
def test_swipe_score_is_clamped(
    direction: str,
    count: int,
    expected_score: int,
) -> None:
    candidate = make_restaurant()
    swiped = make_restaurant("swiped")
    history = make_history(
        swipes=[make_swipe("swiped", direction) for _ in range(count)]
    )

    result = score_one(
        candidate,
        all_restaurants=[candidate, swiped],
        history=history,
    )

    assert result.score_breakdown.swipe_score == expected_score


def test_swipe_history_from_restaurants_outside_candidates_is_used() -> None:
    candidate = make_restaurant(cuisines=["thai"])
    filtered_out_restaurant = make_restaurant(
        "filtered-out",
        cuisines=["thai", "noodles"],
    )
    result = score_one(
        candidate,
        all_restaurants=[candidate, filtered_out_restaurant],
        history=make_history(
            swipes=[make_swipe("filtered-out", "right")]
        ),
    )

    assert result.score_breakdown.swipe_score == 3


def test_swipe_with_unknown_restaurant_is_ignored() -> None:
    candidate = make_restaurant()
    result = score_one(
        candidate,
        history=make_history(swipes=[make_swipe("missing", "right")]),
    )

    assert result.score_breakdown.swipe_score == 0


def test_future_swipes_and_ratings_are_ignored() -> None:
    candidate = make_restaurant()
    future = NOW + timedelta(seconds=1)
    history = make_history(
        swipes=[make_swipe("candidate", "right", future)],
        ratings=[make_rating("candidate", 5, future)],
    )

    result = score_one(candidate, history=history)

    assert result.score_breakdown.swipe_score == 0
    assert result.score_breakdown.rating_score == 0


@pytest.mark.parametrize(
    ("rating", "expected_score"),
    [(1, -20), (2, -10), (3, 0), (4, 10), (5, 20)],
)
def test_rating_values_map_to_expected_scores(
    rating: int,
    expected_score: int,
) -> None:
    candidate = make_restaurant()
    result = score_one(
        candidate,
        history=make_history(
            ratings=[make_rating("candidate", rating)]
        ),
    )

    assert result.score_breakdown.rating_score == expected_score


def test_multiple_ratings_are_averaged() -> None:
    candidate = make_restaurant()
    history = make_history(
        ratings=[
            make_rating("candidate", 5),
            make_rating("candidate", 3),
        ]
    )

    result = score_one(candidate, history=history)

    assert result.score_breakdown.rating_score == 10


def test_other_restaurant_ratings_are_not_used() -> None:
    candidate = make_restaurant(cuisines=["thai"])
    other = make_restaurant("other", cuisines=["thai"])
    result = score_one(
        candidate,
        all_restaurants=[candidate, other],
        history=make_history(ratings=[make_rating("other", 5)]),
    )

    assert result.score_breakdown.rating_score == 0


@pytest.mark.parametrize(
    ("days_ago", "expected_score"),
    [(0, -30), (3.5, -15), (7, 0), (9, 0)],
)
def test_recent_meal_penalty_by_elapsed_days(
    days_ago: float,
    expected_score: int,
) -> None:
    candidate = make_restaurant()
    result = score_one(
        candidate,
        history=make_history(
            meals=[
                make_meal(
                    "candidate",
                    NOW - timedelta(days=days_ago),
                )
            ]
        ),
    )

    assert result.score_breakdown.recent_meal_score == pytest.approx(
        expected_score
    )


def test_only_most_recent_meal_is_used() -> None:
    candidate = make_restaurant()
    history = make_history(
        meals=[
            make_meal("candidate", NOW - timedelta(days=3)),
            make_meal("candidate", NOW - timedelta(days=1)),
        ]
    )

    result = score_one(candidate, history=history)

    assert result.score_breakdown.recent_meal_score == pytest.approx(
        -30 * (1 - 1 / 7)
    )


def test_future_meal_is_ignored() -> None:
    candidate = make_restaurant()
    result = score_one(
        candidate,
        history=make_history(
            meals=[make_meal("candidate", NOW + timedelta(seconds=1))]
        ),
    )

    assert result.score_breakdown.recent_meal_score == 0


def test_same_instant_in_different_timezones_is_recent() -> None:
    candidate = make_restaurant()
    timestamp_plus_eight = NOW.astimezone(timezone(timedelta(hours=8)))
    result = score_one(
        candidate,
        history=make_history(
            meals=[make_meal("candidate", timestamp_plus_eight)]
        ),
    )

    assert result.score_breakdown.recent_meal_score == -30


def test_all_components_sum_and_reasons_match_scores() -> None:
    candidate = make_restaurant(cuisines=["thai"])
    similar_restaurant = make_restaurant("similar", cuisines=["thai"])
    history = make_history(
        swipes=[make_swipe("similar", "right")],
        ratings=[make_rating("candidate", 5)],
        meals=[make_meal("candidate", NOW - timedelta(days=3.5))],
    )
    result = score_one(
        candidate,
        all_restaurants=[candidate, similar_restaurant],
        preferences=make_preferences(["thai"]),
        history=history,
    )
    breakdown = result.score_breakdown

    assert breakdown.preference_score == 20
    assert breakdown.swipe_score == 3
    assert breakdown.rating_score == 20
    assert breakdown.recent_meal_score == pytest.approx(-15)
    assert breakdown.total_score == pytest.approx(
        breakdown.preference_score
        + breakdown.swipe_score
        + breakdown.rating_score
        + breakdown.recent_meal_score
    )
    assert result.score == breakdown.total_score
    assert result.reasons == [
        MATCHES_PREFERRED_CUISINE,
        POSITIVE_CUISINE_SWIPE_HISTORY,
        POSITIVE_PAST_RATING,
        RECENTLY_VISITED,
    ]


def test_negative_reasons_match_negative_scores() -> None:
    candidate = make_restaurant()
    result = score_one(
        candidate,
        history=make_history(
            swipes=[make_swipe("candidate", "left")],
            ratings=[make_rating("candidate", 1)],
            meals=[make_meal("candidate", NOW)],
        ),
    )

    assert result.score_breakdown.swipe_score == -1
    assert result.score_breakdown.rating_score == -20
    assert result.reasons == [
        NEGATIVE_CUISINE_SWIPE_HISTORY,
        NEGATIVE_PAST_RATING,
        RECENTLY_VISITED,
    ]


def test_zero_score_components_do_not_add_reasons() -> None:
    candidate = make_restaurant()
    swiped = make_restaurant("swiped")
    history = make_history(
        swipes=[
            make_swipe("swiped", "right"),
            make_swipe("swiped", "left"),
            make_swipe("swiped", "left"),
            make_swipe("swiped", "left"),
        ],
        ratings=[make_rating("candidate", 3)],
        meals=[make_meal("candidate", NOW - timedelta(days=7))],
    )

    result = score_one(
        candidate,
        all_restaurants=[candidate, swiped],
        preferences=make_preferences(["japanese"]),
        history=history,
    )

    assert result.score_breakdown.swipe_score == 0
    assert result.score_breakdown.rating_score == 0
    assert result.score_breakdown.recent_meal_score == 0
    assert result.reasons == []


def test_new_user_has_zero_history_scores() -> None:
    candidate = make_restaurant()
    result = score_one(
        candidate,
        preferences=make_preferences(),
        history=UserHistory(user_id="user-001"),
    )

    assert result.score == 0
    assert result.reasons == []


def test_results_sort_by_score_then_restaurant_id() -> None:
    highest = make_restaurant("z-high", cuisines=["thai"])
    tied_b = make_restaurant("b-tied", cuisines=["japanese"])
    tied_a = make_restaurant("a-tied", cuisines=["korean"])
    results = score_restaurants(
        [
            make_candidate(highest),
            make_candidate(tied_b),
            make_candidate(tied_a),
        ],
        [highest, tied_b, tied_a],
        make_preferences(["thai"]),
        make_history(),
        NOW,
    )

    assert [(result.restaurant.id, result.score) for result in results] == [
        ("z-high", 20),
        ("a-tied", 0),
        ("b-tied", 0),
    ]


def test_empty_candidates_return_empty_results() -> None:
    assert score_restaurants(
        [],
        [],
        make_preferences(),
        make_history(),
        NOW,
    ) == []


def test_mismatched_user_ids_are_rejected() -> None:
    with pytest.raises(ValueError, match="same user"):
        score_restaurants(
            [],
            [],
            make_preferences(user_id="user-a"),
            make_history(user_id="user-b"),
            NOW,
        )


def test_now_must_be_timezone_aware() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        score_restaurants(
            [],
            [],
            make_preferences(),
            make_history(),
            datetime(2026, 11, 30, 12, 0),
        )


def test_warnings_and_input_models_are_preserved_without_mutation() -> None:
    restaurant = make_restaurant(cuisines=["thai"])
    candidate = make_candidate(restaurant, ["budget_fit_unknown"])
    all_restaurants = [restaurant]
    preferences = make_preferences(["thai"])
    history = make_history(ratings=[make_rating("candidate", 5)])
    snapshots = (
        candidate.model_dump(),
        restaurant.model_dump(),
        preferences.model_dump(),
        history.model_dump(),
    )

    results = score_restaurants(
        [candidate],
        all_restaurants,
        preferences,
        history,
        NOW,
    )

    assert results[0].warnings == ["budget_fit_unknown"]
    assert results[0].restaurant is restaurant
    assert (
        candidate.model_dump(),
        restaurant.model_dump(),
        preferences.model_dump(),
        history.model_dump(),
    ) == snapshots
