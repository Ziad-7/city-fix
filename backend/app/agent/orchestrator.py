"""Server-controlled dispatcher for CityBrain, CityOps, CityCycle and FixFirst.

Only CityBrain delegates (depth one). Specialists choose tools from their own allowlist; the server
validates every action, enforces dependencies and the shared budget, runs mandatory validation, and
records a redacted trace. Model output never becomes a canonical number.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.agent import PROMPT_VERSION
from app.agent.arabic import normalize
from app.agent.budget import Budget, BudgetExhausted
from app.agent.comparison import SolveCache, public_alternative
from app.agent.context import Snapshot
from app.agent.explanations import BANNED, template_comparison
from app.agent.intent import PATHS, allowed_intents
from app.agent.provider import AgentProvider, ProviderFailure
from app.agent.schemas import AgentResult, ModelAction
from app.agent.tools import ROLE_TOOLS, ToolRejected, comparison_of, execute


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12].upper()}"


class StaleResult(ValueError):
    """A result from another run, an older context version, or an already-terminal task."""


@dataclass
class RunContext:
    db: Session
    run_id: str
    actor_id: str
    actor_role: str
    intent: str
    request: dict
    budget: Budget
    provider: AgentProvider | None
    constraints: dict = field(default_factory=dict)
    snapshot: Snapshot | None = None
    context_version: int = 1
    tool_seen: dict = field(default_factory=dict)
    evidence: dict = field(default_factory=dict)
    alternatives: dict = field(default_factory=dict)
    solve_cache: SolveCache = field(default_factory=SolveCache)
    trace: list = field(default_factory=list)
    tasks: list = field(default_factory=list)
    messages: list = field(default_factory=list)
    provenance: dict = field(default_factory=dict)
    suggested_fields: dict = field(default_factory=dict)
    accepted: set = field(default_factory=set)

    def log(self, role: str, event: str, **safe: Any) -> None:
        self.trace.append({"at": round(self.budget.public()["elapsedMs"]), "role": role, "event": event, **safe})


# --- tasks and messages ------------------------------------------------------------------------


def start_task(ctx: RunContext, role: str, objective: str, parent: dict | None = None, kind: str = "task") -> dict:
    ctx.budget.use_task()
    task = {
        "taskId": new_id("TSK"),
        "parentTaskId": parent["taskId"] if parent else None,
        "role": role,
        "status": "running",
        "contextVersion": ctx.context_version,
        "objective": objective,
        "dependsOn": [t["taskId"] for t in ctx.tasks if t["status"] == "completed"],
        "provenance": "fallback",
        "failureCode": None,
        "evidenceRefs": [],
        "startedMs": ctx.budget.public()["elapsedMs"],
    }
    ctx.tasks.append(task)
    ctx.messages.append(
        {
            "messageId": new_id("MSG"),
            "taskId": task["taskId"],
            "sender": "citybrain",
            "recipient": role,
            "messageType": kind,
            "contextVersion": ctx.context_version,
            "snapshotFingerprint": ctx.snapshot.fingerprint if ctx.snapshot else None,
            "evidenceRefs": [],
            "body": {"objective": objective},
        }
    )
    ctx.log("citybrain", "delegate", recipient=role, taskId=task["taskId"], kind=kind)
    return task


def accept_result(ctx: RunContext, task: dict, result: AgentResult, run_id: str | None = None) -> None:
    """Accept at most one terminal result per task, only for this run and context version."""
    if (run_id or ctx.run_id) != ctx.run_id:
        raise StaleResult("wrong_run")
    if result.task_id != task["taskId"] or result.role != task["role"]:
        raise StaleResult("wrong_task")
    if result.context_version != ctx.context_version or task["contextVersion"] != ctx.context_version:
        raise StaleResult("stale_context")
    if task["taskId"] in ctx.accepted or task["status"] not in {"running", "pending"}:
        raise StaleResult("duplicate_result")
    unknown = set(result.evidence_refs) - set(ctx.evidence)
    if unknown:
        raise StaleResult("unknown_evidence")
    ctx.accepted.add(task["taskId"])
    task.update(
        status=result.status,
        provenance=result.provenance,
        failureCode=result.failure_code,
        evidenceRefs=result.evidence_refs,
        summaryAr=result.summary_ar,
        missingFields=result.missing_fields,
        warnings=result.warnings,
        finishedMs=ctx.budget.public()["elapsedMs"],
    )
    ctx.messages.append(
        {
            "messageId": new_id("MSG"),
            "taskId": task["taskId"],
            "sender": task["role"],
            "recipient": "citybrain",
            "messageType": "result",
            "contextVersion": ctx.context_version,
            "snapshotFingerprint": ctx.snapshot.fingerprint if ctx.snapshot else None,
            "evidenceRefs": result.evidence_refs,
            "body": {"status": result.status, "summaryAr": result.summary_ar, "warnings": result.warnings},
        }
    )
    ctx.log(task["role"], "result", taskId=task["taskId"], status=result.status, provenance=result.provenance)


# --- generic specialist loop -------------------------------------------------------------------


def _model_context(ctx: RunContext, role: str, history: list[dict], required: list[dict]) -> dict:
    """Minimized context. ``history`` holds the role's own calls, including rejected ones, so it can adapt."""
    base = {
        "intent": ctx.intent,
        "allowedTools": sorted(ROLE_TOOLS[role]),
        "constraints": ctx.constraints,
        "observations": history[-5:],
        "requiredNext": required,
        "remainingToolCalls": ctx.budget.max_tool_calls - ctx.budget.tool_calls,
    }
    if role == "cityops" and ctx.snapshot:
        base["snapshot"] = ctx.snapshot.model_view()
    if role == "citycycle" and ctx.snapshot:
        base["eligibleIds"] = [c.id for c in ctx.snapshot.candidates]
    if role == "fixfirst":
        base["citizenText"] = ctx.request.get("text", "")[:1000]
        base["hasPin"] = bool(ctx.request.get("pin"))
    return base


async def run_specialist(ctx: RunContext, task: dict, required: list[tuple[str, dict, Any]]) -> dict:
    """Let the model pick tools (if a provider is configured), then guarantee required evidence.

    ``required`` holds (tool, default_args, satisfied_predicate). A predicate returning True means
    the model's own calls already produced that evidence. Missing evidence is produced by the server
    deterministically and the role's provenance drops to mixed/fallback accordingly.
    """
    role = task["role"]
    observations: list[dict] = []
    history: list[dict] = []
    model_steps = 0
    model_summary: str | None = None
    needs_input: list[str] = []
    rejected: list[str] = []
    finish_args: dict = {}
    if ctx.provider is not None:
        for _ in range(ctx.budget.role_caps.get(role, 0)):
            try:
                ctx.budget.use_model(role)
                missing = [{"tool": t, "args": a} for t, a, satisfied in required if not satisfied(ctx)]
                raw = await ctx.provider.complete_json(
                    role,
                    task["objective"],
                    _model_context(ctx, role, history, missing),
                    min(8.0, ctx.budget.remaining_s()),
                )
                action = ModelAction.model_validate(raw)
            except ProviderFailure as exc:
                ctx.log(role, "provider_failure", code=exc.code)
                task["failureCode"] = exc.code
                break
            except BudgetExhausted as exc:
                ctx.log(role, "budget_exhausted", what=exc.what)
                break
            except ValidationError:
                ctx.log(role, "invalid_model_output")
                task["failureCode"] = "invalid_model_output"
                break
            if action.action == "delegate_task":
                rejected.append("specialist_cannot_delegate")
                ctx.log(role, "rejected_action", code="specialist_cannot_delegate")
                history.append({"action": "delegate_task", "rejected": "specialist_cannot_delegate"})
                continue
            if action.action == "finish":
                model_summary = action.summary_ar
                finish_args = action.args
                ctx.log(role, "finish")
                break
            if action.action == "request_input":
                needs_input = [
                    f
                    for f in action.missing_fields
                    if f
                    in {"district", "serviceDate", "vehicleCount", "capacityKg", "depot", "location", "description"}
                ]
                finish_args = action.args
                ctx.log(role, "request_input", fields=needs_input)
                break
            try:
                obs = await execute(ctx, role, action.tool or "", action.args)
            except ToolRejected as exc:
                rejected.append(exc.code)
                ctx.log(role, "rejected_tool", tool=(action.tool or "")[:40], code=exc.code)
                history.append({"tool": (action.tool or "")[:40], "args": action.args, "rejected": exc.code})
                continue
            except BudgetExhausted as exc:
                ctx.log(role, "budget_exhausted", what=exc.what)
                break
            model_steps += 1
            observations.append(obs)
            history.append({"tool": action.tool, "args": action.args, "result": obs})
            ctx.log(role, "tool", tool=action.tool, evidenceId=obs["evidenceId"])
    substituted = False
    for tool, args, satisfied in required:
        if satisfied(ctx):
            continue
        try:
            obs = await execute(ctx, role, tool, args)
        except ToolRejected as exc:
            ctx.log(role, "required_tool_failed", tool=tool, code=exc.code)
            return {
                "observations": observations,
                "provenance": "fallback",
                "failed": exc.code,
                "summary": None,
                "needsInput": needs_input,
                "rejected": rejected,
                "finishArgs": finish_args,
            }
        except BudgetExhausted as exc:
            return {
                "observations": observations,
                "provenance": "fallback",
                "failed": f"budget_{exc.what}",
                "summary": None,
                "needsInput": needs_input,
                "rejected": rejected,
                "finishArgs": finish_args,
            }
        substituted = True
        observations.append(obs)
        ctx.log(role, "tool", tool=tool, evidenceId=obs["evidenceId"], by="server")
    if model_steps and not substituted:
        provenance = "model"
    elif model_steps or (model_summary and ctx.provider is not None):
        provenance = "mixed"
    else:
        provenance = "fallback"
    return {
        "observations": observations,
        "provenance": provenance,
        "failed": None,
        "summary": model_summary,
        "needsInput": needs_input,
        "rejected": rejected,
        "finishArgs": finish_args,
    }


def _evidence(observations: list[dict]) -> list[str]:
    return sorted({o["evidenceId"] for o in observations})


def _unsupported(text: str | None) -> bool:
    return bool(text and BANNED.search(text))


# --- CityBrain intent proposal -----------------------------------------------------------------


def verified_fields(raw: Any, goal: str) -> dict[str, dict]:
    """Keep model-read values only when they quote the admin's own words and are in range."""
    out: dict[str, dict] = {}
    said = normalize(goal)
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        name, value, quote = item.get("field"), item.get("value"), item.get("quote")
        if not isinstance(quote, str) or len(normalize(quote)) < 3 or normalize(quote) not in said:
            continue
        if isinstance(value, str):
            try:
                value = float(normalize(value))
            except ValueError:
                continue
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            continue
        if name == "vehicleCount" and 1 <= value <= 20 and float(value).is_integer():
            out[name] = {"value": int(value), "quote": quote.strip()}
        elif name in {"capacityPerVehicleKg", "capacityTotalKg"} and 0 < value <= 100_000:
            out[name] = {"value": float(value), "quote": quote.strip()}
    return out


async def coordinator_intent(ctx: RunContext, goal: str, deterministic_intent: str) -> str:
    """CityBrain may propose an intent; the dispatcher accepts it only if allowed for the actor."""
    allowed = allowed_intents(ctx.actor_role)
    if ctx.provider is None:
        ctx.provenance["citybrain"] = "fallback"
        ctx.log("citybrain", "intent", intent=deterministic_intent, by="rule")
        return deterministic_intent
    try:
        ctx.budget.use_model("citybrain")
        raw = await ctx.provider.complete_json(
            "citybrain",
            "Choose the intent and the first specialist.",
            {"goal": goal[:500], "allowedIntents": allowed, "ruleIntent": deterministic_intent},
            min(6.0, ctx.budget.remaining_s()),
        )
        action = ModelAction.model_validate(raw)
        proposed = action.args.get("intent") if action.action == "delegate_task" else None
        if proposed not in allowed:
            raise ValueError("intent_not_allowed")
        required = PATHS[proposed]["required"]
        if required and action.recipient != required[0]:
            raise ValueError("wrong_first_specialist")
    except (ProviderFailure, BudgetExhausted, ValidationError, ValueError) as exc:
        code = getattr(exc, "code", None) or getattr(exc, "what", None) or str(exc)[:40]
        ctx.log("citybrain", "intent_fallback", code=code)
        ctx.provenance["citybrain"] = "fallback"
        return deterministic_intent
    if proposed != deterministic_intent:
        ctx.log("citybrain", "intent_disagreement", proposed=proposed, rule=deterministic_intent)
    ctx.suggested_fields = verified_fields(action.args.get("fields"), goal)
    ctx.provenance["citybrain"] = "model"
    ctx.log("citybrain", "intent", intent=proposed, by="model")
    return proposed


# --- collection path ---------------------------------------------------------------------------


def _alt_ok(policy: str):
    def check(ctx: RunContext) -> bool:
        alt = ctx.alternatives.get(policy)
        return (
            bool(alt)
            and alt.get("artifact", {}).get("constraints", {}).get("vehicleCount") == ctx.constraints["vehicleCount"]
            and alt["artifact"]["constraints"]["capacityKg"] == ctx.constraints["capacityKg"]
        )

    return check


def _seen(tool: str):
    return lambda ctx: any(k[0] == tool for k in ctx.tool_seen)


async def run_collection(ctx: RunContext) -> dict:
    """CityBrain -> CityOps -> CityCycle -> CityBrain. Returns plan body pieces and run status."""
    snap = ctx.snapshot
    assert snap is not None
    # CityOps: assess operations and the eligible snapshot.
    ops_task = start_task(ctx, "cityops", "Assess eligible pickups, data gaps and scenario capacity for the scope.")
    ops = await run_specialist(
        ctx,
        ops_task,
        [
            ("list_eligible_pickups", {}, _seen("list_eligible_pickups")),
            ("assess_collection_constraints", {}, _seen("assess_collection_constraints")),
        ],
    )
    ops_status = "failed" if ops["failed"] else "completed"
    accept_result(
        ctx,
        ops_task,
        AgentResult(
            taskId=ops_task["taskId"],
            role="cityops",
            status=ops_status,
            contextVersion=ctx.context_version,
            summaryAr="" if _unsupported(ops["summary"]) else (ops["summary"] or ""),
            warnings=next((o.get("warnings", []) for o in ops["observations"] if "warnings" in o), []),
            evidenceRefs=_evidence(ops["observations"]),
            provenance="model" if ops["provenance"] == "model" else "fallback",
            failureCode=ops["failed"],
        ),
    )
    ctx.provenance["cityops"] = ops["provenance"]
    if ops["failed"]:
        return {"status": "failed", "reasonCode": f"cityops_{ops['failed']}"}
    eligible_ids = set(next(o["eligibleIds"] for o in ops["observations"] if "eligibleIds" in o))

    # CityCycle: build both policy previews from the CityOps snapshot and validate them.
    cyc_task = start_task(ctx, "citycycle", "Preview oldest-first and smallest-first plans, then validate both.")
    required = []
    for policy in ("oldest_first", "smallest_first"):
        required.append(("preview_collection_routes", {"policy": policy}, _alt_ok(policy)))
    # Mandatory validation is a server gate (validate_artifact inside every preview and again before
    # persistence), not an optional model tool, so a model cannot spend the budget it needs.
    cyc = await run_specialist(ctx, cyc_task, required)
    # CityBrain reconciliation: server facts and confirmed constraints take precedence.
    conflicts = []
    for alt in ctx.alternatives.values():
        if alt.get("status") == "valid" and set(alt["served"]) - eligible_ids:
            conflicts.append(
                {"reasonCode": "pickup_not_eligible", "evidence": sorted(set(alt["served"]) - eligible_ids)}
            )
    if _unsupported(cyc["summary"]):
        conflicts.append({"reasonCode": "unsupported_claim", "evidence": [f"task:{cyc_task['taskId']}"]})
    status = "failed" if cyc["failed"] else ("blocked" if conflicts else "completed")
    accept_result(
        ctx,
        cyc_task,
        AgentResult(
            taskId=cyc_task["taskId"],
            role="citycycle",
            status=status,
            contextVersion=ctx.context_version,
            summaryAr="" if _unsupported(cyc["summary"]) else (cyc["summary"] or ""),
            evidenceRefs=_evidence(cyc["observations"]),
            provenance="model" if cyc["provenance"] == "model" else "fallback",
            failureCode=cyc["failed"] or (conflicts[0]["reasonCode"] if conflicts else None),
        ),
    )
    ctx.provenance["citycycle"] = cyc["provenance"]
    if conflicts:
        ctx.log("citybrain", "conflict", codes=[c["reasonCode"] for c in conflicts])
        resolved = await _correction_round(ctx, cyc_task, conflicts, eligible_ids)
        if not resolved:
            return {"status": "needs_input", "reasonCode": "unresolved_conflict", "conflicts": conflicts}
    if cyc["failed"]:
        return {"status": "failed", "reasonCode": f"citycycle_{cyc['failed']}"}
    valid = [p for p, a in ctx.alternatives.items() if a.get("status") == "valid" and _alt_ok(p)(ctx)]
    if not valid:
        codes = sorted({a.get("reasonCode") or "invalid" for a in ctx.alternatives.values()})
        return {"status": "failed", "reasonCode": codes[0] if codes else "no_valid_plan"}
    return {"status": "ok", "conflicts": conflicts}


async def _correction_round(ctx: RunContext, prior: dict, conflicts: list[dict], eligible_ids: set) -> bool:
    """One bounded correction task to CityCycle; a new linked task, never a rewrite of the old result."""
    try:
        ctx.budget.use_correction()
        task = start_task(
            ctx,
            "citycycle",
            "Correct the proposal: " + ",".join(c["reasonCode"] for c in conflicts),
            parent=prior,
            kind="correction",
        )
    except BudgetExhausted:
        return False
    # Drop artifacts that conflict with server facts, then rebuild from tools.
    for p in list(ctx.alternatives):
        alt = ctx.alternatives[p]
        if alt.get("status") == "valid" and set(alt["served"]) - eligible_ids:
            del ctx.alternatives[p]
    out = await run_specialist(
        ctx,
        task,
        [("preview_collection_routes", {"policy": p}, _alt_ok(p)) for p in ("oldest_first", "smallest_first")],
    )
    still = _unsupported(out["summary"]) or any(
        a.get("status") == "valid" and set(a["served"]) - eligible_ids for a in ctx.alternatives.values()
    )
    accept_result(
        ctx,
        task,
        AgentResult(
            taskId=task["taskId"],
            role="citycycle",
            status="blocked" if still or out["failed"] else "completed",
            contextVersion=ctx.context_version,
            summaryAr="" if _unsupported(out["summary"]) else (out["summary"] or ""),
            evidenceRefs=_evidence(out["observations"]),
            provenance="model" if out["provenance"] == "model" else "fallback",
            failureCode="unresolved_conflict" if still else out["failed"],
        ),
    )
    return not still and not out["failed"]


def overall_source(ctx: RunContext, roles: list[str]) -> str:
    values = [ctx.provenance.get(r, "fallback") for r in ["citybrain", *roles]]
    if all(v == "model" for v in values):
        return "model"
    if any(v in {"model", "mixed"} for v in values):
        return "mixed"
    return "fallback"


def plan_pieces(ctx: RunContext) -> dict:
    alts = [ctx.alternatives[p] for p in ("oldest_first", "smallest_first") if p in ctx.alternatives]
    return {
        "alternatives": alts,
        "comparison": comparison_of(ctx),
        "summaryAr": template_comparison({"alternatives": alts, "comparison": comparison_of(ctx)}),
        "summarySource": "template",
    }


def public_tasks(ctx: RunContext) -> list[dict]:
    keep = (
        "taskId",
        "parentTaskId",
        "role",
        "status",
        "contextVersion",
        "dependsOn",
        "provenance",
        "failureCode",
        "evidenceRefs",
        "summaryAr",
        "warnings",
        "startedMs",
        "finishedMs",
    )
    return [{k: t.get(k) for k in keep} for t in ctx.tasks]


def public_agents(ctx: RunContext, required: list[str]) -> list[dict]:
    out = [{"role": "citybrain", "participated": True, "provenance": ctx.provenance.get("citybrain", "fallback")}]
    for role in ("cityops", "citycycle", "fixfirst"):
        ran = any(t["role"] == role for t in ctx.tasks)
        if ran or role in required:
            out.append(
                {
                    "role": role,
                    "participated": ran,
                    "required": role in required,
                    "provenance": ctx.provenance.get(role, "fallback") if ran else None,
                }
            )
    return out


def usage(ctx: RunContext) -> dict:
    data = ctx.budget.public()
    data["provider"] = getattr(ctx.provider, "name", None)
    data["model"] = getattr(ctx.provider, "model", None)
    data["modelsUsed"] = list(getattr(ctx.provider, "models_used", []))
    data["promptVersion"] = PROMPT_VERSION
    data["solverCalls"] = ctx.solve_cache.calls
    return data


__all__ = [
    "RunContext",
    "StaleResult",
    "accept_result",
    "coordinator_intent",
    "new_id",
    "overall_source",
    "plan_pieces",
    "public_agents",
    "public_alternative",
    "public_tasks",
    "run_collection",
    "run_specialist",
    "start_task",
    "usage",
]

_ = time  # monotonic timing lives in Budget
