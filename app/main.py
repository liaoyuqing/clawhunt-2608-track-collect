"""FastAPI application factory for the tracking collector."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from typing import AsyncIterator

import redis
from fastapi import FastAPI

from app.config import Settings
from app.track.collect import router as track_router
from app.track.dict_cache import EventDictCache
from app.track.ratelimit import RateLimiter

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger(__name__)


async def _refresh_loop(app: FastAPI) -> None:
    settings: Settings = app.state.settings
    interval = max(0.5, float(settings.dict_refresh_s))
    while True:
        await asyncio.sleep(interval)
        await asyncio.to_thread(app.state.dict_cache.load, True)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    redis_client = redis.Redis.from_url(settings.redis_url, decode_responses=True)
    cache = EventDictCache(redis_client, settings.dict_key, settings.dict_refresh_s)
    limiter = RateLimiter(
        redis_client,
        key_prefix=settings.key_prefix,
        anon_limit=settings.anon_limit,
        ip_limit=settings.ip_limit,
        window_s=settings.window_s,
        clock=settings.clock,
    )

    listener = None
    if settings.dict_pubsub:
        from app.track.pubsub import DictChangeListener

        listener = DictChangeListener(settings.redis_url, settings.dict_channel, cache)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await asyncio.to_thread(cache.load, True)
        refresh_task = asyncio.create_task(_refresh_loop(app))
        if listener is not None:
            listener.start()
        logger.info(
            "track collector started: dict_refresh_s=%s anon_limit=%s ip_limit=%s window_s=%s",
            settings.dict_refresh_s,
            settings.anon_limit,
            settings.ip_limit,
            settings.window_s,
        )
        try:
            yield
        finally:
            refresh_task.cancel()
            with suppress(asyncio.CancelledError):
                await refresh_task
            if listener is not None:
                listener.stop()
            redis_client.close()

    app = FastAPI(title="Track Collect API", version="1.0.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.redis = redis_client
    app.state.dict_cache = cache
    app.state.rate_limiter = limiter
    app.include_router(track_router)

    if settings.app_env != "prod":
        @app.post("/api/v1/track/dict/reload")
        def reload_dictionary() -> dict:
            changed = cache.load(force=True)
            return {
                "reloaded": changed,
                "version": cache.version,
                "events": len(cache.snapshot),
            }

    @app.get("/healthz")
    def healthz() -> dict:
        return {
            "status": "ok",
            "dict_events": len(cache.snapshot),
            "dict_version": cache.version,
        }

    return app


app = create_app()
