"""Non-collection admin paths: repeated complaints, budget + fleet separation and mixed scope.

These deliberately use fewer specialists than the collection planner, and never call the solver.
"""

from __future__ import annotations

from app.agent.arabic import GoalInterpretation
from app.agent.intent import PATHS
from app.agent.orchestrator import (
    RunContext,
    accept_result,
    overall_source,
    run_specialist,
    start_task,
)
from app.agent.schemas import AgentResult


def _seen(tool: str):
    return lambda ctx: any(k[0] == tool for k in ctx.tool_seen)


async def run_non_collection(ctx: RunContext, body: dict, interp: GoalInterpretation, key, req_hash) -> dict:
    from app.agent.service import _persist, _run_response

    required = PATHS[ctx.intent]["required"]
    extra: dict = {}
    status, reason = "ready", None
    if ctx.intent == "mixed_scope":
        status, reason = "needs_input", "mixed_scope"
        extra = {
            "questions": [
                {
                    "field": "scope",
                    "questionAr": "الطلب فيه بلاغ مشكلة وخطة جمع مع بعض. نبدأ بأنهي واحد؟ البلاغات وطلبات التدوير ليهم مسارات منفصلة.",
                    "options": ["collection_plan", "repeated_complaints"],
                }
            ]
        }
        ctx.log("citybrain", "scope_limit", reason="mixed_scope")
    else:
        task = start_task(ctx, "cityops", f"Assess operations for: {ctx.intent}")
        out = await run_specialist(ctx, task, [("inspect_operations", {}, _seen("inspect_operations"))])
        ops = next((o for o in out["observations"] if o["evidenceId"].startswith("ops:")), None)
        accept_result(
            ctx,
            task,
            AgentResult(
                taskId=task["taskId"],
                role="cityops",
                status="failed" if out["failed"] else "completed",
                contextVersion=ctx.context_version,
                evidenceRefs=sorted({o["evidenceId"] for o in out["observations"]}),
                provenance="model" if out["provenance"] == "model" else "fallback",
                failureCode=out["failed"],
            ),
        )
        ctx.provenance["cityops"] = out["provenance"]
        if ops is None:
            status, reason = "failed", out["failed"] or "no_evidence"
        elif ctx.intent == "repeated_complaints":
            extra["findings"] = {
                "scope": ops["scope"],
                "repeatedClusters": ops["repeatedClusters"],
                "overdueCount": ops["overdueCount"],
                "note": "Clusters link to records for review; nothing is merged automatically.",
                "evidenceId": ops["evidenceId"],
            }
        else:  # budget_and_fleet: keep repair money and pickup capacity separate.
            from app.logic.budget import optimize_budget

            ctx.budget.use_tool()
            budget_plan = optimize_budget(ctx.db, int(interp.budget_egp or 0))
            extra["findings"] = {
                "repairBudget": {
                    "budgetEgp": interp.budget_egp,
                    "selected": [s.get("incidentId") for s in budget_plan.get("selected", [])][:20],
                    "totalCostEgp": budget_plan.get("totalCost"),
                    "skippedCount": len(budget_plan.get("skipped", [])),
                    "source": "existing budget service (verified incident cost estimates only)",
                },
                "collection": {
                    "vehicleCount": interp.vehicle_count,
                    "note": "Pickup capacity is planned in a separate collection run; it does not share this budget.",
                },
                "disclosure": "No shared resource model links repair money and vehicle capacity, so no joint optimum is claimed.",
            }
            ctx.log("cityops", "tool", tool="budget_service", by="server")
    source = overall_source(ctx, required)
    if status == "ready" and source != "model":
        status, reason = (
            "degraded",
            reason or ("deterministic_fallback" if source == "fallback" else "mixed_provenance"),
        )
    resp = _run_response(ctx, status, source, reason, extra=extra, required=required)
    kind = "clarification" if ctx.intent == "mixed_scope" else "findings"
    _persist(
        ctx,
        kind=kind,
        status=status,
        source=source,
        reason=reason,
        district=body.get("district"),
        key=key,
        req_hash=req_hash,
        request=body,
        result=resp,
    )
    ctx.db.commit()
    return resp
