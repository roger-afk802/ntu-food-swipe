import json
from pathlib import Path
from typing import Protocol

from schemas import RestaurantCollection

DEFAULT_DATA_PATH = Path(__file__).resolve().parents[1] / "data" / "product_collections.json"


class CollectionRepository(Protocol):
    def list_for_user(self, user_id: str) -> list[RestaurantCollection]:
        """Return only collections owned by the current user."""
        ...


class JsonCollectionRepository:
    def __init__(self, data_path: Path = DEFAULT_DATA_PATH) -> None:
        self._data_path = data_path

    def list_for_user(self, user_id: str) -> list[RestaurantCollection]:
        with self._data_path.open(encoding="utf-8") as source:
            records = json.load(source).get(user_id, [])
        return [
            RestaurantCollection.model_validate(record)
            for record in records if record.get("user_id") == user_id
        ]
