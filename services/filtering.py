from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Literal

from schemas import PriceBand, FilteredRestaurant, RecommendationDiagnostics, RecommendationRequest, Restaurant
from services.distance_provider import (
    DistanceDestination,
    DistanceProvider,
    DistanceProviderUnavailable,
    get_distance_provider,
)
from services.opening_hours import local_time, scheduled_open

OPEN_STATUS_UNKNOWN = "open_status_unknown"
BUDGET_FIT_UNKNOWN = "budget_fit_unknown"
BUDGET_FIT_POSSIBLE = "budget_fit_possible"
PRICE_BOUNDS: dict[PriceBand, tuple[int | None, int | None]] = {
    "up_to_100": (None, 100),
    "100_to_150": (100, 150),
    "150_to_200": (150, 200),
    "200_to_300": (200, 300),
    "300_to_500": (300, 500),
    "500_plus": (500, None),
}


def budget_fit(restaurant: Restaurant, maximum: int) -> Literal["supported", "possible", "over_budget", "unknown"]:
    low, high = restaurant.price_min, restaurant.price_max
    if restaurant.price_band is not None:
        low, high = PRICE_BOUNDS[restaurant.price_band]
    if low is not None and low > maximum:
        return "over_budget"
    if high is not None and high <= maximum:
        return "supported"
    if low is not None or restaurant.price_band == "up_to_100":
        return "possible"
    return "unknown"

MEAL_PERIOD_UNKNOWN = "meal_period_unknown"
ARRIVAL_OPEN_STATUS_UNKNOWN = "arrival_open_status_unknown"
OPEN_STATUS_CONFLICT = "opening_hours_conflict"


def _before_distance(
    restaurants: list[Restaurant],
    request: RecommendationRequest,
    now: datetime | None,
    collection_ids: set[str] | None,
    diagnostics: RecommendationDiagnostics,
) -> list[tuple[Restaurant, list[str], bool | None]]:
    matches = []
    counts: Counter[str] = Counter()
    exclusions: Counter[str] = Counter()
    details: Counter[str] = Counter()
    dietary = set(request.dietary_requirements)
    diagnostics.remaining["input"] = len(restaurants)

    for restaurant in restaurants:
        warnings: list[str] = []
        if collection_ids is not None and restaurant.id not in collection_ids:
            exclusions["outside_collection"] += 1
            continue
        counts["collection"] += 1

        if request.meal_period is not None:
            if restaurant.meal_periods is None:
                warnings.append(MEAL_PERIOD_UNKNOWN)
            elif request.meal_period not in restaurant.meal_periods:
                exclusions["meal_period_mismatch"] += 1
                continue
        counts["meal_period"] += 1

        if dietary and not dietary.issubset(restaurant.dietary_tags or []):
            reason = "dietary_unknown" if restaurant.dietary_tags is None else "dietary_mismatch"
            exclusions[reason] += 1
            continue
        counts["dietary"] += 1

        schedule_status = scheduled_open(restaurant.opening_hours, now) if now is not None else None
        open_now = restaurant.is_open if schedule_status is None else schedule_status
        if open_now is False:
            exclusions["closed_now"] += 1
            if schedule_status is False and restaurant.is_open is True:
                details["closed_now_schedule_conflict"] += 1
            continue
        if open_now is None:
            warnings.append(OPEN_STATUS_UNKNOWN)
        elif schedule_status is True and restaurant.is_open is False:
            warnings.append(OPEN_STATUS_CONFLICT)
        counts["open_now"] += 1

        budget = budget_fit(restaurant, request.max_budget)
        if budget == "over_budget":
            exclusions["over_budget"] += 1
            continue
        if budget == "unknown":
            warnings.append(BUDGET_FIT_UNKNOWN)
        elif budget == "possible":
            warnings.append(BUDGET_FIT_POSSIBLE)
        counts["budget"] += 1
        matches.append((restaurant, warnings, open_now))

    diagnostics.remaining.update({
        stage: counts[stage] for stage in ("collection", "meal_period", "dietary", "open_now", "budget")
    })
    diagnostics.exclusions.update(exclusions)
    diagnostics.details.update(details)
    return matches


def filter_opening_and_budget(
    restaurants: list[Restaurant], request: RecommendationRequest,
) -> list[tuple[Restaurant, list[str]]]:
    """Legacy pre-distance entry point for historical experiment callers."""
    matches = _before_distance(restaurants, request, None, None, RecommendationDiagnostics())
    return [(item, warnings) for item, warnings, _ in matches]


def filter_restaurants(
    restaurants: list[Restaurant],
    request: RecommendationRequest,
    *,
    distance_provider: DistanceProvider | None = None,
    now: datetime | None = None,
    collection_ids: set[str] | None = None,
    diagnostics: RecommendationDiagnostics | None = None,
) -> list[FilteredRestaurant]:
    """Apply product rules around a single batch distance estimate."""
    if request.collection_id is not None and collection_ids is None:
        raise ValueError("requested restaurant collection must be resolved")
    if now is not None:
        now = local_time(now)
    if diagnostics is None:
        diagnostics = RecommendationDiagnostics()
    matches = _before_distance(restaurants, request, now, collection_ids, diagnostics)
    provider = get_distance_provider() if distance_provider is None else distance_provider
    distances = provider.estimate_batch(
        (request.latitude, request.longitude),
        [DistanceDestination(item.id, (item.latitude, item.longitude)) for item, _, _ in matches],
        max_walking_minutes=request.max_walking_minutes,
    )
    filtered = []
    exclusions: Counter[str] = Counter()
    details: Counter[str] = Counter()
    within_walk = 0
    for (restaurant, warnings, open_now), result in zip(matches, distances, strict=True):
        if result.status == "network_unavailable":
            raise DistanceProviderUnavailable(" ".join(result.warnings) or "Walking network unavailable")
        if result.status != "ok":
            exclusions[result.status] += 1
            details.update(result.warnings)
            continue
        if result.walking_minutes is None or result.walking_minutes > request.max_walking_minutes:
            exclusions["beyond_cutoff"] += 1
            continue
        within_walk += 1
        arrival_at = None
        open_at_arrival = None
        if now is not None:
            arrival_at = local_time(
                now.astimezone(timezone.utc) + timedelta(minutes=result.walking_minutes)
            )
            open_at_arrival = scheduled_open(restaurant.opening_hours, arrival_at)
            if open_at_arrival is False:
                exclusions["closed_at_arrival"] += 1
                continue
            if open_at_arrival is None and (open_now is True or restaurant.opening_hours):
                warnings.append(ARRIVAL_OPEN_STATUS_UNKNOWN)
        filtered.append(FilteredRestaurant(
            restaurant=restaurant,
            distance_meters=result.distance_meters,
            walking_minutes=result.walking_minutes,
            distance_method=result.distance_method,
            open_now=open_now,
            open_at_arrival=open_at_arrival,
            arrival_at=arrival_at,
            warnings=[*warnings, *result.warnings],
        ))
    diagnostics.remaining.update(walking=within_walk, arrival=len(filtered))
    diagnostics.exclusions.update(exclusions)
    diagnostics.details.update(details)
    return filtered
