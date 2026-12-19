"""Add the synthetic CityBrain acceptance fixture to a disposable local/demo database.

    python -m scripts.seed_agent_demo

Additive and idempotent: four labelled synthetic pickups (80/45/35/20 kg) in a dedicated demo
district. Refuses to run against a non-SQLite database unless --allow-non-sqlite is passed.
"""

from __future__ import annotations

import argparse
import sys

from app.agent.fixtures import DEMO_DEPOT, DEMO_DISTRICT, seed_agent_fixture
from app.config import settings
from app.db import SessionLocal


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles default to cp1252
    parser = argparse.ArgumentParser(description="Seed the synthetic CityBrain fixture")
    parser.add_argument("--allow-non-sqlite", action="store_true")
    args = parser.parse_args(argv)
    if not settings.database_url.startswith("sqlite") and not args.allow_non_sqlite:
        print("Refusing to seed a non-SQLite database without --allow-non-sqlite", file=sys.stderr)
        return 2
    with SessionLocal() as db:
        ids = seed_agent_fixture(db)
        db.commit()
    print(f"Seeded {len(ids)} synthetic pickups in '{DEMO_DISTRICT}'. Demo depot: {DEMO_DEPOT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
