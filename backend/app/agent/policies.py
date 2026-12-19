"""Service policies: deterministic first-fit reservation in integer grams before routing.

Ranking uses only request age, estimated load and the stable pickup id. Names, income or
neighbourhood popularity are never inputs. Selection is heuristic and disclosed as such.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.agent.context import Candidate

POLICIES = {
    "oldest_first": {
        "labelAr": "الأقدم أولاً",
        "descriptionAr": "بنخدم الطلبات الأقدم الأول طالما الحمولة تسمح.",
    },
    "smallest_first": {
        "labelAr": "الأصغر حمولة أولاً",
        "descriptionAr": "بنبدأ بالطلبات الأخف عشان نخدم أكبر عدد من البيوت.",
    },
}
DEFAULT_POLICY = "oldest_first"


@dataclass
class Reservation:
    policy: str
    selected: list[str]  # ids in reservation order
    vehicle_of: dict[str, int]
    deferred: list[dict]  # {pickupId, reason}


def order(candidates: list[Candidate], policy: str) -> list[Candidate]:
    if policy == "oldest_first":
        return sorted(candidates, key=lambda c: (c.created_at, c.id))
    if policy == "smallest_first":
        return sorted(candidates, key=lambda c: (c.grams, c.created_at, c.id))
    raise ValueError(f"unknown policy {policy}")


def reserve(candidates: list[Candidate], policy: str, vehicle_count: int, capacity_kg: float) -> Reservation:
    """First-fit packing: each request goes to the first vehicle with room; otherwise it is deferred."""
    capacity_g = int(capacity_kg * 1000)
    loads = [0] * vehicle_count
    selected: list[str] = []
    vehicle_of: dict[str, int] = {}
    deferred: list[dict] = []
    for c in order(candidates, policy):
        if c.grams > capacity_g:
            deferred.append({"pickupId": c.id, "reason": "exceeds_vehicle_capacity"})
            continue
        for v in range(vehicle_count):
            if loads[v] + c.grams <= capacity_g:
                loads[v] += c.grams
                vehicle_of[c.id] = v
                selected.append(c.id)
                break
        else:
            deferred.append({"pickupId": c.id, "reason": "capacity"})
    return Reservation(policy=policy, selected=selected, vehicle_of=vehicle_of, deferred=deferred)
