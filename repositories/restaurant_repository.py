import json
import re
from pathlib import Path
from typing import Protocol, get_args

from schemas import Restaurant, Weekday

DEFAULT_DATA_PATH = Path(__file__).resolve().parents[1] / "data" / "restaurants.json"
PRODUCT_RULES_PATH = DEFAULT_DATA_PATH.with_name("product_restaurant_details.json")


class RestaurantRepository(Protocol):
    def list_restaurants(self) -> list[Restaurant]:
        """Return restaurants without exposing their storage format."""
        ...


class JsonRestaurantRepository:
    def __init__(
        self, data_path: Path = DEFAULT_DATA_PATH, *, product_details_path: Path | None = None,
    ) -> None:
        self._data_path = data_path
        self._product_details_path = product_details_path

    def list_restaurants(self) -> list[Restaurant]:
        with self._data_path.open(encoding="utf-8") as data_file:
            records = json.load(data_file)
        details = {}
        if self._product_details_path is not None:
            with self._product_details_path.open(encoding="utf-8") as source:
                details = json.load(source)
            if details.keys() - {record["id"] for record in records}:
                raise ValueError("product fixture references an unknown restaurant")
            allowed = {"meal_periods", "dietary_tags", "opening_hours"}
            if any(fields.keys() - allowed for fields in details.values()):
                raise ValueError("product fixture can only extend product fields")
        return [
            Restaurant.model_validate(record | details.get(record["id"], {}))
            for record in records
        ]


REAL_DATA_PATH = DEFAULT_DATA_PATH.with_name("restaurants_real.json")
REAL_CATALOG_SIZE = 120
REAL_FORMAT_VERSION = 1
REAL_DATASET_VERSION = "2026-12-07-price-round"
EXPANDED_DATASET_VERSION = "2026-12-08-osm-expanded"
EXCLUDED_RESTAURANTS_PATH = DEFAULT_DATA_PATH.with_name("excluded_restaurants.json")


def excluded_restaurant_ids(path: Path | None = None) -> frozenset[str]:
    """IDs removed from the product. The list is required so packaging cannot drop it silently."""
    path = EXCLUDED_RESTAURANTS_PATH if path is None else path
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        ids = [item["id"] for item in payload["restaurants"]]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ValueError(f"Cannot read the restaurant exclusion list {path}: {error}") from error
    if not all(isinstance(item, str) for item in ids) or len(set(ids)) != len(ids):
        raise ValueError(f"Invalid restaurant exclusion list {path}")
    return frozenset(ids)


class RealRestaurantRepository:
    """Load the generated real catalog once and return detached restaurants."""

    def __init__(self, data_path: Path | None = None) -> None:
        path = REAL_DATA_PATH if data_path is None else data_path
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if (
                not isinstance(payload, dict)
                or payload.get("format_version") != REAL_FORMAT_VERSION
                or payload.get("dataset_version") not in {REAL_DATASET_VERSION, EXPANDED_DATASET_VERSION}
            ):
                raise ValueError("unsupported real catalog version")
            records = payload.get("restaurants")
            legacy = payload["dataset_version"] == REAL_DATASET_VERSION
            if not isinstance(records, list) or not records:
                raise ValueError("expected a non-empty restaurant array")
            if legacy and len(records) != REAL_CATALOG_SIZE:
                raise ValueError(f"expected {REAL_CATALOG_SIZE} restaurants in the historical catalog")
            restaurants = [Restaurant.model_validate(record, strict=True) for record in records]
            ids = {restaurant.id for restaurant in restaurants}
            if len(ids) != len(restaurants) or any(
                not re.fullmatch(r"osm:(node|way|relation):[1-9][0-9]*", restaurant_id)
                for restaurant_id in ids
            ):
                raise ValueError("real restaurants require distinct OSM IDs")
            for restaurant in restaurants:
                details = restaurant.real_data
                if details is None or restaurant.is_open is not None or not restaurant.name.strip():
                    raise ValueError(f"{restaurant.id}: incomplete real catalog record")
                if (
                    (legacy and (not restaurant.cuisines or not restaurant.meal_periods))
                    or (not legacy and restaurant.meal_periods is None)
                    or (restaurant.opening_hours is not None
                        and set(restaurant.opening_hours) != set(get_args(Weekday)))
                ):
                    raise ValueError(f"{restaurant.id}: invalid real catalog classifications or hours")
                if details.price_status == "estimated":
                    if restaurant.price_band is None and (
                        restaurant.price_min is None or restaurant.price_max is None
                    ):
                        raise ValueError(f"{restaurant.id}: estimated price requires a band or both bounds")
                elif (
                    restaurant.price_min is not None or restaurant.price_max is not None
                    or restaurant.price_band is not None or details.price_source
                ):
                    raise ValueError(f"{restaurant.id}: unknown price must remain null")
        except (OSError, ValueError) as error:
            raise ValueError(
                f"Cannot load real restaurant catalog {path}. "
                f"Run python -m scripts.build_real_restaurants. {error}"
            ) from error
        # Excluded restaurants never reach the product, even if a regenerated catalog restores them.
        # The frozen 120-row historical dataset stays intact so its experiments remain reproducible.
        excluded = frozenset() if legacy else excluded_restaurant_ids()
        self._restaurants = tuple(restaurant for restaurant in restaurants if restaurant.id not in excluded)

    def list_restaurants(self) -> list[Restaurant]:
        return [restaurant.model_copy(deep=True) for restaurant in self._restaurants]
