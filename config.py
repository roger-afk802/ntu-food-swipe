"""Process configuration for the HTTP application."""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from services.distance import DistanceMethod
from services.selection import MAJOR_CHAIN_LIMIT, MAJOR_CHAIN_PENALTY


@dataclass(frozen=True)
class Settings:
    environment: str = "production"
    enable_dev_auth: bool = False
    distance_method: DistanceMethod = "haversine"
    walking_network_path: Path | None = None
    cors_origins: tuple[str, ...] = ()
    restaurant_data_source: Literal["mock", "real"] = "mock"
    real_catalog_path: Path | None = None
    major_chain_penalty: int = MAJOR_CHAIN_PENALTY
    major_chain_limit: int = MAJOR_CHAIN_LIMIT
    repository_backend: Literal["memory", "supabase", "hybrid"] = "memory"
    supabase_url: str = ""
    supabase_publishable_key: str = field(default="", repr=False)

    def __post_init__(self):
        if self.environment not in {"development", "production"}:
            raise ValueError("APP_ENV must be development or production")
        if self.distance_method not in {"haversine", "walking_network"}:
            raise ValueError("unsupported DISTANCE_METHOD")
        if self.restaurant_data_source not in {"mock", "real"}:
            raise ValueError("RESTAURANT_DATA_SOURCE must be mock or real")
        if self.repository_backend not in {"memory", "supabase", "hybrid"}:
            raise ValueError("invalid REPOSITORY_BACKEND")
        if self.uses_supabase:
            target = urlsplit(self.supabase_url)
            if (target.scheme != "https" or not target.hostname or target.username is not None
                    or target.password is not None or target.path not in {"", "/"}
                    or target.query or target.fragment):
                raise ValueError("SUPABASE_URL requires an HTTPS project origin")
            if not self.supabase_publishable_key.startswith("sb_publishable_"):
                raise ValueError("SUPABASE_PUBLISHABLE_KEY must be a publishable API key")
            if self.enable_dev_auth:
                raise ValueError("Dev Auth cannot be enabled in Supabase mode")
        if self.repository_backend == "hybrid":
            if self.real_catalog_path is None:
                raise ValueError("Hybrid mode requires REAL_CATALOG_PATH")
            if self.distance_method != "walking_network" or self.walking_network_path is None:
                raise ValueError("Hybrid mode requires the approved WALKING_NETWORK_PATH and walking_network")
        if self.major_chain_penalty < 0 or self.major_chain_limit < 0:
            raise ValueError("major chain settings must be nonnegative")
        for origin in self.cors_origins:
            parsed = urlsplit(origin)
            if (parsed.scheme not in {"https", "http"} or not parsed.hostname
                    or parsed.username is not None or parsed.password is not None
                    or parsed.path or parsed.query or parsed.fragment or "*" in origin):
                raise ValueError("CORS_ORIGINS requires explicit HTTP(S) origins")

    @property
    def uses_supabase(self) -> bool:
        return self.repository_backend in {"supabase", "hybrid"}

    @classmethod
    def from_env(cls):
        path = os.getenv("WALKING_NETWORK_PATH")
        catalog = os.getenv("REAL_CATALOG_PATH")
        return cls(
            repository_backend=os.getenv("REPOSITORY_BACKEND", "memory"),
            supabase_url=os.getenv("SUPABASE_URL", ""),
            supabase_publishable_key=os.getenv("SUPABASE_PUBLISHABLE_KEY", ""),
            environment=os.getenv("APP_ENV", "production"),
            enable_dev_auth=os.getenv("ENABLE_DEV_AUTH") == "1",
            distance_method=os.getenv("DISTANCE_METHOD", "haversine"),
            walking_network_path=Path(path) if path else None,
            restaurant_data_source=os.getenv("RESTAURANT_DATA_SOURCE", "mock"),
            real_catalog_path=Path(catalog) if catalog else None,
            major_chain_penalty=int(os.getenv("MAJOR_CHAIN_PENALTY", str(MAJOR_CHAIN_PENALTY))),
            major_chain_limit=int(os.getenv("MAJOR_CHAIN_LIMIT", str(MAJOR_CHAIN_LIMIT))),
            cors_origins=tuple(item.strip() for item in os.getenv("CORS_ORIGINS", "").split(",")
                               if item.strip()),
        )
