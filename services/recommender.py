from collections.abc import Mapping, Set
from datetime import datetime
from random import Random

from schemas import (
    RecommendationDiagnostics,
    RecommendationRequest,
    RecommendationResponse,
    Restaurant,
    RestaurantCollection,
    UserHistory,
    UserPreferences,
)
from services.distance_provider import DistanceProvider
from services.filtering import filter_restaurants
from services.scoring import score_restaurants
from services.selection import MAJOR_CHAIN_LIMIT, MAJOR_CHAIN_PENALTY, select_recommendations


def recommend_restaurants(
    restaurants: list[Restaurant],
    request: RecommendationRequest,
    preferences: UserPreferences,
    history: UserHistory,
    now: datetime,
    rng: Random | None = None,
    *,
    distance_provider: DistanceProvider | None = None,
    collection: RestaurantCollection | None = None,
    session_exposure_counts: Mapping[str, int] | None = None,
    session_last_exposure_rounds: Mapping[str, int] | None = None,
    favorite_ids: Set[str] = frozenset(),
    chain_penalty: int = MAJOR_CHAIN_PENALTY,
    chain_limit: int = MAJOR_CHAIN_LIMIT,
) -> RecommendationResponse:
    """Run filtering, scoring, and selection on caller-supplied data."""
    collection_ids = None
    if request.collection_id is not None:
        if (collection is None or collection.id != request.collection_id
                or collection.user_id != preferences.user_id):
            raise ValueError("restaurant collection not found for current user")
        collection_ids = set(collection.restaurant_ids)
    diagnostics = RecommendationDiagnostics()
    candidates = filter_restaurants(
        restaurants, request, distance_provider=distance_provider, now=now,
        collection_ids=collection_ids, diagnostics=diagnostics,
    )
    scored = score_restaurants(candidates, restaurants, preferences, history, now)
    return RecommendationResponse(
        restaurants=select_recommendations(
            scored, rng, session_exposure_counts=session_exposure_counts,
            session_last_exposure_rounds=session_last_exposure_rounds,
            chain_exempt_ids=collection_ids if collection_ids is not None else favorite_ids,
            chain_penalty=chain_penalty, chain_limit=chain_limit,
        ),
        eligible_count=len(candidates),
        diagnostics=diagnostics,
    )
