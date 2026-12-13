from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, Field, StringConstraints, model_validator

from services.distance import DistanceMethod


class HealthResponse(BaseModel):
    status: str


MealPeriod = Literal["breakfast", "lunch", "dinner", "late_night"]
DietaryTag = Literal["vegetarian", "vegan", "no_beef", "no_pork"]
Weekday = Literal["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
ClockTime = Annotated[str, Field(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")]
ClosingTime = Annotated[str, Field(pattern=r"^(?:(?:[01][0-9]|2[0-3]):[0-5][0-9]|24:00)$")]


class OpeningInterval(BaseModel):
    start: ClockTime
    end: ClosingTime

    @model_validator(mode="after")
    def validate_duration(self) -> OpeningInterval:
        if self.start == self.end:
            raise ValueError("use 00:00 to 24:00 for all-day opening")
        return self


class RestaurantCollection(BaseModel):
    id: str
    user_id: str
    name: str
    restaurant_ids: list[str]


class RealRestaurantDetails(BaseModel):
    price_status: Literal["estimated", "unknown"]
    price_source: Literal["official_menu", "delivery_menu", "brand_reference", "other"] | None = None
    meal_periods_status: Literal["inferred"]
    attribution: Literal["© OpenStreetMap contributors"] = "© OpenStreetMap contributors"
    attribution_url: Literal["https://www.openstreetmap.org/copyright"] = (
        "https://www.openstreetmap.org/copyright"
    )


NavigationText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class NavigationDestination(BaseModel):
    branch_name: NavigationText | None = None
    address: NavigationText | None = None
    verified_google_place_id: NavigationText | None = None

    @model_validator(mode="after")
    def validate_destination(self) -> NavigationDestination:
        if (self.branch_name is None) != (self.address is None):
            raise ValueError("navigation requires both branch name and address")
        if self.branch_name is None and self.verified_google_place_id is None:
            raise ValueError("navigation requires a verified destination")
        return self


PriceBand = Literal["up_to_100", "100_to_150", "150_to_200", "200_to_300", "300_to_500", "500_plus"]


class Restaurant(BaseModel):
    id: str
    name: str
    cuisines: list[str]
    price_min: int | None = Field(default=None, ge=0)
    price_max: int | None = Field(default=None, ge=0)
    price_band: PriceBand | None = None
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    is_open: bool | None = None
    meal_periods: list[MealPeriod] | None = None
    dietary_tags: list[DietaryTag] | None = None
    opening_hours: dict[Weekday, list[OpeningInterval]] | None = None
    address: str | None = None
    image_url: str | None = None
    google_place_id: str | None = None
    real_data: RealRestaurantDetails | None = None
    navigation: NavigationDestination | None = None

    @model_validator(mode="after")
    def validate_price_range(self) -> Restaurant:
        if self.price_band is not None and (self.price_min is not None or self.price_max is not None):
            raise ValueError("price_band and numeric prices are mutually exclusive")
        if (
            self.price_min is not None
            and self.price_max is not None
            and self.price_min > self.price_max
        ):
            raise ValueError("price_min must not exceed price_max")
        return self


class UserPreferences(BaseModel):
    user_id: str
    preferred_cuisines: list[str]
    preferred_budget: int | None = Field(default=None, gt=0)


class SwipeRecord(BaseModel):
    restaurant_id: str
    direction: Literal["left", "right"]
    timestamp: AwareDatetime


class RatingRecord(BaseModel):
    restaurant_id: str
    rating: int = Field(ge=1, le=5)
    timestamp: AwareDatetime


class MealRecord(BaseModel):
    restaurant_id: str
    timestamp: AwareDatetime


class UserHistory(BaseModel):
    user_id: str
    swipes: list[SwipeRecord] = Field(default_factory=list)
    ratings: list[RatingRecord] = Field(default_factory=list)
    meals: list[MealRecord] = Field(default_factory=list)


class RecommendationRequest(BaseModel):
    max_budget: int = Field(gt=0)
    max_walking_minutes: float = Field(gt=0)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)

    meal_period: MealPeriod | None = None
    dietary_requirements: list[DietaryTag] = Field(default_factory=list)
    collection_id: str | None = None


class FilteredRestaurant(BaseModel):
    restaurant: Restaurant
    distance_meters: float = Field(ge=0)
    walking_minutes: float = Field(ge=0)
    distance_method: DistanceMethod = "haversine"
    open_now: bool | None = None
    open_at_arrival: bool | None = None
    arrival_at: AwareDatetime | None = None
    warnings: list[str] = Field(default_factory=list)


class ScoreBreakdown(BaseModel):
    preference_score: float
    swipe_score: float
    rating_score: float
    recent_meal_score: float
    total_score: float


class ScoredRestaurant(BaseModel):
    restaurant: Restaurant
    distance_meters: float = Field(ge=0)
    walking_minutes: float = Field(ge=0)
    distance_method: DistanceMethod = "haversine"
    open_now: bool | None = None
    open_at_arrival: bool | None = None
    arrival_at: AwareDatetime | None = None
    warnings: list[str] = Field(default_factory=list)
    score: float
    score_breakdown: ScoreBreakdown
    reasons: list[str]


class RecommendedRestaurant(ScoredRestaurant):
    is_exploration: bool


class RecommendationDiagnostics(BaseModel):
    remaining: dict[str, int] = Field(default_factory=dict)
    exclusions: dict[str, int] = Field(default_factory=dict)
    details: dict[str, int] = Field(default_factory=dict)


class RecommendationResponse(BaseModel):
    restaurants: list[RecommendedRestaurant]
    eligible_count: int | None = Field(default=None, ge=0)
    diagnostics: RecommendationDiagnostics | None = None
