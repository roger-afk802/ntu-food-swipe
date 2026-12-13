"""Process-local repositories initialized from independent fixture snapshots."""

from copy import deepcopy
from datetime import datetime
from threading import Lock
from typing import Protocol
from uuid import uuid4

from api_schemas import (
    CollectionInput, CollectionPatch, CurrentUserResponse, PreferenceInput, ReviewInput,
    SelectedVisit, SwipeEvent, SwipeInput, VisitInput, VisitReview,
)
from repositories.collection_repository import CollectionRepository
from repositories.user_repository import UserRepository
from schemas import RatingRecord, RestaurantCollection, SwipeRecord, UserHistory, UserPreferences


class ConflictError(Exception):
    pass


class PrivateResourceNotFound(Exception):
    pass


class ApplicationRepository(UserRepository, CollectionRepository, Protocol):
    def has_user(self, user_id: str) -> bool: ...
    def me(self, user_id: str) -> CurrentUserResponse: ...
    def set_preferences(self, user_id: str, data: PreferenceInput) -> UserPreferences: ...
    def record_swipe(self, user_id: str, data: SwipeInput, now: datetime) -> SwipeEvent: ...
    def select_visit(self, user_id: str, data: VisitInput, now: datetime) -> SelectedVisit: ...
    def record_review(self, user_id: str, data: ReviewInput, now: datetime) -> VisitReview: ...
    def get_collection(self, user_id: str, collection_id: str) -> RestaurantCollection: ...
    def create_collection(self, user_id: str, data: CollectionInput) -> RestaurantCollection: ...
    def patch_collection(self, user_id: str, collection_id: str, data: CollectionPatch) -> RestaurantCollection: ...
    def delete_collection(self, user_id: str, collection_id: str) -> None: ...


class MemoryRepository:
    def __init__(self, users, collections):
        self._users = deepcopy(users)
        self._collections = deepcopy(collections)
        self._swipes: dict[tuple[str, str], SwipeEvent] = {}
        self._visits: dict[tuple[str, str], SelectedVisit] = {}
        self._visit_events: dict[tuple[str, str], SelectedVisit] = {}
        self._reviews: dict[tuple[str, str], VisitReview] = {}
        self._lock = Lock()

    def has_user(self, user_id: str) -> bool:
        return user_id in self._users

    def me(self, user_id: str) -> CurrentUserResponse:
        with self._lock:
            preferences, history = self._users[user_id]
            return CurrentUserResponse(
                user_id=user_id, preferences=preferences.model_copy(deep=True),
                swipe_count=len(history.swipes),
                visit_count=sum(owner == user_id for owner, _ in self._visits),
                review_count=sum(owner == user_id for owner, _ in self._reviews),
            )

    def get_preferences_and_history(self, user_id: str) -> tuple[UserPreferences, UserHistory] | None:
        with self._lock:
            return deepcopy(self._users.get(user_id))

    def set_preferences(self, user_id: str, data: PreferenceInput) -> UserPreferences:
        preferences = UserPreferences(user_id=user_id, **data.model_dump())
        with self._lock:
            _, history = self._users[user_id]
            self._users[user_id] = preferences, history
            return preferences.model_copy(deep=True)

    def record_swipe(self, user_id: str, data: SwipeInput, now: datetime) -> SwipeEvent:
        key = user_id, data.event_id
        with self._lock:
            previous = self._swipes.get(key)
            if previous is not None:
                if previous.model_dump(exclude={"timestamp"}) != data.model_dump():
                    raise ConflictError("Swipe event ID already has different content.")
                return previous.model_copy()
            event = SwipeEvent(**data.model_dump(), timestamp=now)
            self._users[user_id][1].swipes.append(SwipeRecord(
                restaurant_id=data.restaurant_id, direction=data.direction, timestamp=now,
            ))
            self._swipes[key] = event
            return event.model_copy()

    def select_visit(self, user_id: str, data: VisitInput, now: datetime) -> SelectedVisit:
        key = user_id, data.event_id
        with self._lock:
            previous = self._visit_events.get(key)
            if previous is not None:
                if previous.restaurant_id != data.restaurant_id:
                    raise ConflictError("Selection event ID already has different content.")
                return previous.model_copy()
            visit = SelectedVisit(**data.model_dump(), visit_id=uuid4().hex, timestamp=now)
            self._visits[user_id, visit.visit_id] = visit
            self._visit_events[key] = visit
            return visit.model_copy()

    def record_review(self, user_id: str, data: ReviewInput, now: datetime) -> VisitReview:
        key = user_id, data.visit_id
        with self._lock:
            visit = self._visits.get(key)
            if visit is None:
                raise PrivateResourceNotFound("Visit not found.")
            previous = self._reviews.get(key)
            if previous is not None:
                if previous.rating != data.rating or previous.comment != data.comment:
                    raise ConflictError("Visit already has a different review.")
                return previous.model_copy()
            review = VisitReview(**data.model_dump(), restaurant_id=visit.restaurant_id, timestamp=now)
            self._users[user_id][1].ratings.append(RatingRecord(
                restaurant_id=visit.restaurant_id, rating=data.rating, timestamp=now,
            ))
            self._reviews[key] = review
            return review.model_copy()

    def list_for_user(self, user_id: str) -> list[RestaurantCollection]:
        with self._lock:
            return deepcopy(list(self._collections[user_id].values()))

    def _owned_collection(self, user_id: str, collection_id: str) -> RestaurantCollection:
        item = self._collections[user_id].get(collection_id)
        if item is None:
            raise PrivateResourceNotFound("Collection not found.")
        return item

    def get_collection(self, user_id: str, collection_id: str) -> RestaurantCollection:
        with self._lock:
            return self._owned_collection(user_id, collection_id).model_copy(deep=True)

    def create_collection(self, user_id: str, data: CollectionInput) -> RestaurantCollection:
        item = RestaurantCollection(id=uuid4().hex, user_id=user_id, **data.model_dump())
        with self._lock:
            self._collections[user_id][item.id] = item
            return item.model_copy(deep=True)

    def patch_collection(self, user_id: str, collection_id: str, data: CollectionPatch) -> RestaurantCollection:
        with self._lock:
            item = self._owned_collection(user_id, collection_id)
            updated = item.model_copy(update=data.model_dump(exclude_unset=True), deep=True)
            self._collections[user_id][collection_id] = updated
            return updated.model_copy(deep=True)

    def delete_collection(self, user_id: str, collection_id: str) -> None:
        with self._lock:
            self._owned_collection(user_id, collection_id)
            del self._collections[user_id][collection_id]
