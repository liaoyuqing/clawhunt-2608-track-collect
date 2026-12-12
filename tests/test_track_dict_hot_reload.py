"""AC4: dictionary hot reload without restarting the service."""
from __future__ import annotations

import threading
import time

import redis
from fastapi.testclient import TestClient

from tests.conftest import REDIS_PREFIX, add_dictionary_event, post_event

CHANNEL = REDIS_PREFIX + ":dict:changed"


def _wait_for_subscriber(redis_client: redis.Redis, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        channels = redis_client.pubsub_numsub(CHANNEL)
        if channels and channels[0][1] >= 1:
            return True
        time.sleep(0.05)
    return False


def test_new_event_accepted_within_window(make_app, redis_client) -> None:
    application = make_app(dict_refresh_s=1.0)
    with TestClient(application) as client:
        before = post_event(client, "checkout_started", {"url": "/cart"}, anon_id="hot-anon")
        assert before.status_code == 400
        assert before.json()["error"] == "unknown_event"

        add_dictionary_event(redis_client, "checkout_started")
        started = time.monotonic()
        accepted = None
        while time.monotonic() - started < 5.0:
            response = post_event(client, "checkout_started", {"url": "/cart"}, anon_id="hot-anon")
            if response.status_code == 200:
                accepted = response
                break
            time.sleep(0.2)
        elapsed = time.monotonic() - started

    assert accepted is not None, "the new event must be accepted without a restart"
    assert elapsed < 5.0, "the dictionary refresh took " + str(round(elapsed, 2)) + "s"
    assert accepted.json()["event"] == "checkout_started"


def test_pubsub_invalidates_immediately(make_app, redis_client) -> None:
    application = make_app(dict_refresh_s=300.0, dict_pubsub=True)
    with TestClient(application) as client:
        assert _wait_for_subscriber(redis_client), "the pub/sub listener did not subscribe"
        assert post_event(client, "pubsub_event", {"url": "/p"}).status_code == 400
        add_dictionary_event(redis_client, "pubsub_event")
        redis_client.publish(CHANNEL, "changed")

        started = time.monotonic()
        accepted = None
        while time.monotonic() - started < 3.0:
            response = post_event(client, "pubsub_event", {"url": "/p"}, anon_id="pub-anon")
            if response.status_code == 200:
                accepted = response
                break
            time.sleep(0.05)
        elapsed = time.monotonic() - started

    assert accepted is not None, "pub/sub invalidation should expose the change immediately"
    assert elapsed < 3.0


def test_refresh_does_not_error_inflight(make_app) -> None:
    application = make_app(dict_refresh_s=0.5)
    with TestClient(application) as client:
        stop = threading.Event()

        def refresher() -> None:
            while not stop.is_set():
                application.state.dict_cache.load(force=True)
                time.sleep(0.01)

        thread = threading.Thread(target=refresher)
        thread.start()
        try:
            statuses = [
                post_event(client, "page_view", {"url": "/inflight"}, anon_id="inflight-anon").status_code
                for _ in range(20)
            ]
        finally:
            stop.set()
            thread.join()
    assert statuses == [200] * 20


def test_snapshot_swap_is_atomic(make_app) -> None:
    application = make_app(dict_refresh_s=0.2)
    with TestClient(application) as client:
        stop = threading.Event()

        def refresher() -> None:
            while not stop.is_set():
                application.state.dict_cache.load(force=True)

        threads = [threading.Thread(target=refresher) for _ in range(3)]
        for thread in threads:
            thread.start()
        try:
            statuses = [
                post_event(client, "page_view", {"url": "/atomic"}, anon_id="atomic-anon").status_code
                for _ in range(20)
            ]
        finally:
            stop.set()
            for thread in threads:
                thread.join()
    assert statuses == [200] * 20


def test_redis_down_uses_local_snapshot(make_app, monkeypatch, caplog) -> None:
    application = make_app(dict_refresh_s=0.01)
    with TestClient(application) as client:
        cache = application.state.dict_cache

        def boom(*args, **kwargs):
            raise redis.ConnectionError("simulated cache outage")

        monkeypatch.setattr(cache._redis, "hgetall", boom)
        response = post_event(client, "page_view", {"url": "/degraded"}, anon_id="degraded-anon")
    assert response.status_code == 200, "the previous snapshot must keep serving during an outage"
    assert "serving the previous snapshot" in caplog.text


def test_reload_endpoint_forces_refresh(make_app, redis_client) -> None:
    application = make_app(dict_refresh_s=300.0)
    with TestClient(application) as client:
        add_dictionary_event(redis_client, "reload_event")
        reloaded = client.post("/api/v1/track/dict/reload")
        assert reloaded.status_code == 200
        assert reloaded.json()["reloaded"] is True
        assert post_event(client, "reload_event", {"url": "/r"}).status_code == 200


def test_reload_endpoint_hidden_in_prod(make_app) -> None:
    application = make_app(app_env="prod")
    with TestClient(application) as client:
        assert client.post("/api/v1/track/dict/reload").status_code == 404
