"""Add (or remove) clearly labelled synthetic report history, so CityPulse has enough weeks to forecast.

    python -m scripts.seed_demo_history
    python -m scripts.seed_demo_history --remove

Adds about ten weeks of closed reports with ids ``INC-DEMO-*`` and titles marked as test data. CityPulse counts
them separately and says so on screen. Refuses to run against a non-SQLite database.
"""

from __future__ import annotations

import argparse
import random
import sys
from datetime import UTC, datetime, timedelta

from app.config import settings
from app.db import SessionLocal
from app.logic.citypulse import DEMO_PREFIX
from app.models import ActivityLog, Category, Incident

MARK = "(بيانات تجريبية)"
WEEKLY = {"garbage": 5, "pothole": 4, "streetlight_out": 3, "sewage_overflow": 2, "water_pipe_burst": 2}


def remove(db) -> int:
    ids = [i for (i,) in db.query(Incident.id).filter(Incident.id.like(f"{DEMO_PREFIX}%")).all()]
    if ids:
        db.query(ActivityLog).filter(ActivityLog.entity_type == "incident", ActivityLog.entity_id.in_(ids)).delete()
        db.query(Incident).filter(Incident.id.in_(ids)).delete()
    return len(ids)


def add(db, weeks: int = 10, seed: int = 11, now: datetime | None = None) -> int:
    """Starts where the normal seed ends (two weeks back), so recent counts are never inflated."""
    rng = random.Random(seed)
    now = (now or datetime.now(UTC)).replace(tzinfo=None)
    cats = {c.id: c for c in db.query(Category).all()}
    n = 0
    for week in range(2, 2 + weeks):
        for category_id, mean in WEEKLY.items():
            cat = cats[category_id]
            for _ in range(max(0, mean + rng.randint(-2, 2))):
                n += 1
                created = now - timedelta(weeks=week, hours=rng.uniform(1, 167))
                done = created + timedelta(hours=rng.uniform(0.3, 1.5) * cat.target_days * 24)
                done = min(done, now - timedelta(days=3))
                iid = f"{DEMO_PREFIX}{n:03d}"
                db.add(
                    Incident(
                        id=iid,
                        category_id=category_id,
                        title=f"{cat.label_ar} {MARK}",
                        status="closed",
                        department_id=cat.department_id,
                        lat=30.04 + rng.random() * 0.05,
                        lng=31.31 + rng.random() * 0.06,
                        address=f"عنوان تجريبي {MARK}",
                        created_at=created,
                        updated_at=done,
                    )
                )
                for status, at in (("received", created), ("resolved", done)):
                    db.add(
                        ActivityLog(
                            entity_type="incident",
                            entity_id=iid,
                            status=status,
                            note=MARK,
                            actor="النظام",
                            kind="status_change",
                            at=at,
                        )
                    )
    return n


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Seed labelled synthetic report history")
    parser.add_argument("--remove", action="store_true")
    args = parser.parse_args(argv)
    if not settings.database_url.startswith("sqlite"):
        print("Refusing to touch a non-SQLite database", file=sys.stderr)
        return 2
    with SessionLocal() as db:
        gone = remove(db)
        added = 0 if args.remove else add(db)
        db.commit()
    print(f"removed {gone}, added {added} synthetic closed reports")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
