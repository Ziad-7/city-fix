"""Per-role tool registry: allowlists, argument validation and safe projections.

Tools are read-only. Plan persistence and approval are server operations, never model tools.
"""

from __future__ import annotations

import asyncio
from typing import Any

from app.agent.budget import BudgetExhausted
from app.agent.comparison import build_alternative, compare
from app.agent.policies import POLICIES
from app.agent.validation import PlanInvalid, validate_artifact

ROLE_TOOLS: dict[str, frozenset[str]] = {
    "citybrain": frozenset(),
    "cityops": frozenset(
        {"inspect_operations", "list_eligible_pickups", "assess_collection_constraints", "get_citypulse_context"}
    ),
    "citycycle": frozenset({"preview_collection_routes", "validate_collection_plan"}),
    "fixfirst": frozenset({"triage_report", "find_nearby_reports"}),
}
ALL_TOOLS = frozenset().union(*ROLE_TOOLS.values())


class ToolRejected(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def check_allowed(role: str, tool: str | None) -> str:
    if not tool or tool not in ALL_TOOLS:
        raise ToolRejected("unknown_tool")
    if tool not in ROLE_TOOLS.get(role, frozenset()):
        raise ToolRejected("tool_not_allowed_for_role")
    return tool


def _strict_args(args: Any, allowed: set[str]) -> dict:
    if not isinstance(args, dict):
        raise ToolRejected("malformed_args")
    extra = set(args) - allowed
    if extra:
        raise ToolRejected("extra_args")
    return args


async def execute(ctx, role: str, tool: str, args: Any) -> dict:
    """Validate and run one tool for ``role`` inside the run's scope. Returns a bounded observation."""
    check_allowed(role, tool)
    key = (tool, repr(sorted((args or {}).items())) if isinstance(args, dict) else repr(args))
    if ctx.tool_seen.get(key, 0) >= 1 and tool != "validate_collection_plan":
        raise ToolRejected("repeated_call")
    ctx.budget.use_tool()
    ctx.tool_seen[key] = ctx.tool_seen.get(key, 0) + 1
    handler = _HANDLERS[tool]
    obs = await handler(ctx, args or {})
    ctx.evidence[obs["evidenceId"]] = tool
    return obs


async def _list_eligible(ctx, args) -> dict:
    _strict_args(args, set())
    snap = ctx.snapshot
    view = snap.model_view()
    return {
        "evidenceId": f"snap:{snap.fingerprint[:12]}",
        "eligibleIds": [c.id for c in snap.candidates],
        "eligibleCount": len(snap.candidates),
        "excluded": view["excluded"],
        "omittedCount": snap.omitted_count,
        "items": view["eligible"],
    }


async def _assess(ctx, args) -> dict:
    _strict_args(args, set())
    snap = ctx.snapshot
    c = ctx.constraints
    demand_g = sum(x.grams for x in snap.candidates)
    capacity_g = int(c["vehicleCount"] * c["capacityKg"] * 1000)
    warnings = []
    if demand_g > capacity_g:
        warnings.append("demand_exceeds_scenario_capacity")
    if snap.omitted_count:
        warnings.append("candidate_limit_reached")
    if not snap.candidates:
        warnings.append("no_eligible_pickups")
    over = [x.id for x in snap.candidates if x.grams > c["capacityKg"] * 1000]
    if over:
        warnings.append("request_exceeds_single_vehicle")
    return {
        "evidenceId": f"assess:{snap.fingerprint[:12]}",
        "demandKg": round(demand_g / 1000, 3),
        "scenarioCapacityKg": round(capacity_g / 1000, 3),
        "oldestAgeDays": round(max((x.age_days for x in snap.candidates), default=0), 1),
        "dataGaps": sorted({e["reason"] for e in snap.excluded}),
        "warnings": warnings,
        "fleetSource": "scenario_input",  # the planner never reads live fleet availability
    }


async def _inspect_operations(ctx, args) -> dict:
    _strict_args(args, set())
    from app.agent.operations_data import operations_overview

    data = operations_overview(ctx.db, ctx.request.get("district"))
    return {"evidenceId": f"ops:{data['fingerprint'][:12]}", **data}


async def _citypulse(ctx, args) -> dict:
    _strict_args(args, set())
    from app.logic.citypulse import citypulse

    data = await asyncio.to_thread(citypulse, ctx.db, {"role": "admin"})
    total = data["volume"]["total"]
    return {
        "evidenceId": f"pulse:{data['version']}",
        "available": True,
        "scope": data["scope"],
        "nextWeekReports": {k: total[k] for k in ("status", "expected", "low", "high", "weeks")},
        "aboveExpected": [c["categoryId"] for c in data["volume"]["categories"] if c["aboveExpected"]],
        "dueDateRisk": data["sla"]["byLevel"],
        "growingHotspots": sum(1 for h in data["hotspots"] if h["growing"]),
        "binsFillingSoon": len(data["bins"]["fillingSoon"]),
        "note": "Forecasts are optional context and cannot create routable pickups.",
    }


async def _preview(ctx, args) -> dict:
    args = _strict_args(args, {"policy", "vehicleCount", "capacityKg", "pickupIds"})
    policy = args.get("policy", "oldest_first")
    if policy not in POLICIES:
        raise ToolRejected("unknown_policy")
    c = ctx.constraints
    vehicles = args.get("vehicleCount", c["vehicleCount"])
    capacity = args.get("capacityKg", c["capacityKg"])
    if not isinstance(vehicles, int) or isinstance(vehicles, bool) or vehicles < 1 or vehicles > c["vehicleCount"]:
        raise ToolRejected("inflated_constraint")
    if not isinstance(capacity, (int, float)) or capacity <= 0 or capacity > c["capacityKg"]:
        raise ToolRejected("inflated_constraint")
    if "pickupIds" in args:
        ids = args["pickupIds"]
        if not isinstance(ids, list) or set(ids) - set(ctx.snapshot.by_id()):
            raise ToolRejected("out_of_snapshot_id")
    try:
        alt = await asyncio.to_thread(
            build_alternative, ctx.snapshot, policy, vehicles, float(capacity), c["depot"], ctx.solve_cache, ctx.budget
        )
    except BudgetExhausted as exc:
        raise ToolRejected(f"budget_{exc.what}") from exc
    ctx.alternatives[policy] = alt
    summary = {k: alt.get(k) for k in ("policy", "status", "reasonCode", "solverReused", "solverDroppedCount")}
    if alt.get("status") == "valid":
        summary["totals"] = alt["totals"]
        summary["deferredIds"] = [d["pickupId"] for d in alt["deferred"]]
        summary["evidenceId"] = f"plan:{alt['artifactHash'][:12]}"
    else:
        summary["evidenceId"] = f"plan:{policy}:{alt.get('status')}"
    return summary


async def _validate(ctx, args) -> dict:
    args = _strict_args(args, {"policy"})
    policy = args.get("policy", "oldest_first")
    alt = ctx.alternatives.get(policy)
    if not alt or alt.get("status") != "valid":
        return {"evidenceId": f"val:{policy}:missing", "valid": False, "reasonCode": "no_artifact"}
    c = ctx.constraints
    try:
        totals = validate_artifact(ctx.snapshot, alt["artifact"], c["vehicleCount"], c["capacityKg"])
    except PlanInvalid as exc:
        return {"evidenceId": f"val:{policy}:invalid", "valid": False, "reasonCode": exc.code}
    return {"evidenceId": f"val:{alt['artifactHash'][:12]}", "valid": True, "totals": totals}


async def _triage(ctx, args) -> dict:
    args = _strict_args(args, {"description"})
    from app.ai.keywords import classify_keywords

    text = str(args.get("description") or ctx.request.get("text", ""))[:1000]
    suggestion = classify_keywords(text)
    return {
        "evidenceId": "triage:keywords",
        "categoryId": suggestion.options[0].category_id.value,
        "severity": suggestion.severity.value,
        "emergency": suggestion.emergency,
        "source": "fallback",
    }


async def _nearby(ctx, args) -> dict:
    args = _strict_args(args, {"categoryId"})
    pin = ctx.request.get("pin")
    if not pin:
        return {"evidenceId": "nearby:no_pin", "matches": []}
    from app.ai.integrations import find_nearby_incidents_with_session
    from app.ai.schemas import CategoryId

    try:
        category = CategoryId(args.get("categoryId"))
    except ValueError as exc:
        raise ToolRejected("malformed_args") from exc
    found = find_nearby_incidents_with_session(ctx.db, category, pin["lat"], pin["lng"], 150, ctx.actor_id)
    matches = [
        {"incidentId": d["incidentId"], "title": d["title"], "distanceM": round(d["distanceM"]), "status": d["status"]}
        for d in found.get("duplicates", [])[:3]
    ]
    return {
        "evidenceId": f"nearby:{len(matches)}",
        "matches": matches,
        "alreadyReported": bool(found.get("alreadyReported")),
    }


_HANDLERS = {
    "list_eligible_pickups": _list_eligible,
    "assess_collection_constraints": _assess,
    "inspect_operations": _inspect_operations,
    "get_citypulse_context": _citypulse,
    "preview_collection_routes": _preview,
    "validate_collection_plan": _validate,
    "triage_report": _triage,
    "find_nearby_reports": _nearby,
}


def comparison_of(ctx) -> dict:
    order = [p for p in POLICIES if p in ctx.alternatives]
    return compare([ctx.alternatives[p] for p in order])
