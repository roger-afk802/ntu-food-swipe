"""On-demand Places API (New), with an atomic attempt ledger and no content cache."""

from contextlib import closing
import os
from pathlib import Path
import re
import sqlite3
from time import time
from typing import Literal

import httpx2 as httpx
from pydantic import BaseModel, Field, HttpUrl, ValidationError

FREE_ENTERPRISE_CAP = 1_000
# Conservative rolling limits include a fall-back DST day and any calendar month.
DAILY_WINDOW = 25 * 60 * 60
MONTHLY_WINDOW = 32 * 24 * 60 * 60
PLACE_ID = re.compile(r"[A-Za-z0-9_-]{1,512}")
DETAILS_MASK = ",".join((
    "id", "businessStatus", "currentOpeningHours.openNow",
    "currentOpeningHours.weekdayDescriptions", "priceRange", "rating", "attributions",
))


class Attribution(BaseModel):
    provider: str
    providerUri: HttpUrl | None = None


class Money(BaseModel):
    currencyCode: str
    units: str = Field(pattern=r"^(0|[1-9][0-9]{0,8})$")
    nanos: int = Field(default=0, ge=0, lt=1_000_000_000)


class PriceRange(BaseModel):
    startPrice: Money | None = None
    endPrice: Money | None = None


class CurrentHours(BaseModel):
    openNow: bool | None = None
    weekdayDescriptions: list[str] = Field(default_factory=list)


class PlaceDetails(BaseModel):
    businessStatus: Literal["OPERATIONAL", "CLOSED_TEMPORARILY", "CLOSED_PERMANENTLY",
                            "FUTURE_OPENING", "BUSINESS_STATUS_UNSPECIFIED"] | None = None
    currentOpeningHours: CurrentHours | None = None
    priceRange: PriceRange | None = None
    rating: float | None = Field(default=None, ge=1, le=5)
    attributions: list[Attribution] = Field(default_factory=list)


class LivePlaceResponse(BaseModel):
    status: Literal["available", "unlinked", "unavailable", "quota_exhausted", "needs_review"]
    details: PlaceDetails | None = None


class AttemptLedger:
    """Share this existing, persistent SQLite file across all workers of the service."""

    def __init__(self, path: Path, daily: int, monthly: int):
        if not 0 < daily <= monthly <= FREE_ENTERPRISE_CAP:
            raise ValueError("invalid Places Enterprise allowance")
        self.path = path.resolve()
        self.daily = daily
        self.monthly = monthly

    def reserve(self, now: int) -> bool:
        # mode=rw prevents a missing mount or deleted file from silently resetting quotas.
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=2)) as db:
            with db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("DELETE FROM attempts WHERE timestamp <= ?", (now - MONTHLY_WINDOW,))
                daily, monthly = db.execute(
                    "SELECT COUNT(CASE WHEN timestamp > ? THEN 1 END), COUNT(*) FROM attempts",
                    (now - DAILY_WINDOW,),
                ).fetchone()
                if daily >= self.daily or monthly >= self.monthly:
                    return False
                db.execute("INSERT INTO attempts(timestamp) VALUES (?)", (now,))
                return True


def initialize_ledger(path: Path):
    """Explicit one-time provisioning; never reset an existing ledger."""
    with path.open("xb"):
        pass
    path.chmod(0o600)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE attempts (timestamp INTEGER NOT NULL)")


class GooglePlaces:
    def __init__(self, api_key: str, ledger: AttemptLedger, *, get=httpx.get, clock=time):
        self._api_key = api_key
        self.ledger = ledger
        self._get = get
        self._clock = clock

    @classmethod
    def from_env(cls):
        if os.getenv("GOOGLE_PLACES_ENABLED") != "1":
            return None
        key = os.getenv("GOOGLE_PLACES_API_KEY", "").strip()
        path = os.getenv("GOOGLE_PLACES_QUOTA_PATH")
        if not key or not path or not Path(path).is_absolute():
            return None
        try:
            limits = AttemptLedger(Path(path), int(os.getenv("GOOGLE_PLACES_DAILY_LIMIT", "20")),
                                   int(os.getenv("GOOGLE_PLACES_MONTHLY_LIMIT", "600")))
        except (ValueError, OSError, RuntimeError):
            return None
        return cls(key, limits)

    def details(self, place_id: str) -> LivePlaceResponse:
        if not PLACE_ID.fullmatch(place_id):
            return LivePlaceResponse(status="needs_review")
        try:
            if not self.ledger.reserve(int(self._clock())):
                return LivePlaceResponse(status="quota_exhausted")
        except sqlite3.Error:
            return LivePlaceResponse(status="unavailable")
        try:
            response = self._get(
                f"https://places.googleapis.com/v1/places/{place_id}",
                params={"languageCode": "zh-TW", "regionCode": "TW"},
                headers={"X-Goog-Api-Key": self._api_key, "X-Goog-FieldMask": DETAILS_MASK},
                timeout=4, follow_redirects=False, trust_env=False,
            )
            if response.status_code in (400, 404):
                return LivePlaceResponse(status="needs_review")
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict) or data.get("id") != place_id:
                return LivePlaceResponse(status="needs_review")
            return LivePlaceResponse(status="available", details=PlaceDetails.model_validate(data))
        except (httpx.HTTPError, ValidationError, ValueError):
            # Never expose upstream error bodies, credentials, or partial Google responses.
            return LivePlaceResponse(status="unavailable")
