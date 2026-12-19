"""Synthetic, additive CityBrain acceptance fixture (clearly labelled; never pilot evidence).

Four households, oldest to newest, 80 / 45 / 35 / 20 kg, in a dedicated district so existing demo
pickups do not change the numbers. With two 100 kg vehicles all four fit (80+20, 45+35). With one
vehicle, oldest-first serves two households / 100 kg; smallest-first serves three / 100 kg but defers
the oldest request.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.models import Profile, RecyclingPickup

DEMO_DISTRICT = "مدينة نصر ثان (بيانات تجريبية)"
DEMO_DEPOT = {"lat": 30.0561, "lng": 31.3301}
FIXTURE = [
    # id, kg, age hours, lat, lng
    ("RCY-DEMO-01", 80, 96, 30.0590, 31.3350),
    ("RCY-DEMO-02", 45, 72, 30.0530, 31.3410),
    ("RCY-DEMO-03", 35, 48, 30.0620, 31.3280),
    ("RCY-DEMO-04", 20, 24, 30.0505, 31.3330),
]
SYNTHETIC_NOTE = "بيانات تجريبية لاختبار CityBrain - ليست طلب حقيقي"


def seed_agent_fixture(db: Session, now: datetime | None = None, district: str = DEMO_DISTRICT) -> list[str]:
    """Idempotent: existing fixture rows are left untouched."""
    now = now or datetime.now(UTC)
    ids = []
    for n, (pid, kg, hours, lat, lng) in enumerate(FIXTURE, start=1):
        ids.append(pid)
        if db.get(RecyclingPickup, pid) is not None:
            continue
        profile_id = f"agent-demo-household-{n}"
        if db.get(Profile, profile_id) is None:
            db.add(Profile(id=profile_id, role="citizen"))
            db.flush()
        db.add(
            RecyclingPickup(
                id=pid,
                citizen_id=profile_id,
                items=[{"materialId": "paper_cardboard", "estimatedKg": kg}],
                photo_paths=[],
                lat=lat,
                lng=lng,
                address="عنوان تجريبي",
                landmark=None,
                district=district,
                day=(now + timedelta(days=1)).date().isoformat(),
                slot="morning",
                mode="free",
                note=SYNTHETIC_NOTE,
                estimated_value_egp=None,
                status="requested",
                created_at=(now - timedelta(hours=hours)).replace(tzinfo=None),
            )
        )
    db.flush()
    return ids
