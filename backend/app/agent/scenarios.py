"""What-if previews over one frozen, authorized snapshot. Simulations can never be approved.

Each scenario changes exactly one named constraint (or the policy), records its parent, assumption,
expiry and snapshot hash, and is stored as a separate simulation plan. "Prepare for review" runs the
normal fresh-data replan instead of promoting the simulation.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.agent.budget import Budget
from app.agent.comparison import SolveCache, build_alternative, compare, public_alternative
from app.agent.context import DRAFT_LIFETIME, Snapshot
from app.agent.orchestrator import new_id
from app.agent.policies import POLICIES
from app.models import AgentPlan

MAX_SCENARIOS_PER_PLAN = 3


def _naive(dt: datetime) -> datetime:
    return dt.astimezone(UTC).replace(tzinfo=None)


def create_scenario(db: Session, actor: dict, plan_id: str, body: dict) -> dict:
    base = db.get(AgentPlan, plan_id)
    if base is None:
        raise HTTPException(404, "plan not found")
    if base.is_simulation:
        raise HTTPException(409, "scenarios start from a real plan revision")
    changed = [k for k in ("vehicleCount", "capacityKg", "policy") if body.get(k) is not None]
    if len(changed) != 1:
        raise HTTPException(422, "change exactly one of vehicleCount, capacityKg or policy")
    count = db.query(AgentPlan).filter(AgentPlan.parent_plan_id == base.id, AgentPlan.is_simulation.is_(True)).count()
    if count >= MAX_SCENARIOS_PER_PLAN:
        raise HTTPException(429, "scenario limit reached for this plan")
    snap = Snapshot.from_json(base.snapshot)
    c = dict(base.body["constraints"])
    field = changed[0]
    if field != "policy":
        c[field] = body[field]
    policies = [body["policy"]] if field == "policy" else list(POLICIES)
    budget = Budget(max_solves=2, max_tool_calls=0, max_model_calls=0)
    cache = SolveCache()
    alts = [
        build_alternative(snap, p, int(c["vehicleCount"]), float(c["capacityKg"]), c["depot"], cache, budget)
        for p in policies
    ]
    now = datetime.now(UTC)
    plan_id_new = new_id("SIM")
    base_alts = {a["policy"]: a for a in base.body["alternatives"] if a.get("status") == "valid"}
    effects = []
    for alt in alts:
        old = base_alts.get(alt["policy"]) if field != "policy" else base_alts.get(base.body.get("recommendedPolicy"))
        if alt.get("status") != "valid" or not old:
            continue
        effects.append(
            {
                "policy": alt["policy"],
                "comparedWith": old["policy"],
                "effectType": "policy" if field == "policy" else "fleet",
                "changedPickupIds": sorted(set(alt["served"]) ^ set(old["served"])),
                "servedCount": [old["totals"]["servedCount"], alt["totals"]["servedCount"]],
                "estimatedKg": [old["totals"]["estimatedKg"], alt["totals"]["estimatedKg"]],
                "oldestDeferredAgeDays": [
                    old["totals"]["oldestDeferredAgeDays"],
                    alt["totals"]["oldestDeferredAgeDays"],
                ],
                "distanceMeters": [old["totals"]["distanceMeters"], alt["totals"]["distanceMeters"]],
                "unchanged": set(alt["served"]) == set(old["served"]),
            }
        )
    body_out = {
        "planId": plan_id_new,
        "parentPlanId": base.id,
        "isSimulation": True,
        "approvalStatus": "simulation",
        "assumption": {
            "field": field,
            "from": base.body["constraints"].get(field) if field != "policy" else None,
            "to": body[field],
        },
        "constraints": c,
        "district": base.district,
        "serviceDate": base.service_date,
        "snapshot": {"fingerprint": snap.fingerprint, "takenAt": snap.taken_at, "frozen": True},
        "alternatives": [public_alternative(a) for a in alts],
        "comparison": compare(alts),
        "effects": effects,
        "expiresAt": (now + DRAFT_LIFETIME).isoformat(),
        "note": "Simulation over a frozen snapshot. It cannot be approved and does not change the current plan.",
        "solverCalls": cache.calls,
    }
    db.add(
        AgentPlan(
            id=plan_id_new,
            run_id=base.run_id,
            lineage_id=plan_id_new,
            revision=1,
            parent_plan_id=base.id,
            district=base.district,
            service_date=base.service_date,
            is_simulation=True,
            status="simulation",
            snapshot_fingerprint=snap.fingerprint,
            snapshot=base.snapshot,
            body=body_out,
            artifact_hashes={},
            expires_at=_naive(now + DRAFT_LIFETIME),
            version=1,
            created_at=_naive(now),
        )
    )
    db.commit()
    return body_out
