"""Runtime settings, read from environment variables only."""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Callable, Optional


def _env_str(name: str, default: str) -> str:
    value = os.getenv(name)
    return value if value not in (None, "") else default


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw in (None, ""):
        return default
    return float(raw)


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw in (None, ""):
        return default
    return int(raw)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw in (None, ""):
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    """All tunables; values come from the process environment.

    The database URL and Redis URL are read from the environment by the
    application entry point and injected here; nothing is hard coded.
    """

    database_url: str = ""
    redis_url: str = "redis://cache-host:6379/0"
    db_schema: str = "public"
    key_prefix: str = "track"
    dict_refresh_s: float = 300.0
    anon_limit: int = 300
    ip_limit: int = 3000
    window_s: int = 60
    redact_substring: bool = True
    app_env: str = "dev"
    trust_forwarded: bool = False
    dict_pubsub: bool = True
    clock: Optional[Callable[[], float]] = None

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=_env_str("DATABASE_URL", ""),
            redis_url=_env_str("REDIS_URL", "redis://cache-host:6379/0"),
            db_schema=_env_str("TRACK_DB_SCHEMA", "public"),
            key_prefix=_env_str("TRACK_REDIS_PREFIX", "track"),
            dict_refresh_s=_env_float("TRACK_DICT_REFRESH_S", 300.0),
            anon_limit=_env_int("TRACK_ANON_LIMIT", 300),
            ip_limit=_env_int("TRACK_IP_LIMIT", 3000),
            window_s=_env_int("TRACK_WINDOW_S", 60),
            redact_substring=_env_bool("TRACK_REDACT_SUBSTRING", True),
            app_env=_env_str("TRACK_ENV", "dev"),
            trust_forwarded=_env_bool("TRACK_TRUST_FORWARDED", False),
            dict_pubsub=_env_bool("TRACK_DICT_PUBSUB", True),
        )

    @property
    def dict_key(self) -> str:
        return self.key_prefix + ":dict:events"

    @property
    def dict_channel(self) -> str:
        return self.key_prefix + ":dict:changed"
