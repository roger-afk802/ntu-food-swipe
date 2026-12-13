import json
from pathlib import Path
from typing import Protocol

from schemas import UserHistory, UserPreferences

DEFAULT_DATA_PATH = Path(__file__).resolve().parents[1] / "data" / "users.json"


class UserRepository(Protocol):
    def get_preferences_and_history(
        self, user_id: str
    ) -> tuple[UserPreferences, UserHistory] | None:
        """Return a user's preferences and history, or None if they do not exist."""
        ...


class JsonUserRepository:
    def __init__(self, data_path: Path = DEFAULT_DATA_PATH) -> None:
        self._data_path = data_path

    def list_users(self) -> dict[str, tuple[UserPreferences, UserHistory]]:
        with self._data_path.open(encoding="utf-8") as data_file:
            records = json.load(data_file)
        return {record["user_id"]: self._account(record) for record in records}

    @staticmethod
    def _account(record: dict) -> tuple[UserPreferences, UserHistory]:
        user_id = record["user_id"]
        return (
            UserPreferences.model_validate({**record["preferences"], "user_id": user_id}),
            UserHistory.model_validate({**record["history"], "user_id": user_id}),
        )

    def get_preferences_and_history(
        self, user_id: str
    ) -> tuple[UserPreferences, UserHistory] | None:
        with self._data_path.open(encoding="utf-8") as data_file:
            records = json.load(data_file)

        for record in records:
            if record.get("user_id") == user_id:
                return self._account(record)

        return None
