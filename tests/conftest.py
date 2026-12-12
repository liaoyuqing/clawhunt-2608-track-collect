"""Shared fixtures: real PostgreSQL 16 and real Redis 7.2 are required.

The schema name and Redis prefix are unique per test session, so concurrent
runs against the shared test instances never touch each other.
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Iterator

import pytest

SCHEMA = os.getenv("TRACK_DB_SCHEMA") or ("trk2608_" + uuid.uuid4().hex[:8])
os.environ["TRACK_DB_SCHEMA"] = SCHEMA
REDIS_PREFIX = "track:test:" + uuid.uuid4().hex[:8]
os.environ["TRACK_REDIS_PREFIX"] = REDIS_PREFIX

DATABASE_URL = os.getenv("DATABASE_URL", "")
REDIS_URL = os.getenv("REDIS_URL", "")
if not DATABASE_URL or not REDIS_URL:
    pytest.exit("DATABASE_URL and REDIS_URL must point at the real PostgreSQL 16 and Redis 7.2 test instances", returncode=2)

import redis  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from app.db import Base  # noqa: E402
from app.main import create_app  # noqa: E402
from app.config import Settings  # noqa: E402
from app.track import models  # noqa: E402,F401

DEFAULT_SCHEMA_PAGE_VIEW = {
    "type": "object",
    "properties": {"url": {"type": "string"}, "amount": {"type": "integer"}},
    "required": ["url"],
    "additionalProperties": False,
}

DEFAULT_SCHEMA_SIGNUP = {
    "type": "object",
    "properties": {
        "phone": {"type": "string"},
        "email": {"type": "string"},
        "note": {"type": "string"},
        "amount": {"type": "integer"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "contact": {
            "type": "object",
            "properties": {"phone": {"type": "string"}, "email": {"type": "string"}},
            "additionalProperties": False,
        },
    },
    "required": [],
    "additionalProperties": False,
}


def base_dictionary() -> dict[str, dict[str, Any]]:
    return {
        "page_view": {"status": "active", "schema": DEFAULT_SCHEMA_PAGE_VIEW},
        "member_signup": {"status": "active", "schema": DEFAULT_SCHEMA_SIGNUP},
        "legacy_click": {"status": "deprecated", "schema": DEFAULT_SCHEMA_PAGE_VIEW},
        "banned_event": {"status": "disabled", "schema": DEFAULT_SCHEMA_PAGE_VIEW},
    }


def encode_dictionary(events: dict[str, dict[str, Any]], updated_at: str | None = None) -> dict[str, str]:
    payload = {name: json.dumps(body) for name, body in events.items()}
    payload["__updated_at"] = updated_at or datetime.now(timezone.utc).isoformat()
    return payload


def write_dictionary(client: "redis.Redis", events: dict[str, dict[str, Any]], key_suffix: str = "dict:events") -> None:
    key = REDIS_PREFIX + ":" + key_suffix
    client.delete(key)
    client.hset(key, mapping=encode_dictionary(events))


def add_dictionary_event(
    client: "redis.Redis",
    name: str,
    status: str = "active",
    schema: dict[str, Any] | None = None,
    key_suffix: str = "dict:events",
) -> None:
    key = REDIS_PREFIX + ":" + key_suffix
    client.hset(key, name, json.dumps({"status": status, "schema": schema or DEFAULT_SCHEMA_PAGE_VIEW}))
    client.hset(key, "__updated_at", datetime.now(timezone.utc).isoformat())


@pytest.fixture(scope="session")
def db_engine() -> Iterator[Any]:
    engine = create_engine(DATABASE_URL, future=True)
    with engine.begin() as connection:
        connection.execute(text('CREATE SCHEMA IF NOT EXISTS "' + SCHEMA + '"'))
    Base.metadata.create_all(engine)
    yield engine
    with engine.begin() as connection:
        connection.execute(text('DROP SCHEMA IF EXISTS "' + SCHEMA + '" CASCADE'))
    engine.dispose()


@pytest.fixture(scope="session")
def redis_client() -> Iterator["redis.Redis"]:
    client = redis.Redis.from_url(REDIS_URL, decode_responses=True)
    if not client.ping():
        pytest.exit("Redis is not reachable", returncode=2)
    yield client
    for key in list(client.scan_iter(REDIS_PREFIX + ":*", count=1000)):
        client.delete(key)
    client.close()


@pytest.fixture
def reset_state(db_engine: Any, redis_client: "redis.Redis") -> None:
    with db_engine.begin() as connection:
        connection.execute(
            text(
                'TRUNCATE TABLE "' + SCHEMA + '".track_event, "' + SCHEMA + '".track_reject_stats'
            )
        )
    for key in list(redis_client.scan_iter(REDIS_PREFIX + ":*", count=1000)):
        redis_client.delete(key)
    write_dictionary(redis_client, base_dictionary())


@pytest.fixture
def make_app(redis_client: "redis.Redis", reset_state: None):
    def _make(**overrides: Any):
        values: dict[str, Any] = {
            "redis_url": REDIS_URL,
            "database_url": DATABASE_URL,
            "db_schema": SCHEMA,
            "key_prefix": REDIS_PREFIX,
            "dict_refresh_s": 300.0,
            "anon_limit": 300,
            "ip_limit": 3000,
            "window_s": 60,
            "app_env": "test",
            "trust_forwarded": True,
            "dict_pubsub": False,
        }
        values.update(overrides)
        return create_app(Settings(**values))

    return _make


@pytest.fixture
def client(make_app) -> Iterator[TestClient]:
    application = make_app()
    with TestClient(application) as test_client:
        yield test_client


def post_event(
    client: TestClient,
    event: str,
    props: dict[str, Any] | None = None,
    anon_id: str | None = "anon-1",
    contact_id: str | None = None,
    ip: str = "203.0.113.10",
) -> Any:
    body: dict[str, Any] = {"event": event, "props": props or {}}
    if anon_id is not None:
        body["anon_id"] = anon_id
    if contact_id is not None:
        body["contact_id"] = contact_id
    return client.post(
        "/api/v1/track/collect",
        json=body,
        headers={"X-Forwarded-For": ip},
    )


def rows(engine: Any, sql: str, **params: Any) -> list[dict[str, Any]]:
    with engine.begin() as connection:
        result = connection.execute(text(sql), params)
        return [dict(row._mapping) for row in result]


def event_rows(engine: Any) -> list[dict[str, Any]]:
    return rows(engine, 'SELECT event_name, anon_id, props, props_redacted, deprecated FROM "' + SCHEMA + '".track_event')


def stat_rows(engine: Any) -> list[dict[str, Any]]:
    return rows(
        engine,
        'SELECT stat_date, event_name, reason, count FROM "' + SCHEMA + '".track_reject_stats ORDER BY event_name, reason',
    )


@pytest.fixture
def frozen_clock():
    class Clock:
        def __init__(self) -> None:
            self.now = 1_767_225_600.0  # 2026-01-01T00:00:00Z

        def __call__(self) -> float:
            return self.now

        def advance(self, seconds: float) -> None:
            self.now += seconds

    return Clock()
