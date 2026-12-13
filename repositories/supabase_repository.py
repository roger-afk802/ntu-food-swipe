"""Request-scoped PostgREST repository using only the caller's verified access token."""

from datetime import datetime
from uuid import UUID

import httpx
from pydantic import ValidationError

from api_schemas import CurrentUserResponse, SelectedVisit, SwipeEvent, VisitReview
from repositories.memory_repository import ConflictError, PrivateResourceNotFound
from schemas import MealRecord, RatingRecord, Restaurant, RestaurantCollection, SwipeRecord, UserHistory, UserPreferences


class SupabaseUnavailable(Exception):
    pass


class SupabaseUnauthorized(Exception):
    pass


class SupabaseInvalidInput(Exception):
    pass


class SupabaseAPI:
    def __init__(self, client: httpx.Client, url: str, key: str):
        self.client = client
        self.url = url
        self.key = key

    def request(self, token, method, path, *, params=None, payload=None, prefer=None):
        headers = {"apikey": self.key, "Authorization": f"Bearer {token}"}
        if prefer:
            headers["Prefer"] = prefer
        try:
            response = self.client.request(method, self.url + path, headers=headers, params=params, json=payload)
        except httpx.RequestError:
            raise SupabaseUnavailable from None
        if response.is_success:
            try:
                return response.json() if response.content else None
            except ValueError:
                raise SupabaseUnavailable from None
        if response.status_code == 401 or (path == "/auth/v1/user" and response.status_code in {400, 403, 422}):
            raise SupabaseUnauthorized
        if response.status_code == 404 and path.startswith("/rest/v1/rpc/"):
            # A missing RPC is a deployment error, not a missing user resource.
            try:
                if response.json().get("code") == "PT404":
                    raise PrivateResourceNotFound("Resource not found.")
            except (ValueError, AttributeError):
                pass
        if response.status_code == 409:
            raise ConflictError("The operation conflicts with existing data.")
        if response.status_code == 422 and path.startswith("/rest/v1/rpc/"):
            raise SupabaseInvalidInput
        raise SupabaseUnavailable

    def verify_user(self, token: str, *, require_permanent: bool = False) -> str:
        data = self.request(token, "GET", "/auth/v1/user")
        try:
            if require_permanent and data.get("is_anonymous") is True:
                raise SupabaseUnauthorized
            return str(UUID(data["id"]))
        except (AttributeError, KeyError, TypeError, ValueError):
            raise SupabaseUnauthorized from None


class SupabaseRepository:
    def __init__(self, api: SupabaseAPI, token: str, user_id: str):
        self.api, self.token, self.user_id = api, token, user_id

    def _request(self, method, path, **kwargs):
        return self.api.request(self.token, method, "/rest/v1/" + path, **kwargs)

    def _rpc(self, name, payload):
        return self._request("POST", "rpc/" + name, payload=payload)

    def _rpc_row(self, name, payload):
        data = self._rpc(name, payload)
        if isinstance(data, list) and len(data) == 1:
            data = data[0]
        if not isinstance(data, dict):
            raise SupabaseUnavailable
        return data

    def _rows(self, table, select, order, **filters):
        rows = []
        offset = 0
        while True:
            params = {"select": select, "order": order, "limit": 500, "offset": offset, **filters}
            page = self._request("GET", table, params=params)
            if not isinstance(page, list):
                raise SupabaseUnavailable
            if not page:
                return rows
            rows.extend(page)
            offset += len(page)

    def _one(self, table, fields, **filters):
        page = self._request("GET", table, params={"select": fields, "limit": 1, **filters})
        if not isinstance(page, list):
            raise SupabaseUnavailable
        return page[0] if page else None

    def _owner(self, user_id, column="user_id"):
        if user_id != self.user_id:
            raise PrivateResourceNotFound("Resource not found.")
        return {column: f"eq.{self.user_id}"}

    def _public_ids(self, keys):
        keys = sorted(set(keys))
        result = {}
        for start in range(0, len(keys), 200):
            rows = self._rpc("foodie_restaurant_public_ids", {"restaurant_keys": keys[start:start + 200]})
            result.update((row["restaurant_key"], row["public_id"]) for row in rows)
        return result

    def published_restaurant_ids(self) -> set[str]:
        rows = self._rows("restaurants", "public_id", "public_id")
        try:
            ids = {row["public_id"] for row in rows}
        except (KeyError, TypeError):
            raise SupabaseUnavailable from None
        if len(ids) != len(rows) or not all(isinstance(identity, str) for identity in ids):
            raise SupabaseUnavailable
        return ids

    def list_restaurants(self):
        rows = self._rows("restaurants",
            "public_id,name,cuisines,latitude,longitude,price_min,price_max,price_band,is_open,opening_hours,"
            "opening_hours_stale,meal_periods,dietary_tags,address,image_url,google_place_id,real_data,navigation",
            "public_id")
        try:
            return [Restaurant.model_validate(row | {"id": row["public_id"],
                    "opening_hours": None if row["opening_hours_stale"] else row["opening_hours"]})
                    for row in rows]
        except (KeyError, ValidationError, TypeError):
            raise SupabaseUnavailable from None

    def has_user(self, user_id):
        return self._one("profiles", "id", **self._owner(user_id, "id")) is not None

    def _preferences(self, user_id):
        row = self._one("user_preferences", "cuisines,preferred_budget", **self._owner(user_id)) or {}
        return UserPreferences(user_id=user_id, preferred_cuisines=row.get("cuisines", []),
                               preferred_budget=row.get("preferred_budget"))

    def me(self, user_id):
        if not self.has_user(user_id):
            raise SupabaseUnauthorized
        owner = self._owner(user_id)
        return CurrentUserResponse(user_id=user_id, preferences=self._preferences(user_id),
            swipe_count=len(self._rows("swipe_records", "id", "id", **owner)),
            visit_count=len(self._rows("visits", "id", "id", **owner)),
            review_count=len(self._rows("reviews", "id", "id", **owner)),
            restaurant_data_source="real")

    def get_preferences_and_history(self, user_id):
        if not self.has_user(user_id):
            return None
        owner = self._owner(user_id)
        swipes = self._rows("swipe_records", "restaurant_id,direction,created_at", "id", **owner)
        ratings = self._rows("reviews", "restaurant_id,rating,created_at", "id", **owner)
        meals = self._rows("visits", "restaurant_id,confirmed_at", "id", status="eq.completed", **owner)
        ids = self._public_ids(row["restaurant_id"] for row in swipes + ratings + meals)
        return self._preferences(user_id), UserHistory(user_id=user_id,
            swipes=[SwipeRecord(restaurant_id=ids[r["restaurant_id"]], direction=r["direction"],
                     timestamp=r["created_at"]) for r in swipes if r["restaurant_id"] in ids],
            ratings=[RatingRecord(restaurant_id=ids[r["restaurant_id"]], rating=r["rating"],
                      timestamp=r["created_at"]) for r in ratings if r["restaurant_id"] in ids],
            meals=[MealRecord(restaurant_id=ids[r["restaurant_id"]], timestamp=r["confirmed_at"])
                   for r in meals if r["restaurant_id"] in ids])

    def set_preferences(self, user_id, data):
        owner = self._owner(user_id)
        payload = {"cuisines": data.preferred_cuisines, "preferred_budget": data.preferred_budget}
        rows = self._request("PATCH", "user_preferences", params=owner, payload=payload,
                             prefer="return=representation")
        if not rows:
            try:
                self._request("POST", "user_preferences", payload=payload | {"user_id": user_id})
            except ConflictError:
                self._request("PATCH", "user_preferences", params=owner, payload=payload)
        return UserPreferences(user_id=user_id, **data.model_dump())

    def record_swipe(self, user_id, data, now: datetime):
        self._owner(user_id)
        row = self._rpc_row("foodie_record_swipe", {"restaurant": data.restaurant_id, "event": data.event_id,
                                               "swipe_direction": data.direction})
        return SwipeEvent(**data.model_dump(), timestamp=row["created_at"])

    def select_visit(self, user_id, data, now: datetime):
        self._owner(user_id)
        row = self._rpc_row("foodie_select_visit", {"restaurant": data.restaurant_id, "event": data.event_id})
        return SelectedVisit(**data.model_dump(), visit_id=row["id"], timestamp=row["selected_at"])

    @staticmethod
    def _uuid(value):
        try:
            return str(UUID(value))
        except ValueError:
            raise PrivateResourceNotFound("Resource not found.") from None

    def record_review(self, user_id, data, now: datetime):
        self._owner(user_id)
        row = self._rpc_row("foodie_record_review", {"visit": self._uuid(data.visit_id), "stars": data.rating,
                                                "review_text": data.comment})
        public_id = self._public_ids([row["restaurant_id"]]).get(row["restaurant_id"])
        if public_id is None:
            raise SupabaseUnavailable
        return VisitReview(visit_id=row["visit_id"], rating=row["rating"], comment=row["comment"],
                           restaurant_id=public_id, timestamp=row["created_at"])

    def _collections(self, user_id, collection_id=None):
        owner = self._owner(user_id, "owner_id")
        filters = {} if collection_id is None else {"id": f"eq.{self._uuid(collection_id)}"}
        rows = self._rows("collections", "id,name", "created_at,id", **owner, **filters)
        if not rows:
            return []
        scope = {} if collection_id is None else {"collection_id": filters["id"]}
        members = self._rows("collection_restaurants", "collection_id,restaurant_id",
                             "collection_id,position.nullslast,restaurant_id", **owner, **scope)
        ids = self._public_ids(r["restaurant_id"] for r in members)
        restaurants = {row["id"]: [] for row in rows}
        for member in members:
            if member["collection_id"] in restaurants and member["restaurant_id"] in ids:
                restaurants[member["collection_id"]].append(ids[member["restaurant_id"]])
        return [RestaurantCollection(id=row["id"], name=row["name"], user_id=user_id,
                                     restaurant_ids=restaurants[row["id"]]) for row in rows]

    def list_for_user(self, user_id):
        return self._collections(user_id)

    def get_collection(self, user_id, collection_id):
        rows = self._collections(user_id, collection_id)
        if not rows:
            raise PrivateResourceNotFound("Collection not found.")
        return rows[0]

    def _save_collection(self, user_id, collection_id, data):
        self._owner(user_id)
        row = self._rpc("foodie_save_collection", {
            "target_collection": collection_id, "new_name": data.name, "public_ids": data.restaurant_ids,
        })
        try:
            return RestaurantCollection.model_validate(row)
        except ValidationError:
            raise SupabaseUnavailable from None

    def create_collection(self, user_id, data):
        return self._save_collection(user_id, None, data)

    def patch_collection(self, user_id, collection_id, data):
        return self._save_collection(user_id, self._uuid(collection_id), data)

    def delete_collection(self, user_id, collection_id):
        rows = self._request("DELETE", "collections", params={"id": f"eq.{self._uuid(collection_id)}",
                             **self._owner(user_id, "owner_id")}, prefer="return=representation")
        if not rows:
            raise PrivateResourceNotFound("Collection not found.")
