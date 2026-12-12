"""Shared helpers for the AC demonstration scripts.

Every script uses its own PostgreSQL schema and Redis prefix, so the checks can
run against a shared test instance without touching other data.
"""
from __future__ import annotations

import json
import os
import uuid
from typing import Any

SCHEMA = "trk2608_check_" + uuid.uuid4().hex[:6]
PREFIX = "track:check:" + uuid.uuid4().hex[:6]
os.environ["TRACK_DB_SCHEMA"] = SCHEMA
os.environ["TRACK_REDIS_PREFIX"] = PREFIX

DATABASE_URL = os.environ["DATABASE_URL"]
REDIS_URL = os.environ["REDIS_URL"]

import redis  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from app.config import Settings  # noqa: E402
from app.db import Base  # noqa: E402
from app.main import create_app  # noqa: E402
from app.track import models  # noqa: E402,F401

DICT_KEY = PREFIX + ":dict:events"

PAGE_VIEW_SCHEMA = {
    "type": "object",
    "properties": {"url": {"type": "string"}, "amount": {"type": "integer"}},
    "required": ["url"],
    "additionalProperties": False,
}

SIGNUP_SCHEMA = {
    "type": "object",
    "properties": {
        "phone": {"type": "string"},
        "email": {"type": "string"},
        "id_card": {"type": "string"},
        "contact": {
            "type": "object",
            "properties": {"phone": {"type": "string"}, "email": {"type": "string"}},
            "additionalProperties": False,
        },
    },
    "required": [],
    "additionalProperties": False,
}

DEFAULT_EVENTS = {
    "page_view": {"status": "active", "schema": PAGE_VIEW_SCHEMA},
    "member_signup": {"status": "active", "schema": SIGNUP_SCHEMA},
    "legacy_click": {"status": "deprecated", "schema": PAGE_VIEW_SCHEMA},
    "disabled_event": {"status": "disabled", "schema": PAGE_VIEW_SCHEMA},
}


def setup() -> tuple[Any, "redis.Redis"]:
    engine = create_engine(DATABASE_URL, future=True)
    with engine.begin() as connection:
        connection.execute(text('CREATE SCHEMA IF NOT EXISTS "' + SCHEMA + '"'))
    Base.metadata.create_all(engine)
    client = redis.Redis.from_url(REDIS_URL, decode_responses=True)
    client.delete(DICT_KEY)
    client.hset(DICT_KEY, mapping=encode_events(DEFAULT_EVENTS))
    return engine, client


def encode_events(events: dict[str, dict[str, Any]]) -> dict[str, str]:
    payload = {name: json.dumps(body) for name, body in events.items()}
    payload["__updated_at"] = "check-run"
    return payload


def add_event(client: "redis.Redis", name: str, schema: dict[str, Any] | None = None) -> None:
    payload = {"status": "active", "schema": schema or PAGE_VIEW_SCHEMA}
    client.hset(DICT_KEY, name, json.dumps(payload))
    client.hset(DICT_KEY, "__updated_at", "check-run-updated")


def make_app(engine: Any, **overrides: Any):
    values: dict[str, Any] = {
        "redis_url": REDIS_URL,
        "database_url": DATABASE_URL,
        "db_schema": SCHEMA,
        "key_prefix": PREFIX,
        "dict_refresh_s": 300.0,
        "anon_limit": 300,
        "ip_limit": 3000,
        "window_s": 60,
        "app_env": "check",
        "trust_forwarded": True,
        "dict_pubsub": False,
    }
    values.update(overrides)
    return create_app(Settings(**values))


def post(client: TestClient, event: str, props: dict[str, Any] | None = None, anon_id: str = "demo-anon", ip: str = "203.0.113.10"):
    body: dict[str, Any] = {"event": event, "props": props or {}, "anon_id": anon_id}
    return client.post("/api/v1/track/collect", json=body, headers={"X-Forwarded-For": ip})


def query(engine: Any, sql: str) -> list[dict[str, Any]]:
    with engine.begin() as connection:
        result = connection.execute(text(sql))
        return [dict(row._mapping) for row in result]


def teardown(engine: Any, client: "redis.Redis") -> None:
    with engine.begin() as connection:
        connection.execute(text('DROP SCHEMA IF EXISTS "' + SCHEMA + '" CASCADE'))
    for key in list(client.scan_iter(PREFIX + ":*", count=1000)):
        client.delete(key)
    client.close()
    engine.dispose()
