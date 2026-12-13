from contextlib import asynccontextmanager
from pathlib import Path
from threading import Lock

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from api_errors import install_error_handlers
from config import Settings
from repositories.collection_repository import JsonCollectionRepository
from repositories.memory_repository import MemoryRepository
from repositories.restaurant_repository import (
    PRODUCT_RULES_PATH, JsonRestaurantRepository, RealRestaurantRepository,
)
from repositories.supabase_repository import SupabaseAPI
from repositories.user_repository import JsonUserRepository
from schemas import UserHistory, UserPreferences
from routers.api import router as api_router
from routers.health import router as health_router
from routers.pages import router as pages_router
from services.google_places import GooglePlaces
from services.distance_provider import (
    DistanceProviderUnavailable, HaversineDistanceProvider, WalkingNetworkDistanceProvider,
)


FRONTEND_DIR = Path(__file__).resolve().parent / "frontend"


class FrontendFiles(StaticFiles):
    """Serve the page and scripts so browsers revalidate them on every load.

    Without Cache-Control, browsers may reuse an old app.js for hours after an update
    (heuristic caching). no-cache keeps the copy but checks the ETag first (cheap 304).
    """

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


class MissingNetworkProvider:
    def estimate_batch(self, origin, destinations, *, max_walking_minutes=None):
        raise DistanceProviderUnavailable("WALKING_NETWORK_PATH is required.")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = Settings.from_env() if settings is None else settings

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if settings.repository_backend == "hybrid":
            app.state.distance_provider.ensure_available()
        if settings.uses_supabase:
            with httpx.Client(timeout=8, trust_env=False) as client:
                app.state.supabase = SupabaseAPI(client, settings.supabase_url.rstrip("/"),
                                                 settings.supabase_publishable_key)
                yield
        else:
            yield

    application = FastAPI(title="NTU Foodie Backend", version="0.3.0",
                          description="Recommendation API.", lifespan=lifespan)
    if settings.repository_backend == "memory":
        if settings.restaurant_data_source == "real":
            application.state.restaurants = RealRestaurantRepository(settings.real_catalog_path)
            users = {
                user_id: (UserPreferences(user_id=user_id, preferred_cuisines=[]),
                          UserHistory(user_id=user_id))
                for user_id in ("user-new", "user-preferences", "user-active")
            }
            collections = {user_id: {} for user_id in users}
        else:
            application.state.restaurants = JsonRestaurantRepository(product_details_path=PRODUCT_RULES_PATH)
            users = JsonUserRepository().list_users()
            fixtures = JsonCollectionRepository()
            collections = {
                user_id: {item.id: item for item in fixtures.list_for_user(user_id)}
                for user_id in users
            }
        application.state.repository = MemoryRepository(users, collections)
    elif settings.repository_backend == "hybrid":
        catalog = RealRestaurantRepository(settings.real_catalog_path)
        application.state.restaurants = catalog
        application.state.hybrid_catalog_ids = {restaurant.id for restaurant in catalog.list_restaurants()}
        application.state.hybrid_catalog_verified = False
        application.state.hybrid_catalog_lock = Lock()
    application.state.settings = settings
    application.state.google_places = GooglePlaces.from_env()
    if settings.distance_method == "haversine":
        application.state.distance_provider = HaversineDistanceProvider()
    elif settings.walking_network_path is not None:
        application.state.distance_provider = WalkingNetworkDistanceProvider(settings.walking_network_path)
    else:
        application.state.distance_provider = MissingNetworkProvider()
    if settings.cors_origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=["Content-Type", "X-Dev-User-Id", "Authorization"],
        )
    install_error_handlers(application)
    application.include_router(health_router)
    application.include_router(api_router)
    application.include_router(pages_router)
    if FRONTEND_DIR.is_dir():
        # Mounted last so API, health, and docs routes keep priority on the same origin.
        application.mount("/", FrontendFiles(directory=FRONTEND_DIR, html=True), name="frontend")
    return application


app = create_app()
