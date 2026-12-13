import json

import pytest
from pydantic import ValidationError

from repositories.restaurant_repository import JsonRestaurantRepository
from repositories.user_repository import JsonUserRepository


def test_json_repository_returns_new_user_with_empty_history() -> None:
    result = JsonUserRepository().get_preferences_and_history("user-new")

    assert result is not None
    preferences, history = result
    assert preferences.preferred_cuisines == []
    assert history.user_id == "user-new"
    assert history.swipes == []
    assert history.ratings == []
    assert history.meals == []


def test_json_repository_returns_user_preferences_and_history() -> None:
    result = JsonUserRepository().get_preferences_and_history("user-active")

    assert result is not None
    preferences, history = result
    assert preferences.preferred_cuisines == ["japanese", "noodles"]
    assert len(history.swipes) == 2
    assert len(history.ratings) == 1
    assert len(history.meals) == 1


def test_json_repository_returns_explicit_preferences() -> None:
    result = JsonUserRepository().get_preferences_and_history("user-preferences")

    assert result is not None
    preferences, _ = result
    assert preferences.preferred_cuisines == ["taiwanese", "vegetarian"]
    assert preferences.preferred_budget == 180


def test_json_repository_returns_none_for_unknown_user() -> None:
    assert JsonUserRepository().get_preferences_and_history("missing-user") is None


def test_user_history_restaurant_ids_exist_in_mock_data() -> None:
    restaurant_ids = {
        restaurant.id for restaurant in JsonRestaurantRepository().list_restaurants()
    }
    for user_id in ("user-new", "user-preferences", "user-active"):
        result = JsonUserRepository().get_preferences_and_history(user_id)

        assert result is not None
        _, history = result
        history_restaurant_ids = {
            record.restaurant_id
            for record in [*history.swipes, *history.ratings, *history.meals]
        }
        assert history_restaurant_ids <= restaurant_ids


def test_json_repository_rejects_invalid_user_data(tmp_path) -> None:
    data_path = tmp_path / "users.json"
    data_path.write_text(
        json.dumps(
            [
                {
                    "user_id": "invalid-user",
                    "preferences": {
                        "preferred_cuisines": [],
                        "preferred_budget": -1,
                    },
                    "history": {"swipes": [], "ratings": [], "meals": []},
                }
            ]
        ),
        encoding="utf-8",
    )
    repository = JsonUserRepository(data_path)

    with pytest.raises(ValidationError):
        repository.get_preferences_and_history("invalid-user")
