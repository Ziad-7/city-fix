"""Three separate retrieval scopes, each rechecking permissions on every read.

* short-term: the caller's own confirmed fields and recent turns (expiring, deletable)
* episodic: authorized past plan decisions (approved, non-simulated revisions only)
* semantic: approved, versioned procedure excerpts from a small curated local collection
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import settings
from app.models import AgentPlan, AssistantConversation

KNOWLEDGE = Path(__file__).with_name("knowledge") / "procedures.json"
MAX_TURNS = 10


def conversation_ttl() -> timedelta:
    return timedelta(hours=settings.citybrain_conversation_ttl_hours)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def load_conversation(db: Session, owner_id: str, conversation_id: str) -> AssistantConversation:
    """Owner-bound and expiry-checked. Another user's id is indistinguishable from a missing one."""
    conv = db.get(AssistantConversation, conversation_id)
    if conv is None or conv.owner_id != owner_id or _aware(conv.expires_at) < datetime.now(UTC):
        raise HTTPException(404, "conversation not found")
    return conv


def delete_conversation(db: Session, owner_id: str, conversation_id: str) -> None:
    conv = load_conversation(db, owner_id, conversation_id)
    db.delete(conv)
    db.commit()


def deferral_history(db: Session, district: str, pickup_ids: list[str]) -> dict[str, dict]:
    """Count distinct finalized planning periods (approved, non-simulated) in which a pickup was deferred.

    Rejected drafts, superseded revisions and simulations are excluded. History never changes priority.
    """
    wanted = set(pickup_ids)
    plans = (
        db.query(AgentPlan)
        .filter(AgentPlan.district == district, AgentPlan.status == "approved", AgentPlan.is_simulation.is_(False))
        .all()
    )
    periods: dict[str, set[str]] = {}
    for plan in plans:
        alt = next((a for a in plan.body.get("alternatives", []) if a["policy"] == plan.selected_policy), None)
        if not alt:
            continue
        for d in alt.get("deferred", []):
            if d["pickupId"] in wanted:
                periods.setdefault(d["pickupId"], set()).add(plan.service_date)
    return {pid: {"priorDeferrals": len(dates), "serviceDates": sorted(dates)} for pid, dates in periods.items()}


def annotate_history(db: Session, plan_body: dict) -> None:
    ids = [
        d["pickupId"] for a in plan_body.get("alternatives", []) if a.get("status") == "valid" for d in a["deferred"]
    ]
    history = deferral_history(db, plan_body["district"], ids)
    for alt in plan_body.get("alternatives", []):
        for d in alt.get("deferred", []) if alt.get("status") == "valid" else []:
            h = history.get(d["pickupId"])
            d["priorDeferrals"] = h["priorDeferrals"] if h else 0
            if h and h["priorDeferrals"] >= 2:
                d["historyNoteAr"] = f"اتأجل في {h['priorDeferrals']} خطط معتمدة قبل كده."


def procedures(topic: str, district: str | None = None, on: date | None = None) -> dict:
    """Approved procedure excerpts whose effective window covers ``on``; explicit empty result otherwise."""
    data = json.loads(KNOWLEDGE.read_text(encoding="utf-8"))
    on = on or date.today()
    hits = []
    for doc in data["documents"]:
        if topic not in doc["topics"]:
            continue
        if district and doc.get("districts") and district not in doc["districts"]:
            continue
        start = date.fromisoformat(doc["effectiveFrom"])
        end = date.fromisoformat(doc["effectiveTo"]) if doc.get("effectiveTo") else None
        if start <= on and (end is None or on <= end):
            hits.append({k: doc[k] for k in ("id", "version", "titleAr", "excerptAr", "source", "effectiveFrom")})
    return {"collectionVersion": data["version"], "topic": topic, "results": hits, "empty": not hits}
