"""AC3: requests over the limit get 429 with a Retry-After header."""
from __future__ import annotations

import sys

from scripts import demo_common as demo


def main() -> int:
    engine, redis_client = demo.setup()
    try:
        application = demo.make_app(engine, anon_limit=3, ip_limit=10)
        with demo.TestClient(application) as client:
            statuses = [
                demo.post(client, "page_view", {"url": "/hit"}, anon_id="limit-demo").status_code
                for _ in range(3)
            ]
            rejected = demo.post(client, "page_view", {"url": "/hit"}, anon_id="limit-demo")
            other_ip = demo.post(client, "page_view", {"url": "/hit"}, anon_id="limit-demo", ip="198.51.100.9")

        print("first 3 requests:", statuses)
        print("4th request:", rejected.status_code)
        print("Retry-After header:", rejected.headers.get("Retry-After"))
        print("body:", rejected.json())
        print("same anon id from another IP:", other_ip.status_code, other_ip.json()["error"])
        rows = demo.query(engine, 'SELECT count(*) AS n FROM "' + demo.SCHEMA + '".track_event')
        print("stored events:", rows[0]["n"])
        header = rejected.headers.get("Retry-After", "")
        ok = (
            statuses == [200, 200, 200]
            and rejected.status_code == 429
            and header.isdigit()
            and 1 <= int(header) <= 60
            and rejected.json()["error"] == "rate_limited"
            and rejected.json()["limit"] == 3
            and rejected.json()["window_s"] == 60
            and rejected.json()["retry_after"] == int(header)
            and other_ip.status_code == 429
            and rows[0]["n"] == 3
        )
        print("AC3 RESULT:", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    finally:
        demo.teardown(engine, redis_client)


if __name__ == "__main__":
    sys.exit(main())
