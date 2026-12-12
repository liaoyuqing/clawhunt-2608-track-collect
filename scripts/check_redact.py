"""AC2: phone, identity-card and e-mail values are replaced before storage."""
from __future__ import annotations

import sys

from scripts import demo_common as demo


def main() -> int:
    engine, redis_client = demo.setup()
    try:
        application = demo.make_app(engine)
        with demo.TestClient(application) as client:
            response = demo.post(
                client,
                "member_signup",
                {
                    "phone": "13800138000",
                    "email": "user@example.invalid",
                    "id_card": "110101199001011234",
                    "contact": {"phone": "13800138000"},
                },
            )
            number = demo.post(client, "member_signup", {"phone": "12345"})

        body = response.json()
        print("member_signup response:", response.status_code, body)
        rows = demo.query(
            engine,
            'SELECT props, props_redacted FROM "' + demo.SCHEMA + '".track_event WHERE event_name = \'member_signup\' ORDER BY created_at',
        )
        print("stored props:", rows[0]["props"])
        print("props_redacted counter:", rows[0]["props_redacted"])
        print("short numeric value response:", number.status_code, number.json()["accepted"])
        stored = rows[0]["props"]
        ok = (
            response.status_code == 200
            and stored["phone"] == "{{PHONE}}"
            and stored["email"] == "{{EMAIL}}"
            and stored["id_card"] == "{{ID}}"
            and stored["contact"]["phone"] == "{{PHONE}}"
            and rows[0]["props_redacted"] == 4
            and number.status_code == 200
        )
        print("AC2 RESULT:", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    finally:
        demo.teardown(engine, redis_client)


if __name__ == "__main__":
    sys.exit(main())
