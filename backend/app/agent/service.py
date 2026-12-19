"""Application operations for collection planning: create, replan, approve, reject, explain, scenarios.

Persistence and approval are server operations, never model tools. Transactions are short: the
snapshot is read, the (async) agent work runs without holding a transaction, then results are written.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.agent import POLICY_VERSION
from app.agent.arabic import cairo_today, interpret_goal, resolve_district
from app.agent.budget import Budget
from app.agent.comparison import public_alternative
from app.agent.context import DRAFT_LIFETIME, Snapshot, known_districts, load_snapshot, snapshot_still_fresh
from app.agent.explanations import deferral_facts, render_generated, template_deferral
from app.agent.intent import PATHS, classify
from app.agent.memory import annotate_history
from app.agent.orchestrator import (
    RunContext,
    coordinator_intent,
    new_id,
    overall_source,
    plan_pieces,
    public_agents,
    public_tasks,
    run_collection,
    run_specialist,
    start_task,
    usage,
)
from app.agent.policies import DEFAULT_POLICY
from app.agent.provider import AgentProvider, ProviderFailure
from app.agent.validation import PlanInvalid, validate_artifact
from app.models import AgentMessage, AgentPlan, AgentRun, AgentTask

HARD_FIELDS = ("district", "serviceDate", "vehicleCount", "capacityKg", "depot")


def _now() -> datetime:
    return datetime.now(UTC)


def _naive(dt: datetime) -> datetime:
    return dt.astimezone(UTC).replace(tzinfo=None)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def request_hash(data: dict) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# --- request interpretation --------------------------------------------------------------------


def merge_request(db: Session, body: dict, parent: AgentPlan | None = None, suggested: dict | None = None) -> dict:
    """Combine explicit form values with interpreted goal fields. Never overwrite a conflicting form value."""
    interp = interpret_goal(body.get("goal") or "", today=cairo_today())
    form = body.get("constraints") or {}
    questions: list[dict] = list(interp.questions)
    interpreted: dict = {}
    values: dict = {}
    conflicts: list[dict] = []
    parent_c = parent.body["constraints"] if parent else None

    if parent is not None:
        values["district"] = parent.district
        values["serviceDate"] = parent.service_date
        values["depot"] = form.get("depot") or parent_c["depot"]
    else:
        values["district"] = body.get("district")
        values["serviceDate"] = body.get("serviceDate")
        values["depot"] = form.get("depot")
        if interp.service_date:
            if values["serviceDate"] and values["serviceDate"] != interp.service_date:
                conflicts.append({"field": "serviceDate", "form": values["serviceDate"], "goal": interp.service_date})
            elif not values["serviceDate"]:
                interpreted["serviceDate"] = interp.service_date
    # Vehicles: form wins; the goal can only propose. A breakdown without a number means one fewer.
    goal_vehicles = interp.vehicle_count
    if parent_c and interp.fleet_change == "breakdown" and goal_vehicles is None:
        goal_vehicles = max(1, parent_c["vehicleCount"] - 1)
    form_vehicles = form.get("vehicleCount")
    if form_vehicles is not None:
        values["vehicleCount"] = form_vehicles
        if goal_vehicles is not None and goal_vehicles != form_vehicles:
            conflicts.append({"field": "vehicleCount", "form": form_vehicles, "goal": goal_vehicles})
    elif goal_vehicles is not None:
        interpreted["vehicleCount"] = goal_vehicles
    elif parent_c:
        values["vehicleCount"] = parent_c["vehicleCount"]
    # Capacity per vehicle.
    goal_capacity = None
    scope = body.get("capacityScope") or (interp.capacity_scope if interp.capacity_scope != "ambiguous" else None)
    if interp.capacity_kg is not None:
        if interp.capacity_scope == "ambiguous" and not body.get("capacityScope"):
            goal_capacity = None  # unresolved: question already queued, no solver call
        elif scope == "total":
            count = form_vehicles or goal_vehicles
            goal_capacity = round(interp.capacity_kg / count, 3) if count else None
        else:
            goal_capacity = interp.capacity_kg
        if body.get("capacityScope"):
            questions = [q for q in questions if q["field"] != "capacityScope"]
    elif interp.same_capacity and parent_c:
        goal_capacity = parent_c["capacityKg"]
    form_capacity = form.get("capacityKg")
    if form_capacity is not None:
        values["capacityKg"] = form_capacity
        if goal_capacity is not None and abs(goal_capacity - form_capacity) > 1e-9:
            conflicts.append({"field": "capacityKg", "form": form_capacity, "goal": goal_capacity})
    elif goal_capacity is not None:
        if parent_c and goal_capacity == parent_c["capacityKg"]:
            values["capacityKg"] = goal_capacity
        else:
            interpreted["capacityKg"] = goal_capacity
    elif parent_c:
        values["capacityKg"] = parent_c["capacityKg"]

    # District must be an authorized id; spoken aliases only propose.
    known = known_districts(db)
    if parent is None:
        if values["district"] and values["district"] not in known:
            return _needs(interp, "unsupported_district", missing=["district"], extra={"knownDistricts": known})
        if interp.district_alias:
            match, candidates = resolve_district(interp.district_alias, known)
            if values["district"]:
                if values["district"] not in candidates:
                    conflicts.append({"field": "district", "form": values["district"], "goal": interp.district_alias})
            elif match:
                interpreted["district"] = match
            elif candidates:
                questions.append({"field": "district", "questionAr": "تقصد أنهي حي بالظبط؟", "options": candidates})
            else:
                return _needs(interp, "unsupported_district", missing=["district"], extra={"knownDistricts": known})

    if parent_c and interp.no_fleet_increase:
        proposed = values.get("vehicleCount") or interpreted.get("vehicleCount")
        if proposed and proposed > parent_c["vehicleCount"]:
            return _needs(interp, "fleet_increase_forbidden", missing=["vehicleCount"])
    if conflicts:
        return _needs(
            interp,
            "constraint_conflict",
            questions=[
                {
                    "field": c["field"],
                    "questionAr": "القيمة في الطلب مختلفة عن الخانة. نعتمد أنهي واحدة؟",
                    "options": [c["form"], c["goal"]],
                }
                for c in conflicts
            ],
            extra={"conflicts": conflicts},
        )
    if questions:
        return _needs(interp, "clarification_required", questions=questions)
    # Model-read values are only ever shown. They count once the admin sends them back as form values, so a
    # different reading on the next call can never slip into a confirmed plan.
    proposals = _proposals(suggested or {}, interp, values, interpreted)
    if proposals:
        return _needs(interp, "confirm_interpreted", extra={"interpreted": interpreted, "modelSuggested": proposals})
    if interpreted and not body.get("confirmInterpreted"):
        return _needs(interp, "confirm_interpreted", extra={"interpreted": interpreted})
    values.update(interpreted)
    missing = [f for f in HARD_FIELDS if values.get(f) in (None, "")]
    if missing:
        return _needs(interp, "missing_fields", missing=missing, extra={"interpreted": interpreted})
    return {
        "ok": True,
        "interp": interp,
        "district": values["district"],
        "serviceDate": values["serviceDate"],
        "constraints": {
            "vehicleCount": int(values["vehicleCount"]),
            "capacityKg": float(values["capacityKg"]),
            "depot": {"lat": float(values["depot"]["lat"]), "lng": float(values["depot"]["lng"])},
        },
        "confirmedFromGoal": sorted(interpreted),
    }


def _proposals(suggested: dict, interp, values: dict, interpreted: dict) -> dict:
    """Only fields that neither the form nor the rules filled, with the words they were read from."""
    out: dict = {}
    count = values.get("vehicleCount") or interpreted.get("vehicleCount")
    if count is None and "vehicleCount" in suggested:
        out["vehicleCount"] = suggested["vehicleCount"]
        count = suggested["vehicleCount"]["value"]
    if interp.capacity_kg is None and not values.get("capacityKg") and not interpreted.get("capacityKg"):
        each, total = suggested.get("capacityPerVehicleKg"), suggested.get("capacityTotalKg")
        if each and not total:
            out["capacityKg"] = each
        elif total and not each and count:
            out["capacityKg"] = {"value": round(total["value"] / count, 3), "quote": total["quote"]}
        if "capacityKg" in out and out["capacityKg"]["value"] > 5000:
            del out["capacityKg"]
    return out


def _needs(interp, reason: str, *, missing=None, questions=None, extra=None) -> dict:
    return {
        "ok": False,
        "interp": interp,
        "reasonCode": reason,
        "missingFields": missing or [],
        "questions": questions or [],
        **(extra or {}),
    }


# --- persistence -------------------------------------------------------------------------------


def _find_idempotent(db: Session, actor_id: str, key: str | None, req_hash: str) -> dict | None:
    if not key:
        return None
    run = db.query(AgentRun).filter(AgentRun.actor_id == actor_id, AgentRun.idempotency_key == key).first()
    if run is None:
        return None
    if run.request_hash != req_hash:
        raise HTTPException(409, "Idempotency-Key reused with a different request")
    return run.result


def _persist(
    ctx: RunContext,
    *,
    kind: str,
    status: str,
    source: str,
    reason: str | None,
    district: str | None,
    key: str | None,
    req_hash: str,
    request: dict,
    result: dict,
    parent_run_id: str | None = None,
) -> None:
    db = ctx.db
    now = _naive(_now())
    db.add(
        AgentRun(
            id=ctx.run_id,
            actor_id=ctx.actor_id,
            kind=kind,
            intent=ctx.intent,
            status=status,
            source=source,
            reason_code=reason,
            district=district,
            parent_run_id=parent_run_id,
            idempotency_key=key,
            request_hash=req_hash,
            request=request,
            result=result,
            trace=ctx.trace,
            usage=result.get("providerUsage"),
            created_at=now,
            completed_at=now,
        )
    )
    db.flush()
    for t in ctx.tasks:
        db.add(
            AgentTask(
                id=t["taskId"],
                run_id=ctx.run_id,
                parent_task_id=t["parentTaskId"],
                role=t["role"],
                status=t["status"],
                context_version=t["contextVersion"],
                provenance=t["provenance"],
                failure_code=t["failureCode"],
                result={"summaryAr": t.get("summaryAr"), "evidenceRefs": t["evidenceRefs"]},
                budget_used=None,
                created_at=now,
                completed_at=now,
            )
        )
    for m in ctx.messages:
        db.add(
            AgentMessage(
                id=m["messageId"],
                run_id=ctx.run_id,
                task_id=m["taskId"],
                sender=m["sender"],
                recipient=m["recipient"],
                message_type=m["messageType"],
                context_version=m["contextVersion"],
                snapshot_fingerprint=m["snapshotFingerprint"],
                evidence_refs=m["evidenceRefs"],
                body=m["body"],
                created_at=now,
            )
        )


def _run_response(
    ctx: RunContext, status: str, source: str, reason: str | None, *, plan=None, extra=None, required=None
) -> dict:
    return {
        "runId": ctx.run_id,
        "intent": ctx.intent,
        "status": status,
        "source": source,
        "reasonCode": reason,
        "missingFields": (extra or {}).pop("missingFields", []),
        "agents": public_agents(ctx, required or []),
        "tasks": public_tasks(ctx),
        "plan": plan,
        "trace": ctx.trace,
        "timing": {"elapsedMs": ctx.budget.public()["elapsedMs"]},
        "providerUsage": usage(ctx),
        **(extra or {}),
    }


def _plan_body(
    plan_id: str,
    lineage: str,
    revision: int,
    parent: AgentPlan | None,
    merged: dict,
    snap: Snapshot,
    pieces: dict,
    expires: datetime,
    simulation: bool = False,
    assumption: dict | None = None,
) -> dict:
    return {
        "planId": plan_id,
        "lineageId": lineage,
        "revision": revision,
        "parentPlanId": parent.id if parent else None,
        "district": merged["district"],
        "serviceDate": merged["serviceDate"],
        "constraints": merged["constraints"],
        "fleetSource": "scenario_input",
        "snapshot": {
            "takenAt": snap.taken_at,
            "fingerprint": snap.fingerprint,
            "eligibleCount": len(snap.candidates),
            "excluded": snap.excluded,
            "omittedCount": snap.omitted_count,
            "dateRule": "requests created up to the end of the service date (Africa/Cairo)",
        },
        "expiresAt": expires.isoformat(),
        "alternatives": [public_alternative(a) for a in pieces["alternatives"]],
        "selectedPolicy": None,
        "recommendedPolicy": DEFAULT_POLICY,
        "comparison": pieces["comparison"],
        "policyVersion": POLICY_VERSION,
        "summaryAr": pieces["summaryAr"],
        "summarySource": pieces["summarySource"],
        "distanceModel": "haversine",
        "approvalStatus": "simulation" if simulation else "draft",
        "approvalMeaning": "Approval records acceptance of a proposal only; it does not dispatch vehicles or change pickups.",
        "isSimulation": simulation,
        "assumption": assumption,
    }


def revision_comparison(parent: AgentPlan, body: dict, snap: Snapshot) -> dict:
    """Separate fleet-driven changes from changes caused by newly accepted/cancelled/added jobs."""
    old_snap = Snapshot.from_json(parent.snapshot)
    old_ids, new_ids = set(old_snap.by_id()), set(snap.by_id())
    out = {
        "parentPlanId": parent.id,
        "dataChanges": {"noLongerAvailable": sorted(old_ids - new_ids), "newlyEligible": sorted(new_ids - old_ids)},
        "byPolicy": [],
    }
    old_alts = {a["policy"]: a for a in parent.body["alternatives"] if a.get("status") == "valid"}
    for alt in body["alternatives"]:
        old = old_alts.get(alt["policy"])
        if alt.get("status") != "valid" or not old:
            continue
        served_old, served_new = set(old["served"]), set(alt["served"])
        out["byPolicy"].append(
            {
                "policy": alt["policy"],
                "nowDeferred": sorted((served_old - served_new) & new_ids),
                "nowServed": sorted(served_new - served_old),
                "servedCount": [old["totals"]["servedCount"], alt["totals"]["servedCount"]],
                "estimatedKg": [old["totals"]["estimatedKg"], alt["totals"]["estimatedKg"]],
                "distanceMeters": [old["totals"]["distanceMeters"], alt["totals"]["distanceMeters"]],
                "vehiclesUsed": [old["totals"]["vehiclesUsed"], alt["totals"]["vehiclesUsed"]],
            }
        )
    return out


# --- operations --------------------------------------------------------------------------------


async def create_run(
    db: Session,
    actor: dict,
    body: dict,
    key: str | None,
    provider: AgentProvider | None,
    parent: AgentPlan | None = None,
) -> dict:
    req_hash = request_hash({"body": body, "parent": parent.id if parent else None})
    cached = _find_idempotent(db, actor["sub"], key, req_hash)
    if cached is not None:
        return cached
    interp = interpret_goal(body.get("goal") or "", today=cairo_today())
    rule_intent = "collection_plan" if parent else classify(interp, actor["role"])
    ctx = RunContext(
        db=db,
        run_id=new_id("RUN"),
        actor_id=actor["sub"],
        actor_role=actor["role"],
        intent=rule_intent,
        request={"district": body.get("district")},
        budget=Budget(),
        provider=provider,
    )
    if parent is not None:
        ctx.context_version = (parent.revision or 1) + 1
        ctx.provenance["citybrain"] = "fallback"
        ctx.log("citybrain", "intent", intent="collection_plan", by="replan")
    else:
        ctx.intent = await coordinator_intent(ctx, body.get("goal") or "", rule_intent)
    required = PATHS[ctx.intent]["required"]

    if ctx.intent != "collection_plan":
        from app.agent.paths import run_non_collection

        return await run_non_collection(ctx, body, interp, key, req_hash)

    merged = merge_request(db, body, parent, ctx.suggested_fields)
    if not merged["ok"]:
        extra = {k: v for k, v in merged.items() if k not in {"ok", "interp", "reasonCode"}}
        extra["interpreted"] = extra.get("interpreted") or {
            k: v for k, v in interp.public().items() if v not in (None, False)
        }
        ctx.log("citybrain", "needs_input", reason=merged["reasonCode"])
        resp = _run_response(
            ctx, "needs_input", overall_source(ctx, []), merged["reasonCode"], extra=extra, required=required
        )
        _persist(
            ctx,
            kind="clarification",
            status="needs_input",
            source=resp["source"],
            reason=merged["reasonCode"],
            district=body.get("district") or (parent.district if parent else None),
            key=key,
            req_hash=req_hash,
            request=body,
            result=resp,
            parent_run_id=parent.run_id if parent else None,
        )
        db.commit()
        return resp

    ctx.constraints = merged["constraints"]
    ctx.request["district"] = merged["district"]
    ctx.snapshot = load_snapshot(db, merged["district"], merged["serviceDate"])
    outcome = await run_collection(ctx)
    source = overall_source(ctx, required)
    if outcome["status"] != "ok":
        status = outcome["status"]
        resp = _run_response(
            ctx,
            status,
            source,
            outcome["reasonCode"],
            required=required,
            extra={"conflicts": outcome.get("conflicts", [])},
        )
        _persist(
            ctx,
            kind="collection",
            status=status,
            source=source,
            reason=outcome["reasonCode"],
            district=merged["district"],
            key=key,
            req_hash=req_hash,
            request=body,
            result=resp,
            parent_run_id=parent.run_id if parent else None,
        )
        db.commit()
        return resp

    # Mandatory server gate before persistence, independent of what any role reported.
    for alt in ctx.alternatives.values():
        if alt.get("status") == "valid":
            try:
                validate_artifact(
                    ctx.snapshot, alt["artifact"], ctx.constraints["vehicleCount"], ctx.constraints["capacityKg"]
                )
            except PlanInvalid as exc:
                alt.update(status="invalid", reasonCode=exc.code)
    pieces = plan_pieces(ctx)
    plan_id = new_id("PLN")
    lineage = parent.lineage_id if parent else plan_id
    revision = (parent.revision + 1) if parent else 1
    expires = _now() + DRAFT_LIFETIME
    plan_body = _plan_body(plan_id, lineage, revision, parent, merged, ctx.snapshot, pieces, expires)
    if parent is not None:
        plan_body["revisionComparison"] = revision_comparison(parent, plan_body, ctx.snapshot)
    plan_body["confirmedFromGoal"] = merged["confirmedFromGoal"]
    annotate_history(db, plan_body)
    status = "ready" if source == "model" else "degraded"
    reason = None if source == "model" else ("deterministic_fallback" if source == "fallback" else "mixed_provenance")
    resp = _run_response(ctx, status, source, reason, plan=plan_body, required=required)
    _persist(
        ctx,
        kind="collection",
        status=status,
        source=source,
        reason=reason,
        district=merged["district"],
        key=key,
        req_hash=req_hash,
        request=body,
        result=resp,
        parent_run_id=parent.run_id if parent else None,
    )
    if parent is not None:
        # Conditional transition: only a current draft can be superseded; approved history stays approved.
        db.execute(
            update(AgentPlan)
            .where(AgentPlan.id == parent.id, AgentPlan.status == "draft", AgentPlan.version == parent.version)
            .values(status="superseded", version=AgentPlan.version + 1)
        )
    db.add(
        AgentPlan(
            id=plan_id,
            run_id=ctx.run_id,
            lineage_id=lineage,
            revision=revision,
            parent_plan_id=parent.id if parent else None,
            district=merged["district"],
            service_date=merged["serviceDate"],
            is_simulation=False,
            status="draft",
            snapshot_fingerprint=ctx.snapshot.fingerprint,
            snapshot=ctx.snapshot.to_json(),
            body=plan_body,
            artifact_hashes={
                a["policy"]: a["artifactHash"] for a in ctx.alternatives.values() if a.get("status") == "valid"
            },
            expires_at=_naive(expires),
            version=1,
            created_at=_naive(_now()),
        )
    )
    db.commit()
    return resp


def get_plan(db: Session, plan_id: str) -> AgentPlan:
    plan = db.get(AgentPlan, plan_id)
    if plan is None:
        raise HTTPException(404, "plan not found")
    return plan


def plan_view(plan: AgentPlan) -> dict:
    body = dict(plan.body)
    body["approvalStatus"] = plan.status
    body["selectedPolicy"] = plan.selected_policy
    body["decidedAt"] = plan.decided_at.isoformat() if plan.decided_at else None
    body["decisionComment"] = plan.decision_comment
    return body


async def replan(db: Session, actor: dict, plan_id: str, body: dict, key: str | None, provider) -> dict:
    parent = get_plan(db, plan_id)
    if parent.is_simulation:
        raise HTTPException(409, "simulations cannot be replanned; run a scenario's 'prepare for review' instead")
    latest = (
        db.query(AgentPlan)
        .filter(AgentPlan.lineage_id == parent.lineage_id, AgentPlan.is_simulation.is_(False))
        .order_by(AgentPlan.revision.desc())
        .first()
    )
    if latest is not None and latest.id != parent.id:
        raise HTTPException(409, "plan revision is superseded")
    return await create_run(db, actor, body, key, provider, parent=parent)


def approve(db: Session, actor: dict, plan_id: str, body: dict, key: str | None) -> dict:
    plan = get_plan(db, plan_id)
    if key and plan.decision_key == key:
        if plan.status == "approved" and plan.selected_policy == body["selectedPolicy"]:
            return {"plan": plan_view(plan), "replayed": True}
        raise HTTPException(409, "Idempotency-Key reused with a different decision")
    if plan.is_simulation:
        raise HTTPException(409, "simulations cannot be approved")
    if plan.status != "draft":
        raise HTTPException(409, f"plan is {plan.status}")
    if plan.revision != body["expectedRevision"]:
        raise HTTPException(409, "revision mismatch")
    if _aware(plan.expires_at) < _now():
        raise HTTPException(409, "plan expired; replan with fresh data")
    if plan.snapshot_fingerprint != body["snapshotFingerprint"]:
        raise HTTPException(409, "snapshot mismatch")
    expected_hash = (plan.artifact_hashes or {}).get(body["selectedPolicy"])
    if expected_hash is None or expected_hash != body["artifactHash"]:
        raise HTTPException(409, "artifact hash mismatch")
    snap = Snapshot.from_json(plan.snapshot)
    alt = next(a for a in plan.body["alternatives"] if a["policy"] == body["selectedPolicy"])
    stale = snapshot_still_fresh(db, snap, alt["served"])
    if stale:
        raise HTTPException(409, {"detail": "pickups changed since planning", "stalePickupIds": stale})
    now = _naive(_now())
    result = db.execute(
        update(AgentPlan)
        .where(AgentPlan.id == plan.id, AgentPlan.status == "draft", AgentPlan.version == plan.version)
        .values(
            status="approved",
            selected_policy=body["selectedPolicy"],
            decided_by=actor["sub"],
            decided_at=now,
            decision_key=key,
            version=AgentPlan.version + 1,
        )
    )
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "plan changed concurrently")
    db.commit()
    db.refresh(plan)
    return {"plan": plan_view(plan), "replayed": False}


def reject(db: Session, actor: dict, plan_id: str, body: dict) -> dict:
    plan = get_plan(db, plan_id)
    if plan.is_simulation or plan.status != "draft":
        raise HTTPException(409, f"plan is {plan.status}")
    if plan.revision != body["expectedRevision"]:
        raise HTTPException(409, "revision mismatch")
    result = db.execute(
        update(AgentPlan)
        .where(AgentPlan.id == plan.id, AgentPlan.status == "draft", AgentPlan.version == plan.version)
        .values(
            status="rejected",
            decided_by=actor["sub"],
            decided_at=_naive(_now()),
            decision_comment=(body.get("comment") or None),
            version=AgentPlan.version + 1,
        )
    )
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "plan changed concurrently")
    db.commit()
    db.refresh(plan)
    return {"plan": plan_view(plan)}


async def explain(db: Session, actor: dict, plan_id: str, body: dict, provider) -> dict:
    """One provider call at most; a follow-up cannot dispatch, replan or change approval."""
    plan = get_plan(db, plan_id)
    policy = body["policy"]
    pickup_id = body.get("pickupId")
    if pickup_id is None:
        alt = next((a for a in plan.body["alternatives"] if a["policy"] == policy and a.get("status") == "valid"), None)
        if alt is None:
            raise HTTPException(404, "policy not available in this plan")
        pickup_id = alt.get("oldestDeferredId")
        if pickup_id is None:
            return {
                "planId": plan.id,
                "policy": policy,
                "textAr": "مفيش طلبات متأجلة في الخطة دي.",
                "source": "template",
                "facts": None,
                "role": "citybrain",
                "generatedAt": _now().isoformat(),
            }
    facts = deferral_facts(plan.body, policy, pickup_id)
    if facts is None:
        # Outside the authorized plan: no household details, not even whether the id exists.
        raise HTTPException(404, "pickup is not part of this plan")
    text, source, failure = template_deferral(facts), "template", None
    if provider is not None:
        budget = Budget(deadline_s=6.0, max_model_calls=1, max_tool_calls=0, max_solves=0, max_tasks=0)
        try:
            budget.use_model("citybrain")
            out = await provider.complete_json(
                "explanation",
                "Explain why this pickup is deferred using only the slots and facts.",
                {"facts": {k: v for k, v in facts.items()}, "allowedSlots": sorted(facts)},
                5.0,
            )
            rendered = render_generated(out, facts)
            if rendered:
                text, source = rendered, "model"
            else:
                failure = "rejected_generation"
        except ProviderFailure as exc:
            failure = exc.code
    return {
        "planId": plan.id,
        "revision": plan.revision,
        "policy": policy,
        "pickupId": pickup_id,
        "textAr": text,
        "source": source,
        "model": getattr(provider, "models_used", [None])[-1]
        if source == "model" and getattr(provider, "models_used", None)
        else None,
        "fallbackReason": failure,
        "facts": facts,
        "evidenceIds": facts["evidenceIds"],
        "role": "citybrain",
        "planSource": plan.body.get("summarySource"),
        "generatedAt": _now().isoformat(),
    }


__all__ = [
    "approve",
    "create_run",
    "explain",
    "get_plan",
    "merge_request",
    "plan_view",
    "reject",
    "replan",
    "run_specialist",
    "start_task",
]
