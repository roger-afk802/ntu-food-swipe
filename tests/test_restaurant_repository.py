from repositories.restaurant_repository import JsonRestaurantRepository


def test_json_repository_loads_restaurants() -> None:
    restaurants = JsonRestaurantRepository().list_restaurants()

    assert len(restaurants) == 30
    assert len({restaurant.id for restaurant in restaurants}) == 30
    assert restaurants[0].id == "restaurant-001"
