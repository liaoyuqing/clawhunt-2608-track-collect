"""AC3: token bucket limits, 429 responses and Retry-After."""
from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import REDIS_PREFIX, SCHEMA, event_rows, post_event, rows, stat_rows


def _subject_key(anon_id: str) -> str:
    return REDIS_PREFIX + ":rl:subject:anon:" + anon_id


def _ip_key(ip: str) -> str:
    return REDIS_PREFIX + ":rl:ip:" + ip


def test_exactly_300_passes_and_301st_rejected(make_app, frozen_clock, db_engine) -> None:
    application = make_app(clock=frozen_clock)
    with TestClient(application) as client:
        for index in range(300):
            response = post_event(client, "page_view", {"url": "/hit"}, anon_id="bulk-anon", ip="203.0.113.50")
            assert response.status_code == 200, "request " + str(index + 1) + " must pass"
        rejected = post_event(client, "page_view", {"url": "/hit"}, anon_id="bulk-anon", ip="203.0.113.50")
    assert rejected.status_code == 429
    assert len(event_rows(db_engine)) == 300
    assert stat_rows(db_engine) == []


def test_301st_rejected_with_retry_after(make_app, frozen_clock) -> None:
    application = make_app(clock=frozen_clock, anon_limit=5)
    with TestClient(application) as client:
        for _ in range(5):
            assert post_event(client, "page_view", {"url": "/hit"}, anon_id="retry-anon").status_code == 200
        response = post_event(client, "page_view", {"url": "/hit"}, anon_id="retry-anon")
    assert response.status_code == 429
    raw_header = response.headers["Retry-After"]
    assert raw_header.isdigit()
    retry_after = int(raw_header)
    assert 1 <= retry_after <= 60
    body = response.json()
    assert body["error"] == "rate_limited"
    assert body["limit"] == 5
    assert body["window_s"] == 60
    assert body["retry_after"] == retry_after
    assert body["dimension"] == "anon"


def test_anon_limit_across_ips(make_app, frozen_clock) -> None:
    application = make_app(clock=frozen_clock, anon_limit=2)
    with TestClient(application) as client:
        assert post_event(client, "page_view", {"url": "/a"}, anon_id="shared", ip="203.0.113.10").status_code == 200
        assert post_event(client, "page_view", {"url": "/a"}, anon_id="shared", ip="203.0.113.10").status_code == 200
        response = post_event(client, "page_view", {"url": "/a"}, anon_id="shared", ip="198.51.100.7")
    assert response.status_code == 429
    assert response.json()["dimension"] == "anon"


def test_contact_id_limit(make_app, frozen_clock) -> None:
    application = make_app(clock=frozen_clock, anon_limit=1)
    with TestClient(application) as client:
        first = post_event(client, "page_view", {"url": "/a"}, anon_id=None, contact_id="contact-77", ip="203.0.113.20")
        second = post_event(client, "page_view", {"url": "/a"}, anon_id=None, contact_id="contact-77", ip="203.0.113.20")
    assert first.status_code == 200
    assert second.status_code == 429


def test_retry_after_takes_max(make_app, frozen_clock, redis_client) -> None:
    anon_limit, ip_limit = 1, 20
    anon_id = "max-anon"
    ip = "203.0.113.71"
    application = make_app(clock=frozen_clock, anon_limit=anon_limit, ip_limit=ip_limit)
    with TestClient(application) as client:
        now_ms = int(frozen_clock() * 1000)
        redis_client.hset(_subject_key(anon_id), mapping={"tokens": 0.2, "ts": now_ms})
        redis_client.hset(_ip_key(ip), mapping={"tokens": 0.6, "ts": now_ms})
        response = post_event(client, "page_view", {"url": "/a"}, anon_id=anon_id, ip=ip)

    assert response.status_code == 429
    expected_anon_retry = 48  # 0.8 tokens missing at 1/60 token per second
    assert int(response.headers["Retry-After"]) == expected_anon_retry
    assert response.json()["dimension"] == "both"
    assert response.json()["retry_after"] == expected_anon_retry


def test_bucket_refills_after_window(make_app, frozen_clock) -> None:
    application = make_app(clock=frozen_clock, anon_limit=5)
    with TestClient(application) as client:
        for _ in range(5):
            post_event(client, "page_view", {"url": "/a"}, anon_id="refill-anon")
        assert post_event(client, "page_view", {"url": "/a"}, anon_id="refill-anon").status_code == 429
        frozen_clock.advance(12.0)  # 5 tokens per minute means one token per 12 seconds
        recovered = post_event(client, "page_view", {"url": "/a"}, anon_id="refill-anon")
    assert recovered.status_code == 200


def test_ratelimited_request_not_stored_and_not_counted(make_app, frozen_clock, db_engine) -> None:
    application = make_app(clock=frozen_clock, anon_limit=1)
    with TestClient(application) as client:
        post_event(client, "page_view", {"url": "/a"}, anon_id="count-anon")
        throttled = post_event(client, "page_view", {"url": "/a"}, anon_id="count-anon")
    assert throttled.status_code == 429
    assert len(event_rows(db_engine)) == 1
    assert rows(db_engine, 'SELECT count(*) AS n FROM "' + SCHEMA + '".track_reject_stats')[0]["n"] == 0
