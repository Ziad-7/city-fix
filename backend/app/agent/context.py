"""Scoped, immutable candidate snapshot shared by every role of one run.

The server loads the snapshot once, before any model call. Models only ever see opaque pickup ids,
ages, estimated grams and derived results; names, phones, exact addresses and photos stay out.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta

from sqlalchemy.orm import Session

from app.agent.arabic import CAIRO
from app.models import MaterialPriceRow, RecyclingPickup

MAX_CANDIDATES = 100


@dataclass(frozen=True)
class Candidate:
    id: str
    created_at: str  # ISO UTC
    age_days: float
    grams: int
    lat: float
    lng: float
    household: str  # server-only opaque key (sha256 of citizen id); never sent to a model


@dataclass
class Snapshot:
    district: str
    service_date: str
    taken_at: str
    candidates: list[Candidate]
    excluded: list[dict] = field(default_factory=list)  # {pickupId, reason}
    omitted_count: int = 0
    fingerprint: str = ""

    def by_id(self) -> dict[str, Candidate]:
        return {c.id: c for c in self.candidates}

    def to_json(self) -> dict:
        return {
            "district": self.district,
            "serviceDate": self.service_date,
            "takenAt": self.taken_at,
            "candidates": [c.__dict__ for c in self.candidates],
            "excluded": self.excluded,
            "omittedCount": self.omitted_count,
            "fingerprint": self.fingerprint,
        }

    @classmethod
    def from_json(cls, data: dict) -> Snapshot:
        return cls(
            district=data["district"],
            service_date=data["serviceDate"],
            taken_at=data["takenAt"],
            candidates=[Candidate(**c) for c in data["candidates"]],
            excluded=list(data["excluded"]),
            omitted_count=data["omittedCount"],
            fingerprint=data["fingerprint"],
        )

    def model_view(self) -> dict:
        """Minimized projection for model context: opaque ids, ages and kg only."""
        return {
            "district": self.district,
            "serviceDate": self.service_date,
            "eligible": [{"id": c.id, "ageDays": round(c.age_days, 1), "kg": c.grams / 1000} for c in self.candidates],
            "excluded": self.excluded,
            "omittedCount": self.omitted_count,
        }


def known_districts(db: Session) -> list[str]:
    rows = {d for (d,) in db.query(RecyclingPickup.district).distinct().all()}
    rows |= {d for (d,) in db.query(MaterialPriceRow.district).distinct().all()}
    return sorted(d for d in rows if d)


def service_day_end_utc(service_date: str) -> datetime:
    """Requests created through the end of the service date (Cairo) are considered."""
    day = datetime.fromisoformat(service_date).date()
    return datetime.combine(day, time(23, 59, 59), tzinfo=CAIRO).astimezone(UTC)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def pickup_grams(items) -> int | None:
    items = items if isinstance(items, list) else []
    weights = [item.get("estimatedKg") for item in items if isinstance(item, dict)]
    if (
        not weights
        or len(weights) != len(items)
        or any(
            not isinstance(w, (int, float)) or isinstance(w, bool) or not math.isfinite(w) or w <= 0 for w in weights
        )
    ):
        return None
    return math.ceil(sum(weights) * 1000)


def _valid_coords(lat, lng) -> bool:
    return (
        lat is not None
        and lng is not None
        and math.isfinite(lat)
        and math.isfinite(lng)
        and -90 <= lat <= 90
        and -180 <= lng <= 180
    )


def load_snapshot(db: Session, district: str, service_date: str, now: datetime | None = None) -> Snapshot:
    """Available (requested, unassigned) pickups for the district; stable oldest-first order, bounded."""
    now = now or datetime.now(UTC)
    cutoff = service_day_end_utc(service_date)
    rows = (
        db.query(RecyclingPickup)
        .filter(
            RecyclingPickup.district == district,
            RecyclingPickup.status == "requested",
            RecyclingPickup.collector_id.is_(None),
        )
        .order_by(RecyclingPickup.created_at.asc(), RecyclingPickup.id.asc())
        .all()
    )
    candidates: list[Candidate] = []
    excluded: list[dict] = []
    omitted = 0
    for row in rows:
        created = _aware(row.created_at)
        if created > cutoff:
            excluded.append({"pickupId": row.id, "reason": "created_after_service_date"})
            continue
        if not _valid_coords(row.lat, row.lng):
            excluded.append({"pickupId": row.id, "reason": "missing_coordinates"})
            continue
        grams = pickup_grams(row.items)
        if grams is None:
            excluded.append({"pickupId": row.id, "reason": "missing_or_invalid_weight"})
            continue
        if len(candidates) >= MAX_CANDIDATES:
            excluded.append({"pickupId": row.id, "reason": "candidate_limit"})
            omitted += 1
            continue
        candidates.append(
            Candidate(
                id=row.id,
                created_at=created.isoformat(),
                age_days=max(0.0, (now - created).total_seconds() / 86400),
                grams=grams,
                lat=row.lat,
                lng=row.lng,
                household=hashlib.sha256(str(row.citizen_id).encode()).hexdigest()[:16],
            )
        )
    snap = Snapshot(
        district=district,
        service_date=service_date,
        taken_at=now.isoformat(),
        candidates=candidates,
        excluded=excluded,
        omitted_count=omitted,
    )
    snap.fingerprint = fingerprint(snap)
    return snap


def fingerprint(snap: Snapshot) -> str:
    """Hash of everything that changes a plan: ids, created times, grams, coordinates, exclusions."""
    payload = {
        "district": snap.district,
        "serviceDate": snap.service_date,
        "candidates": [[c.id, c.created_at, c.grams, c.lat, c.lng] for c in snap.candidates],
        "excluded": snap.excluded,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def artifact_hash(artifact: dict) -> str:
    return hashlib.sha256(json.dumps(artifact, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def snapshot_still_fresh(db: Session, snap: Snapshot, pickup_ids: list[str]) -> list[str]:
    """Ids from the plan that are no longer requested + unassigned (or whose weight changed)."""
    by_id = snap.by_id()
    rows = {r.id: r for r in db.query(RecyclingPickup).filter(RecyclingPickup.id.in_(pickup_ids)).all()}
    stale = []
    for pid in pickup_ids:
        row = rows.get(pid)
        if row is None or row.status != "requested" or row.collector_id is not None:
            stale.append(pid)
        elif pid in by_id and pickup_grams(row.items) != by_id[pid].grams:
            stale.append(pid)
    return stale


DRAFT_LIFETIME = timedelta(minutes=15)
