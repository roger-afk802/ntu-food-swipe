from datetime import datetime, timezone

from schemas import (
    FilteredRestaurant,
    Restaurant,
    ScoreBreakdown,
    ScoredRestaurant,
    UserHistory,
    UserPreferences,
)

PREFERRED_CUISINE_MATCH_SCORE = 20.0
RIGHT_SWIPE_SCORE = 3.0
LEFT_SWIPE_SCORE = -1.0
SWIPE_SCORE_MIN = -15.0
SWIPE_SCORE_MAX = 15.0
RATING_SCORE_PER_STAR = 10.0
NEUTRAL_RATING = 3.0
RECENT_MEAL_PENALTY = -30.0
RECENT_MEAL_WINDOW_DAYS = 7.0
SECONDS_PER_DAY = 86_400.0

MATCHES_PREFERRED_CUISINE = "matches_preferred_cuisine"
POSITIVE_CUISINE_SWIPE_HISTORY = "positive_cuisine_swipe_history"
NEGATIVE_CUISINE_SWIPE_HISTORY = "negative_cuisine_swipe_history"
POSITIVE_PAST_RATING = "positive_past_rating"
NEGATIVE_PAST_RATING = "negative_past_rating"
RECENTLY_VISITED = "recently_visited"


def _to_utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc)


def _score_swipes(
    candidate_cuisines: set[str],
    history: UserHistory,
    restaurant_cuisines: dict[str, set[str]],
    now_utc: datetime,
) -> float:
    right_count = 0
    left_count = 0

    for swipe in history.swipes:
        if _to_utc(swipe.timestamp) > now_utc:
            continue

        swiped_cuisines = restaurant_cuisines.get(swipe.restaurant_id)
        if swiped_cuisines is None or not candidate_cuisines.intersection(
            swiped_cuisines
        ):
            continue

        if swipe.direction == "right":
            right_count += 1
        else:
            left_count += 1

    raw_score = right_count * RIGHT_SWIPE_SCORE + left_count * LEFT_SWIPE_SCORE
    return max(SWIPE_SCORE_MIN, min(SWIPE_SCORE_MAX, raw_score))


def _score_ratings(
    restaurant_id: str,
    history: UserHistory,
    now_utc: datetime,
) -> float:
    ratings = [
        rating.rating
        for rating in history.ratings
        if rating.restaurant_id == restaurant_id
        and _to_utc(rating.timestamp) <= now_utc
    ]
    if not ratings:
        return 0.0

    average_rating = sum(ratings) / len(ratings)
    return RATING_SCORE_PER_STAR * (average_rating - NEUTRAL_RATING)


def _score_recent_meal(
    restaurant_id: str,
    history: UserHistory,
    now_utc: datetime,
) -> float:
    meal_times = [
        _to_utc(meal.timestamp)
        for meal in history.meals
        if meal.restaurant_id == restaurant_id
        and _to_utc(meal.timestamp) <= now_utc
    ]
    if not meal_times:
        return 0.0

    elapsed_seconds = (now_utc - max(meal_times)).total_seconds()
    elapsed_days = elapsed_seconds / SECONDS_PER_DAY
    remaining_penalty = max(
        0.0,
        1.0 - elapsed_days / RECENT_MEAL_WINDOW_DAYS,
    )
    if remaining_penalty == 0.0:
        return 0.0
    return RECENT_MEAL_PENALTY * remaining_penalty


def score_restaurants(
    candidates: list[FilteredRestaurant],
    all_restaurants: list[Restaurant],
    preferences: UserPreferences,
    history: UserHistory,
    now: datetime,
) -> list[ScoredRestaurant]:
    """Score and sort filtered candidates using preference and history signals."""
    if preferences.user_id != history.user_id:
        raise ValueError("preferences and history must belong to the same user")
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")

    now_utc = _to_utc(now)
    restaurant_cuisines = {
        restaurant.id: set(restaurant.cuisines) for restaurant in all_restaurants
    }
    preferred_cuisines = set(preferences.preferred_cuisines)
    scored: list[ScoredRestaurant] = []

    for candidate in candidates:
        restaurant = candidate.restaurant
        candidate_cuisines = set(restaurant.cuisines)

        preference_score = (
            PREFERRED_CUISINE_MATCH_SCORE
            if candidate_cuisines.intersection(preferred_cuisines)
            else 0.0
        )
        swipe_score = _score_swipes(
            candidate_cuisines,
            history,
            restaurant_cuisines,
            now_utc,
        )
        rating_score = _score_ratings(restaurant.id, history, now_utc)
        recent_meal_score = _score_recent_meal(restaurant.id, history, now_utc)
        total_score = (
            preference_score + swipe_score + rating_score + recent_meal_score
        )

        reasons: list[str] = []
        if preference_score > 0:
            reasons.append(MATCHES_PREFERRED_CUISINE)
        if swipe_score > 0:
            reasons.append(POSITIVE_CUISINE_SWIPE_HISTORY)
        elif swipe_score < 0:
            reasons.append(NEGATIVE_CUISINE_SWIPE_HISTORY)
        if rating_score > 0:
            reasons.append(POSITIVE_PAST_RATING)
        elif rating_score < 0:
            reasons.append(NEGATIVE_PAST_RATING)
        if recent_meal_score < 0:
            reasons.append(RECENTLY_VISITED)

        breakdown = ScoreBreakdown(
            preference_score=preference_score,
            swipe_score=swipe_score,
            rating_score=rating_score,
            recent_meal_score=recent_meal_score,
            total_score=total_score,
        )
        scored.append(
            ScoredRestaurant(
                restaurant=restaurant,
                distance_meters=candidate.distance_meters,
                distance_method=candidate.distance_method,
                walking_minutes=candidate.walking_minutes,
                warnings=candidate.warnings,
                open_now=candidate.open_now,
                open_at_arrival=candidate.open_at_arrival,
                arrival_at=candidate.arrival_at,
                score=total_score,
                score_breakdown=breakdown,
                reasons=reasons,
            )
        )

    return sorted(scored, key=lambda item: (-item.score, item.restaurant.id))
