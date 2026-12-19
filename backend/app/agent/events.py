"""Proactive operational events. First source: overdue work orders (existing overdue rule).

A scan is idempotent: the event key is source:type:work-order:due-episode, so two scans create one
advisory. Resolved conditions close their event. Advisories never dispatch, reassign or message anyone.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agent.budget import Budget
from app.agent.orchestrator import RunContext, accept_result, new_id, start_task
from app.agent.schemas import AgentResult
from app.logic.overdue import due_at, hours_late, is_overdue
from app.models import AgentEvent, AgentRun, Category, Department, Incident, WorkOrder

MAX_NEW_PER_SCAN = 20
MAX_NEW_PER_DEPARTMENT = 10
SOURCE = "work_orders"
TYPE = "overdue"


def _now() -> datetime:
    return datetime.now(UTC)


def _naive(dt: datetime) -> datetime:
    return dt.astimezone(UTC).replace(tzinfo=None)


def _overdue_now(db: Session, now: datetime) -> dict[str, dict]:
    cats = {c.id: c for c in db.query(Category).all()}
    out: dict[str, dict] = {}
    rows = (
        db.query(WorkOrder, Incident)
        .join(Incident, Incident.id == WorkOrder.incident_id)
        .filter(WorkOrder.status != "done")
    )
    for wo, inc in rows.order_by(WorkOrder.id).all():
        cat = cats.get(inc.category_id)
        if not is_overdue(inc, cat, now):
            continue
        episode = due_at(inc, cat).date().isoformat()
        key = f"{SOURCE}:{TYPE}:{wo.id}:{episode}"
        out[key] = {
            "workOrderId": wo.id,
            "incidentId": inc.id,
            "departmentId": wo.department_id,
            "categoryId": inc.category_id,
            "dueAt": due_at(inc, cat).isoformat(),
            "hoursLate": hours_late(inc, cat, now),
            "workOrderStatus": getattr(wo.status, "value", wo.status),
        }
    return out


def _advisory(db: Session, evidence: dict) -> tuple[dict, RunContext]:
    """CityBrain -> CityOps advisory with no admin prompt. Deterministic text from server facts."""
    ctx = RunContext(
        db=db,
        run_id=new_id("RUN"),
        actor_id="system:events",
        actor_role="system",
        intent="overdue_advisory",
        request={},
        budget=Budget(max_model_calls=0, max_solves=0),
        provider=None,
    )
    ctx.provenance["citybrain"] = "fallback"
    task = start_task(ctx, "cityops", "Assess an overdue work order and propose a staff next step.")
    ctx.evidence[f"wo:{evidence['workOrderId']}"] = "inspect_operations"
    dept = db.get(Department, evidence["departmentId"])
    advisory = {
        "titleAr": f"أمر شغل متأخر {evidence['workOrderId']}",
        "textAr": (
            f"أمر الشغل {evidence['workOrderId']} للبلاغ {evidence['incidentId']} متأخر حوالي "
            f"{evidence['hoursLate']} ساعة عن تاريخ الاستحقاق. المقترح: مراجعة الفريق المسؤول"
            f"{' (' + dept.name_ar + ')' if dept else ''} وتحديث الحالة أو موعد التنفيذ."
        ),
        "proposedNextStep": "review_with_team",
        "source": SOURCE,
        "ageHours": evidence["hoursLate"],
        "links": {"workOrder": evidence["workOrderId"], "incident": evidence["incidentId"]},
    }
    accept_result(
        ctx,
        task,
        AgentResult(
            taskId=task["taskId"],
            role="cityops",
            status="completed",
            contextVersion=1,
            summaryAr=advisory["textAr"],
            evidenceRefs=[f"wo:{evidence['workOrderId']}"],
            provenance="fallback",
        ),
    )
    ctx.provenance["cityops"] = "fallback"
    return advisory, ctx


def scan_overdue(db: Session, now: datetime | None = None) -> dict:
    now = now or _now()
    current = _overdue_now(db, now)
    created, resolved, suppressed = [], [], 0
    existing = {e.event_key: e for e in db.query(AgentEvent).filter(AgentEvent.source == SOURCE).all()}
    # Close events whose condition no longer holds.
    for key, event in existing.items():
        if event.status == "open" and key not in current:
            event.status = "resolved"
            event.updated_at = _naive(now)
            resolved.append(event.id)
    db.commit()
    per_dept: dict[str, int] = {}
    for key, evidence in current.items():
        if key in existing:
            suppressed += 1
            continue
        if len(created) >= MAX_NEW_PER_SCAN or per_dept.get(evidence["departmentId"], 0) >= MAX_NEW_PER_DEPARTMENT:
            suppressed += 1
            continue
        event = AgentEvent(
            id=new_id("EVT"),
            event_key=key,
            source=SOURCE,
            event_type=TYPE,
            entity_id=evidence["workOrderId"],
            department_id=evidence["departmentId"],
            status="open",
            synthetic=False,
            evidence=evidence,
            attempts=0,
            detected_at=_naive(now),
            updated_at=_naive(now),
        )
        db.add(event)
        try:
            db.commit()  # claim the episode before any advisory work (no model call inside this transaction)
        except IntegrityError:
            db.rollback()
            suppressed += 1
            continue
        advisory, ctx = _advisory(db, evidence)
        event.advisory = advisory
        event.run_id = ctx.run_id
        event.attempts = 1
        db.add(
            AgentRun(
                id=ctx.run_id,
                actor_id="system:events",
                kind="advisory",
                intent=ctx.intent,
                status="degraded",
                source="fallback",
                reason_code="deterministic_advisory",
                district=None,
                request_hash=key[:64].ljust(64, "0"),
                request={"eventKey": key},
                result={"advisory": advisory, "tasks": ctx.tasks},
                trace=ctx.trace,
                created_at=_naive(now),
                completed_at=_naive(now),
            )
        )
        db.commit()
        per_dept[evidence["departmentId"]] = per_dept.get(evidence["departmentId"], 0) + 1
        created.append(event.id)
    return {"created": created, "resolved": resolved, "suppressed": suppressed, "scannedAt": now.isoformat()}


def event_view(e: AgentEvent) -> dict:
    return {
        "eventId": e.id,
        "eventKey": e.event_key,
        "source": e.source,
        "type": e.event_type,
        "status": e.status,
        "synthetic": e.synthetic,
        "evidence": e.evidence,
        "advisory": e.advisory,
        "runId": e.run_id,
        "detectedAt": e.detected_at.isoformat() if e.detected_at else None,
    }


def list_events(db: Session, status: str | None = "open") -> list[dict]:
    q = db.query(AgentEvent)
    if status:
        q = q.filter(AgentEvent.status == status)
    return [event_view(e) for e in q.order_by(AgentEvent.detected_at.desc(), AgentEvent.id).limit(100).all()]


def act_on_event(db: Session, event_id: str, action: str) -> dict:
    event = db.get(AgentEvent, event_id)
    if event is None:
        raise HTTPException(404, "event not found")
    if event.status != "open":
        raise HTTPException(409, f"event is {event.status}")
    # Recheck the source before acting: a resolved condition makes the event stale.
    if event.event_key not in _overdue_now(db, _now()):
        event.status = "resolved"
        db.commit()
        raise HTTPException(409, "event is stale: the work order is no longer overdue")
    if action == "dismiss":
        event.status = "dismissed"
        event.updated_at = _naive(_now())
        db.commit()
        return event_view(event)
    # request-plan: advisory only; returns what the admin should open next. Nothing is dispatched.
    return {
        **event_view(event),
        "next": {"open": f"/work-orders?id={event.entity_id}", "note": "No automatic changes."},
    }
