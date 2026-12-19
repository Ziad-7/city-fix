"""Build one validated artifact per policy over the same snapshot, then compare them."""

from __future__ import annotations

from app.agent import POLICY_VERSION
from app.agent.budget import Budget, BudgetExhausted
from app.agent.context import Snapshot, artifact_hash
from app.agent.policies import POLICIES, reserve
from app.agent.validation import PlanInvalid, validate_artifact
from app.logic.route_optimizer import SolverStop, SolverUnavailable, solve_cvrp


class SolveCache:
    """One solver call per distinct candidate set within a snapshot; identical sets reuse the result."""

    def __init__(self):
        self.results: dict[tuple, dict] = {}
        self.calls = 0

    def solve(self, snap: Snapshot, ids: list[str], depot: dict, vehicles: int, capacity: float, budget: Budget):
        key = (snap.fingerprint, frozenset(ids), vehicles, capacity, depot["lat"], depot["lng"])
        if key in self.results:
            return self.results[key], True
        budget.use_solve()
        budget.check_time(needed_s=3.5)
        by_id = snap.by_id()
        stops = [SolverStop(pid, by_id[pid].lat, by_id[pid].lng, by_id[pid].grams) for pid in sorted(ids)]
        result = solve_cvrp(stops, (depot["lat"], depot["lng"]), vehicles, capacity)
        self.calls += 1
        self.results[key] = result
        return result, False


def build_alternative(
    snap: Snapshot, policy: str, vehicles: int, capacity: float, depot: dict, cache: SolveCache, budget: Budget
) -> dict:
    res = reserve(snap.candidates, policy, vehicles, capacity)
    base = {
        "policy": policy,
        "labelAr": POLICIES[policy]["labelAr"],
        "policyVersion": POLICY_VERSION,
        "selection": "heuristic_first_fit",
    }
    try:
        solved, reused = cache.solve(snap, res.selected, depot, vehicles, capacity, budget)
    except BudgetExhausted as exc:
        return {**base, "status": "unavailable", "reasonCode": f"budget_{exc.what}"}
    except SolverUnavailable:
        return {**base, "status": "failed", "reasonCode": "solver_unavailable"}
    dropped = [{"pickupId": pid, "reason": "solver_dropped"} for pid in solved["unassignedPickupIds"]]
    artifact = {
        "policy": policy,
        "routes": [
            {"vehicleIndex": r["vehicleIndex"], "pickupIds": r["pickupIds"], "distanceMeters": r["distanceMeters"]}
            for r in solved["routes"]
        ],
        "deferred": sorted(res.deferred + dropped, key=lambda d: d["pickupId"]),
        "constraints": {"vehicleCount": vehicles, "capacityKg": capacity, "depot": depot},
        "snapshotFingerprint": snap.fingerprint,
    }
    try:
        totals = validate_artifact(snap, artifact, vehicles, capacity)
    except PlanInvalid as exc:
        return {**base, "status": "invalid", "reasonCode": exc.code}
    by_id = snap.by_id()
    routes = []
    for r in solved["routes"]:
        routes.append(
            {
                "vehicleIndex": r["vehicleIndex"],
                "pickupIds": r["pickupIds"],
                "loadKg": round(sum(by_id[p].grams for p in r["pickupIds"]) / 1000, 3),
                "distanceMeters": r["distanceMeters"],
                "stops": r["stops"],
            }
        )
    deferred = [
        {
            "pickupId": d["pickupId"],
            "reason": d["reason"],
            "ageDays": round(by_id[d["pickupId"]].age_days, 1),
            "estimatedKg": by_id[d["pickupId"]].grams / 1000,
            # For the admin map only; tools never pass coordinates of a pickup to a model.
            "lat": by_id[d["pickupId"]].lat,
            "lng": by_id[d["pickupId"]].lng,
        }
        for d in sorted(artifact["deferred"], key=lambda d: (by_id[d["pickupId"]].created_at, d["pickupId"]))
    ]
    oldest = deferred[0]["pickupId"] if deferred else None
    return {
        **base,
        "status": "valid",
        "artifactHash": artifact_hash(artifact),
        "solverReused": reused,
        "solverDroppedCount": len(dropped),
        "routes": routes,
        "served": [pid for r in routes for pid in r["pickupIds"]],
        "deferred": deferred,
        "oldestDeferredId": oldest,
        "totals": totals,
        "distanceModel": "haversine",
        "artifact": artifact,
    }


def compare(alternatives: list[dict]) -> dict:
    valid = [a for a in alternatives if a.get("status") == "valid"]
    if len(valid) < 2:
        return {"available": False, "noDifference": None, "rows": []}
    a, b = valid[0], valid[1]
    keys = [
        "servedCount",
        "householdsServed",
        "estimatedKg",
        "deferredCount",
        "oldestDeferredAgeDays",
        "distanceMeters",
    ]
    rows = [{"metric": k, a["policy"]: a["totals"][k], b["policy"]: b["totals"][k]} for k in keys]
    same_served = set(a["served"]) == set(b["served"])
    return {
        "available": True,
        "noDifference": same_served,
        "rows": rows,
        "onlyIn": {
            a["policy"]: sorted(set(a["served"]) - set(b["served"])),
            b["policy"]: sorted(set(b["served"]) - set(a["served"])),
        },
    }


def public_alternative(alt: dict) -> dict:
    """Drop the internal artifact copy from API responses (hash stays)."""
    return {k: v for k, v in alt.items() if k != "artifact"}
