"""Replaceable identity, repositories, and distance dependencies."""

from datetime import datetime, timezone
from typing import Annotated

from fastapi import Depends, Request, Security
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer

from repositories.memory_repository import ApplicationRepository
from repositories.supabase_repository import SupabaseRepository, SupabaseUnavailable
from repositories.restaurant_repository import RestaurantRepository
from services.distance_provider import DistanceProvider
from api_errors import APIError

DEV_ID = APIKeyHeader(name="X-Dev-User-Id", auto_error=False,
                      description="Mock account header, enabled only for local development.")


BEARER = HTTPBearer(auto_error=False)


def get_supabase_repository(
    request: Request, authorization: Annotated[HTTPAuthorizationCredentials | None, Security(BEARER)],
) -> SupabaseRepository | None:
    if not request.app.state.settings.uses_supabase:
        return None
    if authorization is None or len(authorization.credentials) > 8192:
        raise APIError(401, "authentication_required", "Provide a valid bearer access token.")
    token = authorization.credentials
    api = request.app.state.supabase
    user_id = api.verify_user(token, require_permanent=request.app.state.settings.repository_backend == "hybrid")
    return SupabaseRepository(api, token, user_id)


SupabaseRepo = Annotated[SupabaseRepository | None, Depends(get_supabase_repository)]


def get_repository(request: Request, supabase: SupabaseRepo) -> ApplicationRepository:
    return supabase if supabase is not None else request.app.state.repository


def get_restaurants(request: Request, supabase: SupabaseRepo) -> RestaurantRepository:
    state = request.app.state
    if state.settings.repository_backend == "hybrid":
        if not state.hybrid_catalog_verified:
            with state.hybrid_catalog_lock:
                if not state.hybrid_catalog_verified:
                    if supabase is None or supabase.published_restaurant_ids() != state.hybrid_catalog_ids:
                        raise SupabaseUnavailable
                    state.hybrid_catalog_verified = True
        return state.restaurants
    return supabase if supabase is not None else state.restaurants


def get_provider(request: Request) -> DistanceProvider:
    return request.app.state.distance_provider


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


Repo = Annotated[ApplicationRepository, Depends(get_repository)]
Catalog = Annotated[RestaurantRepository, Depends(get_restaurants)]
Provider = Annotated[DistanceProvider, Depends(get_provider)]
Now = Annotated[datetime, Depends(utc_now)]


def get_current_user(
    request: Request, supabase: SupabaseRepo, header: Annotated[str | None, Security(DEV_ID)],
) -> str:
    if supabase is not None:
        return supabase.user_id
    settings = request.app.state.settings
    if settings.environment != "development" or not settings.enable_dev_auth:
        raise APIError(401, "authentication_required", "Authentication is unavailable in this mode.")
    if not header or len(header) > 128 or not request.app.state.repository.has_user(header):
        raise APIError(401, "invalid_identity", "Provide a valid development user header.")
    return header


CurrentUser = Annotated[str, Depends(get_current_user)]
