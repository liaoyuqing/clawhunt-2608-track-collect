"""Event dictionary cache with a five minute refresh and manual invalidation.

The dictionary lives in a Redis hash: field name = event name, field value =
JSON object with status and JSON Schema, plus a reserved __updated_at field.
The process keeps an immutable snapshot; readers never take a lock, and a
refresh builds a new dict and swaps the reference in one assignment.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

logger = logging.getLogger(__name__)

UPDATED_AT_FIELD = "__updated_at"


@dataclass(frozen=True)
class EventDef:
    name: str
    status: str = "active"
    schema: dict[str, Any] = field(default_factory=dict)
    description: str = ""


class EventDictCache:
    def __init__(
        self,
        redis_client: Any,
        key: str,
        refresh_s: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._redis = redis_client
        self._key = key
        self._refresh_s = max(0.0, float(refresh_s))
        self._clock = clock
        self._snapshot: dict[str, EventDef] = {}
        self._version: str | None = None
        self._last_load = 0.0
        self._loaded_once = False
        self._lock = threading.Lock()
        self.refresh_count = 0

    @property
    def version(self) -> str | None:
        return self._version

    @property
    def snapshot(self) -> dict[str, EventDef]:
        return self._snapshot

    def invalidate(self) -> None:
        """Force the next read to reload (used by the Redis pub/sub listener)."""
        self._last_load = 0.0

    def load(self, force: bool = False) -> bool:
        """Reload from Redis when stale. Returns True when the snapshot changed.

        A Redis error is logged once and leaves the previous snapshot in place,
        so collection keeps working while the cache is unreachable.
        """
        now = self._clock()
        if not force and self._loaded_once and (now - self._last_load) < self._refresh_s:
            return False
        if not self._lock.acquire(blocking=False):
            return False
        try:
            raw = self._redis.hgetall(self._key)
            if not raw:
                raise RuntimeError("event dictionary hash is empty")
            snapshot: dict[str, EventDef] = {}
            version: str | None = None
            for raw_key, raw_value in raw.items():
                name = raw_key.decode() if isinstance(raw_key, bytes) else str(raw_key)
                value = raw_value.decode() if isinstance(raw_value, bytes) else str(raw_value)
                if name == UPDATED_AT_FIELD:
                    version = value
                    continue
                payload = json.loads(value)
                snapshot[name] = EventDef(
                    name=name,
                    status=str(payload.get("status", "active")),
                    schema=payload.get("schema") or {},
                    description=str(payload.get("description", "")),
                )
            if not snapshot:
                raise RuntimeError("event dictionary contains no events")
            self._snapshot = snapshot
            self._version = version
            self._last_load = now
            self._loaded_once = True
            self.refresh_count += 1
            return True
        except Exception as exc:  # degraded mode: keep the previous snapshot
            logger.warning("event dictionary refresh failed, serving the previous snapshot: %s", exc)
            self._last_load = now
            self._loaded_once = True
            return False
        finally:
            self._lock.release()

    def get(self, name: str, refresh: bool = True) -> EventDef | None:
        if refresh:
            self.load()
        return self._snapshot.get(name)
