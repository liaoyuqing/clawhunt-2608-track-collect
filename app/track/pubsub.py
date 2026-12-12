"""Redis pub/sub listener that invalidates the dictionary snapshot on change."""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

import redis

logger = logging.getLogger(__name__)


class DictChangeListener:
    """Listen on the dictionary change channel and drop the cached snapshot.

    The periodic refresh stays as a fallback for a lost message; this listener
    only makes the change visible immediately.
    """

    def __init__(self, redis_url: str, channel: str, cache: Any) -> None:
        self._redis_url = redis_url
        self._channel = channel
        self._cache = cache
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._pubsub: Any = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="track-dict-pubsub", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        pubsub = self._pubsub
        if pubsub is not None:
            try:
                pubsub.close()
            except Exception:  # pragma: no cover - best effort shutdown
                pass
        if self._thread is not None:
            self._thread.join(timeout=3)

    def _run(self) -> None:
        client = redis.Redis.from_url(self._redis_url, decode_responses=True)
        pubsub = client.pubsub(ignore_subscribe_messages=True)
        self._pubsub = pubsub
        try:
            pubsub.subscribe(self._channel)
            while not self._stop.is_set():
                try:
                    message = pubsub.get_message(timeout=1.0)
                except Exception as exc:  # reconnect after a broken connection
                    logger.warning("dictionary pub/sub read failed: %s", exc)
                    time.sleep(1.0)
                    continue
                if message and message.get("type") == "message":
                    self._cache.invalidate()
                    logger.info("event dictionary invalidated by pub/sub message")
        finally:
            try:
                pubsub.close()
            except Exception:
                pass
            client.close()
