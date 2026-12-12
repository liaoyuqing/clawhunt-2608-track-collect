"""AC1 and AC2: dictionary validation, reject statistics and redaction."""
from __future__ import annotations

from tests.conftest import SCHEMA, event_rows, post_event, rows, stat_rows


def test_unknown_event_rejected_and_counted(client, db_engine) -> None:
    response = post_event(client, "not_in_dictionary", {"url": "/pricing"})
    assert response.status_code == 400
    body = response.json()
    assert body["error"] == "unknown_event"
    assert body["accepted"] is False

    stats = stat_rows(db_engine)
    assert len(stats) == 1
    assert stats[0]["event_name"] == "not_in_dictionary"
    assert stats[0]["reason"] == "unknown_event"
    assert stats[0]["count"] == 1
    assert event_rows(db_engine) == []


def test_reject_stats_aggregates(client, db_engine) -> None:
    for _ in range(3):
        post_event(client, "ghost_event", {"url": "/a"})
    stats = stat_rows(db_engine)
    assert len(stats) == 1, "three rejects of one event must update one row"
    assert stats[0]["count"] == 3
    assert event_rows(db_engine) == []


def test_disabled_event_reason(client, db_engine) -> None:
    response = post_event(client, "banned_event", {"url": "/a"})
    assert response.status_code == 400
    assert response.json()["error"] == "disabled_event"
    stats = stat_rows(db_engine)
    assert [(row["event_name"], row["reason"], row["count"]) for row in stats] == [
        ("banned_event", "disabled_event", 1)
    ]


def test_deprecated_still_accepted(client, db_engine) -> None:
    response = post_event(client, "legacy_click", {"url": "/old"})
    assert response.status_code == 200
    body = response.json()
    assert body["accepted"] is True
    assert body["deprecated"] is True
    stored = event_rows(db_engine)
    assert len(stored) == 1
    assert stored[0]["deprecated"] is True


def test_unknown_prop_dropped(client, db_engine) -> None:
    response = post_event(client, "page_view", {"url": "/pricing", "utm_source": "newsletter"})
    assert response.status_code == 200
    body = response.json()
    assert body["accepted"] is True
    assert body["dropped_fields"] == ["utm_source"]
    stored = event_rows(db_engine)
    assert stored[0]["props"] == {"url": "/pricing"}
    assert stat_rows(db_engine) == []


def test_prop_type_error_drops_event(client, db_engine) -> None:
    response = post_event(client, "page_view", {"url": 12345})
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_prop_type"
    assert event_rows(db_engine) == []
    stats = stat_rows(db_engine)
    assert stats[0]["reason"] == "invalid_prop_type"
    assert stats[0]["count"] == 1


def test_missing_required_prop_rejected(client, db_engine) -> None:
    response = post_event(client, "page_view", {"amount": 100})
    assert response.status_code == 400
    assert response.json()["error"] == "missing_required_prop"
    assert event_rows(db_engine) == []


def test_phone_replaced(client, db_engine) -> None:
    response = post_event(client, "member_signup", {"phone": "13800138000"})
    assert response.status_code == 200
    assert response.json()["redacted"] == {"total": 1, "phone": 1, "id_card": 0, "email": 0}
    stored = event_rows(db_engine)
    assert stored[0]["props"]["phone"] == "{{PHONE}}"
    assert stored[0]["props_redacted"] == 1
    leaked = rows(
        db_engine,
        "SELECT count(*) AS n FROM \"" + SCHEMA + "\".track_event WHERE props::text LIKE '%13800138000%'",
    )
    assert leaked[0]["n"] == 0, "the raw phone number must never reach the database"


def test_nested_redacted(client, db_engine) -> None:
    props = {
        "contact": {"phone": "13800138000", "email": "user@example.invalid"},
        "tags": ["member", "user@example.invalid"],
    }
    response = post_event(client, "member_signup", props)
    assert response.status_code == 200
    assert response.json()["redacted"] == {"total": 3, "phone": 1, "id_card": 0, "email": 2}
    stored = event_rows(db_engine)[0]
    assert stored["props"]["contact"] == {"phone": "{{PHONE}}", "email": "{{EMAIL}}"}
    assert stored["props"]["tags"] == ["member", "{{EMAIL}}"]
    assert stored["props_redacted"] == 3


def test_license_and_email(client, db_engine) -> None:
    props = {"note": "id 110101199001011234 mail user@example.invalid"}
    response = post_event(client, "member_signup", props)
    assert response.status_code == 200
    assert response.json()["redacted"] == {"total": 2, "phone": 0, "id_card": 1, "email": 1}
    stored = event_rows(db_engine)[0]
    assert "110101199001011234" not in stored["props"]["note"]
    assert stored["props"]["note"] == "id {{ID}} mail {{EMAIL}}"


def test_substring_phone_redacted(client, db_engine) -> None:
    response = post_event(client, "member_signup", {"note": "电话13800138000随时联系"})
    assert response.status_code == 200
    stored = event_rows(db_engine)[0]
    assert stored["props"]["note"] == "电话{{PHONE}}随时联系"
    assert stored["props_redacted"] == 1


def test_number_not_false_positive(client, db_engine) -> None:
    response = post_event(client, "member_signup", {"amount": 19900})
    assert response.status_code == 200
    assert response.json()["redacted"]["total"] == 0
    stored = event_rows(db_engine)[0]
    assert stored["props"]["amount"] == 19900
    assert isinstance(stored["props"]["amount"], int)


def test_ten_digit_not_redacted(client, db_engine) -> None:
    response = post_event(client, "member_signup", {"phone": "1380013800"})
    assert response.status_code == 200
    stored = event_rows(db_engine)[0]
    assert stored["props"]["phone"] == "1380013800"
    assert stored["props_redacted"] == 0


def test_integer_phone_is_redacted(client, db_engine) -> None:
    response = post_event(client, "member_signup", {"phone": 13800138000})
    assert response.status_code == 200
    stored = event_rows(db_engine)[0]
    assert stored["props"]["phone"] == "{{PHONE}}"
    assert stored["props_redacted"] == 1
