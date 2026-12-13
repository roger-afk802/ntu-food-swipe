"""HTTP input contracts, separate from domain models used by the CLI."""

from typing import Annotated, Literal

from pydantic import (
    AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator,
)

from schemas import (
    DietaryTag, RecommendationRequest, SwipeRecord, UserPreferences,
)

Identifier = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_.:-]+$")]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
RestaurantIDs = Annotated[list[Identifier], Field(max_length=100)]
Budget = Annotated[int, Field(gt=0)]
ExposureRound = Annotated[int, Field(strict=True, ge=1, le=1_000_000)]
ExposureCount = Annotated[int, Field(strict=True, ge=0, le=1_000_000)]


class APIInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PreferenceInput(APIInput):
    model_config = ConfigDict(json_schema_extra={"examples": [
        {"preferred_cuisines": ["taiwanese"], "preferred_budget": 200}
    ]})
    preferred_cuisines: list[Label] = Field(max_length=30)
    preferred_budget: Budget | None = None


class CurrentUserResponse(BaseModel):
    user_id: str
    preferences: UserPreferences
    swipe_count: int
    visit_count: int
    review_count: int
    restaurant_data_source: Literal["mock", "real"] = "mock"


class RecommendationInput(RecommendationRequest, APIInput):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "max_budget": 200, "max_walking_minutes": 15,
        "latitude": 25.017, "longitude": 121.539,
        "meal_period": "late_night", "dietary_requirements": ["no_beef"],
    }]})
    max_walking_minutes: float = Field(gt=0, allow_inf_nan=False)
    dietary_requirements: list[DietaryTag] = Field(default_factory=list, max_length=4)
    collection_id: Identifier | None = None
    session_exposure_counts: dict[Identifier, ExposureCount] = Field(default_factory=dict, max_length=1024)
    session_last_exposure_rounds: dict[Identifier, ExposureRound] = Field(default_factory=dict, max_length=1024)


class SwipeInput(APIInput):
    model_config = ConfigDict(json_schema_extra={"examples": [
        {"event_id": "swipe-001", "restaurant_id": "restaurant-005", "direction": "right"}
    ]})
    event_id: Identifier
    restaurant_id: Identifier
    direction: Literal["left", "right"]


class SwipeEvent(SwipeRecord):
    event_id: Identifier


class VisitInput(APIInput):
    model_config = ConfigDict(json_schema_extra={"examples": [
        {"event_id": "visit-001", "restaurant_id": "restaurant-005"}
    ]})
    event_id: Identifier
    restaurant_id: Identifier


class SelectedVisit(VisitInput):
    visit_id: Identifier
    timestamp: AwareDatetime
    status: Literal["selected"] = "selected"


class ReviewInput(APIInput):
    model_config = ConfigDict(json_schema_extra={"examples": [
        {"visit_id": "a1b2c3", "rating": 5, "comment": "好吃"}
    ]})
    visit_id: Identifier
    rating: int = Field(ge=1, le=5, strict=True)
    comment: str | None = Field(default=None, max_length=1000)


class VisitReview(ReviewInput):
    restaurant_id: Identifier
    timestamp: AwareDatetime


class CollectionInput(APIInput):
    model_config = ConfigDict(json_schema_extra={"examples": [
        {"name": "我的口袋名單", "restaurant_ids": ["restaurant-005"]}
    ]})
    name: Label
    restaurant_ids: RestaurantIDs

    @field_validator("restaurant_ids")
    @classmethod
    def unique_restaurants(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("restaurant_ids must be unique")
        return value


class CollectionPatch(CollectionInput):
    model_config = ConfigDict(json_schema_extra={"examples": [{"name": "晚餐候選"}]})
    name: Label | None = None
    restaurant_ids: RestaurantIDs | None = None

    @model_validator(mode="after")
    def validate_patch(self):
        if not self.model_fields_set or any(
            getattr(self, field) is None for field in self.model_fields_set
        ):
            raise ValueError("provide at least one non-null field")
        return self

    @field_validator("restaurant_ids")
    @classmethod
    def unique_restaurants(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else super().unique_restaurants(value)


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail
