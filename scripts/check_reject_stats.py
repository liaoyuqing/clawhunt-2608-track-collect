"""AC1: an unknown or disabled event is rejected and counted in track_reject_stats."""
from __future__ import annotations

import sys

from scripts import demo_common as demo


def main() -> int:
    engine, redis_client = demo.setup()
    try:
        application = demo.make_app(engine)
        with demo.TestClient(application) as client:
            first = demo.post(client, "unknown_event", {"url": "/a"})
            second = demo.post(client, "unknown_event", {"url": "/b"})
            disabled = demo.post(client, "disabled_event", {"url": "/c"})
            bad_type = demo.post(client, "page_view", {"url": 42})
            accepted = demo.post(client, "page_view", {"url": "/ok"})

        print("unknown_event response 1:", first.status_code, first.json())
        print("unknown_event response 2:", second.status_code, second.json())
        print("disabled_event response:", disabled.status_code, disabled.json()["error"])
        print("type error response:", bad_type.status_code, bad_type.json()["error"])
        print("valid page_view response:", accepted.status_code, accepted.json()["accepted"])

        events = demo.query(engine, 'SELECT event_name FROM "' + demo.SCHEMA + '".track_event ORDER BY created_at')
        print("rows in track_event:", [row["event_name"] for row in events])
        stats = demo.query(
            engine,
            'SELECT stat_date, event_name, reason, count FROM "' + demo.SCHEMA + '".track_reject_stats ORDER BY event_name, reason',
        )
        print("rows in track_reject_stats:")
        for row in stats:
            print(" ", row["stat_date"], row["event_name"], row["reason"], "count=" + str(row["count"]))
        ok = (
            first.status_code == 400
            and second.status_code == 400
            and stats == [
                {"stat_date": stats[0]["stat_date"], "event_name": "disabled_event", "reason": "disabled_event", "count": 1},
                {"stat_date": stats[0]["stat_date"], "event_name": "page_view", "reason": "invalid_prop_type", "count": 1},
                {"stat_date": stats[0]["stat_date"], "event_name": "unknown_event", "reason": "unknown_event", "count": 2},
            ]
            and [row["event_name"] for row in events] == ["page_view"]
        )
        print("AC1 RESULT:", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    finally:
        demo.teardown(engine, redis_client)


if __name__ == "__main__":
    sys.exit(main())
