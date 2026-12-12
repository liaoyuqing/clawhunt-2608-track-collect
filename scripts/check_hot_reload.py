"""AC4: a new dictionary entry is accepted after a refresh, without a restart."""
from __future__ import annotations

import sys
import time

from scripts import demo_common as demo


def main() -> int:
    engine, redis_client = demo.setup()
    try:
        refresh_s = 1.0
        application = demo.make_app(engine, dict_refresh_s=refresh_s)
        with demo.TestClient(application) as client:
            before = demo.post(client, "checkout_started", {"url": "/cart"}, anon_id="reload-demo")
            print("before dictionary change:", before.status_code, before.json()["error"])
            demo.add_event(redis_client, "checkout_started")
            started = time.monotonic()
            accepted = None
            while time.monotonic() - started < 5.0:
                response = demo.post(client, "checkout_started", {"url": "/cart"}, anon_id="reload-demo")
                if response.status_code == 200:
                    accepted = response
                    break
                time.sleep(0.1)
            elapsed = time.monotonic() - started
        print("refresh interval for this run:", refresh_s, "seconds (production default 300)")
        print("after dictionary change:", None if accepted is None else accepted.status_code)
        print("delay until accepted: %.2f seconds" % elapsed)
        if accepted is not None:
            print("store confirmation:", accepted.json()["event"], accepted.json()["event_id"])
        ok = accepted is not None and elapsed < 5.0
        print("AC4 RESULT:", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    finally:
        demo.teardown(engine, redis_client)


if __name__ == "__main__":
    sys.exit(main())
