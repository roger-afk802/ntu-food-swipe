"""Recommendation HTTP endpoints and mock user workflows."""

from fastapi import APIRouter, Request, Response

from api_errors import APIError, documented_errors
from api_schemas import (
    CollectionInput, CollectionPatch, CurrentUserResponse, Identifier, PreferenceInput,
    RecommendationInput, ReviewInput, SelectedVisit, SwipeEvent, SwipeInput, VisitInput,
    VisitReview,
)
from dependencies import Catalog, CurrentUser, Now, Provider, Repo
from schemas import RecommendationResponse, RestaurantCollection, UserPreferences
from services.google_places import LivePlaceResponse
from services.recommender import recommend_restaurants

router = APIRouter(prefix="/api", responses=documented_errors(401, 500, 503))


def require_restaurants(catalog: Catalog, ids: list[str]) -> None:
    known = {restaurant.id for restaurant in catalog.list_restaurants()}
    if not set(ids) <= known:
        raise APIError(404, "restaurant_not_found", "Restaurant not found.")


@router.get("/me", tags=["Account"])
def me(request: Request, user: CurrentUser, repository: Repo) -> CurrentUserResponse:
    """Return the current mock account, its preferences, and activity counts."""
    return repository.me(user).model_copy(update={
        "restaurant_data_source": ("real" if request.app.state.settings.uses_supabase
                                   else request.app.state.settings.restaurant_data_source),
    })


@router.post("/preferences", tags=["Account"], responses=documented_errors(422))
def preferences(data: PreferenceInput, user: CurrentUser, repository: Repo) -> UserPreferences:
    """Replace the current user's cuisines and optional default budget."""
    return repository.set_preferences(user, data)


@router.post("/recommendations", tags=["Recommendation"],
             responses=documented_errors(404, 422, 503))
def recommendations(
    data: RecommendationInput, request: Request, user: CurrentUser, repository: Repo,
    catalog: Catalog, provider: Provider, now: Now,
) -> RecommendationResponse:
    """Run the recommendation engine using the current account and an optional owned collection."""
    collection = None if data.collection_id is None else repository.get_collection(user, data.collection_id)
    account = repository.get_preferences_and_history(user)
    if account is None:
        raise APIError(401, "invalid_identity", "Account is unavailable.")
    preferences, history = account
    favorite_ids = set()
    if collection is None:
        favorite_ids = {
            identity for item in repository.list_for_user(user) for identity in item.restaurant_ids
        }
    settings = request.app.state.settings
    return recommend_restaurants(
        catalog.list_restaurants(), data, preferences, history, now,
        distance_provider=provider, collection=collection,
        session_exposure_counts=data.session_exposure_counts,
        session_last_exposure_rounds=data.session_last_exposure_rounds,
        favorite_ids=favorite_ids, chain_penalty=settings.major_chain_penalty,
        chain_limit=settings.major_chain_limit,
    )


@router.post("/restaurants/{restaurant_id}/google-place", tags=["Recommendation"],
             responses=documented_errors(404, 422))
def google_place(
    restaurant_id: Identifier, request: Request, response: Response, user: CurrentUser, catalog: Catalog,
) -> LivePlaceResponse:
    """Read live Google Maps details for a reviewed ID, when explicitly requested."""
    response.headers["Cache-Control"] = "private, no-store"
    places = request.app.state.google_places
    if places is None:
        return LivePlaceResponse(status="unavailable")
    rows = catalog.list_restaurants()
    found = next((row for row in rows if row.id == restaurant_id), None)
    if found is None:
        raise APIError(404, "restaurant_not_found", "Restaurant not found.")
    navigation = found.navigation
    if navigation is None or not navigation.verified_google_place_id:
        return LivePlaceResponse(status="unlinked")
    place_id = navigation.verified_google_place_id
    if sum(bool(row.navigation and row.navigation.verified_google_place_id == place_id) for row in rows) != 1:
        return LivePlaceResponse(status="needs_review")
    return places.details(place_id)


@router.post("/swipes", tags=["Activity"], responses=documented_errors(404, 409, 422))
def swipes(data: SwipeInput, user: CurrentUser, repository: Repo, catalog: Catalog, now: Now) -> SwipeEvent:
    """Record one left or right swipe. Identical retries reuse the original event."""
    require_restaurants(catalog, [data.restaurant_id])
    return repository.record_swipe(user, data, now)


@router.post("/visits/select", tags=["Activity"], responses=documented_errors(404, 409, 422))
def select_visit(
    data: VisitInput, user: CurrentUser, repository: Repo, catalog: Catalog, now: Now,
) -> SelectedVisit:
    """Record a final selection with a stable visit ID for identical retries."""
    require_restaurants(catalog, [data.restaurant_id])
    return repository.select_visit(user, data, now)


@router.post("/reviews", tags=["Activity"], responses=documented_errors(404, 409, 422))
def reviews(data: ReviewInput, user: CurrentUser, repository: Repo, now: Now) -> VisitReview:
    """Record one rating and optional comment for a visit selected by this user."""
    return repository.record_review(user, data, now)


@router.get("/collections", tags=["Collections"])
def collections(user: CurrentUser, repository: Repo) -> list[RestaurantCollection]:
    """List the current user's private restaurant collections."""
    return repository.list_for_user(user)


@router.post("/collections", status_code=201, tags=["Collections"],
             responses=documented_errors(404, 422))
def create_collection(
    data: CollectionInput, user: CurrentUser, repository: Repo, catalog: Catalog,
) -> RestaurantCollection:
    """Create a named collection with up to 100 distinct known restaurant IDs."""
    require_restaurants(catalog, data.restaurant_ids)
    return repository.create_collection(user, data)


@router.patch("/collections/{collection_id}", tags=["Collections"],
              responses=documented_errors(404, 422))
def patch_collection(
    collection_id: Identifier, data: CollectionPatch, user: CurrentUser,
    repository: Repo, catalog: Catalog,
) -> RestaurantCollection:
    """Update the name, restaurant list, or both on an owned collection."""
    if data.restaurant_ids is not None:
        require_restaurants(catalog, data.restaurant_ids)
    return repository.patch_collection(user, collection_id, data)


@router.delete("/collections/{collection_id}", status_code=204, tags=["Collections"],
                responses=documented_errors(404, 422))
def delete_collection(collection_id: Identifier, user: CurrentUser, repository: Repo) -> Response:
    """Delete an owned collection and return an empty response."""
    repository.delete_collection(user, collection_id)
    return Response(status_code=204)
