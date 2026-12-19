"""CityBrain admin API (planning, review, explanations, scenarios, events) and citizen assistant API.

Every planning endpoint, including reads and traces, is admin-only. Citizen turns are bound to their
owner. Approval records acceptance only: it never dispatches, assigns or changes pickups.
CityPulse and citizen updates are open to department staff for their own department's reports.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy.orm import Session

from app.admin_auth import current_claims, require_admin, require_staff
from app.agent import limits, reports, retrieval, updates
from app.agent.events import act_on_event, list_events, scan_overdue
from app.agent.incident import assistant_turn
from app.agent.memory import delete_conversation, load_conversation, procedures
from app.agent.provider import get_provider
from app.agent.scenarios import create_scenario
from app.agent.schemas import (
    ApproveInput,
    AskInput,
    AssistantTurnInput,
    CreateRunInput,
    ExplainInput,
    RejectInput,
    ReplanInput,
    ReportInput,
    ScenarioInput,
    UpdateDraftInput,
    UpdateSendInput,
)
from app.agent.service import approve, create_run, explain, get_plan, plan_view, reject, replan
from app.db import get_db
from app.logic.citypulse import citypulse
from app.logic.idempotency import clean_key
from app.models import AgentMessage, AgentPlan, AgentRun, AgentTask

router = APIRouter(prefix="/admin/agent", tags=["citybrain"])
citizen_router = APIRouter(prefix="/me/assistant", tags=["citybrain-citizen"])
staff_router = APIRouter(prefix="/admin", tags=["citybrain-staff"])
Admin = Annotated[dict, Depends(require_admin)]
Staff = Annotated[dict, Depends(require_staff)]


def _require_key(key: str | None) -> str:
    cleaned = clean_key(key)
    if not cleaned:
        raise HTTPException(400, "Idempotency-Key header required")
    return cleaned


def _dump(model) -> dict:
    return model.model_dump(by_alias=True, exclude_none=True)


@router.post("/runs")
async def post_run(
    body: CreateRunInput,
    claims: Admin,
    db: Session = Depends(get_db),
    idempotency_key: Annotated[str | None, Header()] = None,
):
    key = _require_key(idempotency_key)
    limits.check(claims["sub"], "run")
    return await create_run(db, claims, _dump(body), key, get_provider())


@router.get("/runs/{run_id}")
def get_run(run_id: str, claims: Admin, db: Session = Depends(get_db)):
    run = db.get(AgentRun, run_id)
    if run is None:
        raise HTTPException(404, "run not found")
    tasks = db.query(AgentTask).filter(AgentTask.run_id == run_id).order_by(AgentTask.created_at, AgentTask.id).all()
    messages = db.query(AgentMessage).filter(AgentMessage.run_id == run_id).count()
    plan = db.query(AgentPlan).filter(AgentPlan.run_id == run_id, AgentPlan.is_simulation.is_(False)).first()
    result = dict(run.result or {})
    if plan is not None:
        result["plan"] = plan_view(plan)
    result["persistedTasks"] = [
        {
            "taskId": t.id,
            "role": t.role,
            "status": t.status,
            "provenance": t.provenance,
            "failureCode": t.failure_code,
            "contextVersion": t.context_version,
            "parentTaskId": t.parent_task_id,
        }
        for t in tasks
    ]
    result["messageCount"] = messages
    return result


@router.get("/plans/{plan_id}")
def read_plan(plan_id: str, claims: Admin, db: Session = Depends(get_db)):
    return plan_view(get_plan(db, plan_id))


@router.post("/plans/{plan_id}/replan")
async def post_replan(
    plan_id: str,
    body: ReplanInput,
    claims: Admin,
    db: Session = Depends(get_db),
    idempotency_key: Annotated[str | None, Header()] = None,
):
    key = _require_key(idempotency_key)
    limits.check(claims["sub"], "run")
    return await replan(db, claims, plan_id, _dump(body), key, get_provider())


@router.post("/plans/{plan_id}/approve")
def post_approve(
    plan_id: str,
    body: ApproveInput,
    claims: Admin,
    db: Session = Depends(get_db),
    idempotency_key: Annotated[str | None, Header()] = None,
):
    return approve(db, claims, plan_id, _dump(body), _require_key(idempotency_key))


@router.post("/plans/{plan_id}/reject")
def post_reject(plan_id: str, body: RejectInput, claims: Admin, db: Session = Depends(get_db)):
    return reject(db, claims, plan_id, _dump(body))


@router.post("/plans/{plan_id}/explain")
async def post_explain(plan_id: str, body: ExplainInput, claims: Admin, db: Session = Depends(get_db)):
    limits.check(claims["sub"], "explain")
    return await explain(db, claims, plan_id, _dump(body), get_provider())


@router.post("/plans/{plan_id}/scenarios")
def post_scenario(plan_id: str, body: ScenarioInput, claims: Admin, db: Session = Depends(get_db)):
    limits.check(claims["sub"], "scenario")
    return create_scenario(db, claims, plan_id, _dump(body))


@router.get("/events")
def get_events(
    claims: Admin, status: Annotated[str | None, Query(max_length=20)] = "open", db: Session = Depends(get_db)
):
    return {"items": list_events(db, status or None)}


@router.post("/events/scan")
def post_scan(claims: Admin, db: Session = Depends(get_db)):
    """Manual trigger for the same scan the scheduled command runs (scripts/agent_events.py)."""
    return scan_overdue(db)


@router.post("/events/{event_id}/dismiss")
def post_dismiss(event_id: str, claims: Admin, db: Session = Depends(get_db)):
    return act_on_event(db, event_id, "dismiss")


@router.post("/events/{event_id}/request-plan")
def post_request_plan(event_id: str, claims: Admin, db: Session = Depends(get_db)):
    return act_on_event(db, event_id, "request-plan")


@router.get("/procedures")
def get_procedures(claims: Admin, topic: Annotated[str, Query(max_length=40)]):
    return procedures(topic)


@router.post("/reports")
async def post_report(body: ReportInput, claims: Admin, db: Session = Depends(get_db)):
    limits.check(claims["sub"], "report")
    return await reports.management_report(db, claims, body.period, get_provider())


@router.get("/reports")
def get_reports(claims: Admin, db: Session = Depends(get_db)):
    return {"items": reports.list_reports(db)}


@router.get("/reports/{report_id}")
def read_report(report_id: str, claims: Admin, db: Session = Depends(get_db)):
    report = reports.get_report(db, report_id)
    if report is None:
        raise HTTPException(404, "report not found")
    return report


@router.post("/ask")
async def post_ask(body: AskInput, claims: Admin, db: Session = Depends(get_db)):
    limits.check(claims["sub"], "ask")
    return await retrieval.ask(db, body.question, "staff", get_provider())


# --- department staff --------------------------------------------------------------------------


@staff_router.get("/citypulse")
def get_citypulse(
    claims: Staff,
    horizon_hours: Annotated[int, Query(alias="horizonHours", ge=1, le=168)] = 48,
    db: Session = Depends(get_db),
):
    return citypulse(db, claims, horizon_hours=horizon_hours)


@staff_router.post("/incidents/{incident_id}/update-draft")
async def post_update_draft(incident_id: str, body: UpdateDraftInput, claims: Staff, db: Session = Depends(get_db)):
    limits.check(claims["sub"], "update")
    return await updates.draft_update(db, claims, incident_id, body.note, get_provider())


@staff_router.post("/incidents/{incident_id}/updates")
def post_update(
    incident_id: str,
    body: UpdateSendInput,
    claims: Staff,
    db: Session = Depends(get_db),
    idempotency_key: Annotated[str | None, Header()] = None,
):
    return updates.send_update(db, claims, incident_id, _dump(body), _require_key(idempotency_key))


# --- citizen -----------------------------------------------------------------------------------


def _citizen(claims: Annotated[dict, Depends(current_claims)]) -> dict:
    if claims["role"] != "citizen":
        raise HTTPException(403, "مش مسموح")
    return claims


Citizen = Annotated[dict, Depends(_citizen)]


@citizen_router.post("/turns")
async def post_turn(body: AssistantTurnInput, claims: Citizen, db: Session = Depends(get_db)):
    limits.check(claims["sub"], "assistant")
    return await assistant_turn(db, claims, _dump(body), get_provider())


@citizen_router.post("/ask")
async def post_citizen_ask(body: AskInput, claims: Citizen, db: Session = Depends(get_db)):
    limits.check(claims["sub"], "ask")
    return await retrieval.ask(db, body.question, "citizen", get_provider())


@citizen_router.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: str, claims: Citizen, db: Session = Depends(get_db)):
    conv = load_conversation(db, claims["sub"], conversation_id)
    return {
        "conversationId": conv.id,
        "draftVersion": conv.draft_version,
        "draft": conv.state.get("draft"),
        "turns": conv.state.get("turns", []),
        "expiresAt": conv.expires_at.isoformat(),
    }


@citizen_router.delete("/conversations/{conversation_id}", status_code=204)
def remove_conversation(conversation_id: str, claims: Citizen, db: Session = Depends(get_db)):
    delete_conversation(db, claims["sub"], conversation_id)
