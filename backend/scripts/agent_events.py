"""Scheduled CityBrain event scan (overdue work orders). Run from cron or an existing worker.

    python -m scripts.agent_events            # one scan
    python -m scripts.agent_events --loop 900 # rescan every 15 minutes (bounded, idempotent)

The scan creates at most one advisory per overdue episode, closes resolved events and never
dispatches, reassigns or messages anyone. No model calls run inside a database transaction.
"""

from __future__ import annotations

import argparse
import json
import time

from app.agent.events import scan_overdue
from app.db import SessionLocal


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--loop", type=int, default=0, help="seconds between scans (0 = run once)")
    parser.add_argument("--max-scans", type=int, default=0, help="stop after N scans when looping (0 = no limit)")
    args = parser.parse_args(argv)
    scans = 0
    while True:
        with SessionLocal() as db:
            print(json.dumps(scan_overdue(db), ensure_ascii=False))
        scans += 1
        if not args.loop or (args.max_scans and scans >= args.max_scans):
            return 0
        time.sleep(max(60, args.loop))


if __name__ == "__main__":
    raise SystemExit(main())
