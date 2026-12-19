"""Independent feasibility gate. Runs on every artifact, whatever any role reported."""

from __future__ import annotations

from app.agent.context import Snapshot


class PlanInvalid(ValueError):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}")
        self.code = code


def validate_artifact(snap: Snapshot, artifact: dict, vehicle_count: int, capacity_kg: float) -> dict:
    """Check accounting, capacity (solver grams) and fleet limits; return canonical totals derived here."""
    by_id = snap.by_id()
    capacity_g = int(capacity_kg * 1000)
    served_ids: list[str] = []
    routes = artifact.get("routes") or []
    if len(routes) > vehicle_count:
        raise PlanInvalid("fleet_exceeded", f"{len(routes)} routes > {vehicle_count} vehicles")
    distance = 0
    for route in routes:
        ids = list(route.get("pickupIds") or [])
        for pid in ids:
            if pid not in by_id:
                raise PlanInvalid("unknown_pickup", pid)
        load = sum(by_id[pid].grams for pid in ids)
        if load > capacity_g:
            raise PlanInvalid("capacity_exceeded", f"vehicle {route.get('vehicleIndex')}")
        served_ids.extend(ids)
        distance += int(route.get("distanceMeters") or 0)
    if len(served_ids) != len(set(served_ids)):
        raise PlanInvalid("duplicate_pickup")
    served = set(served_ids)
    deferred = {d["pickupId"]: d["reason"] for d in artifact.get("deferred") or []}
    if served & set(deferred):
        raise PlanInvalid("served_and_deferred")
    candidate_ids = set(by_id)
    if served | set(deferred) != candidate_ids:
        missing = sorted(candidate_ids - served - set(deferred))
        extra = sorted((served | set(deferred)) - candidate_ids)
        raise PlanInvalid("incomplete_accounting", f"missing={missing[:5]} extra={extra[:5]}")
    households = {by_id[pid].household for pid in served}
    deferred_ages = [by_id[pid].age_days for pid in deferred]
    return {
        "servedCount": len(served),
        "eligibleCount": len(candidate_ids),
        "householdsServed": len(households),
        "estimatedKg": round(sum(by_id[pid].grams for pid in served) / 1000, 3),
        "deferredCount": len(deferred),
        "excludedCount": len(snap.excluded),
        "oldestDeferredAgeDays": round(max(deferred_ages), 1) if deferred_ages else None,
        "distanceMeters": distance,
        "vehiclesUsed": len(routes),
    }
