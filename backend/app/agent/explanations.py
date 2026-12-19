"""Grounded Arabic explanations: server-projected facts, slot-filled numbers, strict validation.

A model may phrase the text, but it can only reference reason codes, evidence ids and numeric slots
that the server provides. Digits, money, deadlines and promises in model text are rejected, and a
deterministic template is used instead (labelled as such).
"""

from __future__ import annotations

import re

from app.agent.policies import POLICIES

ALLOWED_SLOTS = {
    "pickupId",
    "servedCount",
    "estimatedKg",
    "capacityKg",
    "vehicleCount",
    "ageDays",
    "otherPolicy",
    "policy",
}
BANNED = re.compile(r"(?:جنيه|توفير|وفر|موعد|ميعاد|هنوصل|هيوصل|نضمن|مضمون|أكيد|اكيد|ساعه|الساعة|بكره|بكرة|غدا)")
DIGITS = re.compile(r"[0-9٠-٩۰-۹]")


def tidy(text: str) -> str:
    """Arabic punctuation and spacing for text joined from generated and server-written pieces."""
    text = re.sub(r"\s*,\s*", "، ", text).replace(";", "؛")
    text = re.sub(r"\s+([.،؛:؟!])", r"\1", text)
    text = re.sub(r"([.،؛:؟!])(?:\s*[.،])+", r"\1", text)
    return re.sub(r"\s+", " ", text).strip()


def _label(policy: str) -> str:
    return POLICIES[policy]["labelAr"]


def _n(value) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def deferral_facts(plan_body: dict, policy: str, pickup_id: str) -> dict | None:
    alts = {a["policy"]: a for a in plan_body.get("alternatives", []) if a.get("status") == "valid"}
    alt = alts.get(policy)
    if not alt:
        return None
    deferred = {d["pickupId"]: d for d in alt["deferred"]}
    if pickup_id not in deferred and pickup_id not in alt["served"]:
        return None
    others = [p for p in alts if p != policy]
    other = others[0] if others else None
    facts = {
        "pickupId": pickup_id,
        "policy": policy,
        "status": "deferred" if pickup_id in deferred else "served",
        "reasonCode": deferred.get(pickup_id, {}).get("reason"),
        "ageDays": deferred.get(pickup_id, {}).get("ageDays"),
        "servedCount": alt["totals"]["servedCount"],
        "estimatedKg": alt["totals"]["estimatedKg"],
        "capacityKg": plan_body["constraints"]["capacityKg"],
        "vehicleCount": plan_body["constraints"]["vehicleCount"],
        "otherPolicy": other,
        "otherServes": bool(other and pickup_id in alts[other]["served"]),
        "evidenceIds": [alt["artifactHash"][:12]] + ([alts[other]["artifactHash"][:12]] if other else []),
    }
    return facts


def template_deferral(facts: dict) -> str:
    if facts["status"] == "served":
        return f"الطلب {facts['pickupId']} داخل في خطة «{_label(facts['policy'])}» ومش متأجل."
    reason = facts["reasonCode"]
    if reason == "capacity":
        text = (
            f"الطلب {facts['pickupId']} اتأجل في خطة «{_label(facts['policy'])}» لأن الطلبات التانية "
            f"({facts['servedCount']} طلبات بإجمالي {_n(facts['estimatedKg'])} كيلو) ملت حمولة العربيات "
            f"المتاحة ({facts['vehicleCount']} × {_n(facts['capacityKg'])} كيلو)."
        )
    elif reason == "exceeds_vehicle_capacity":
        text = f"الطلب {facts['pickupId']} حمولته أكبر من سعة العربية الواحدة ({_n(facts['capacityKg'])} كيلو)."
    elif reason == "solver_dropped":
        text = f"الطلب {facts['pickupId']} اتساب من محرك المسارات في الخطة دي، فاتسجل كمؤجل."
    else:
        text = f"الطلب {facts['pickupId']} مؤجل في الخطة دي."
    if facts["otherPolicy"] and facts["otherServes"]:
        text += f" في خطة «{_label(facts['otherPolicy'])}» الطلب ده بيتخدم."
    return text


def template_comparison(plan_body: dict) -> str:
    alts = [a for a in plan_body.get("alternatives", []) if a.get("status") == "valid"]
    if not alts:
        return "مفيش خطة صالحة نقدر نعرضها دلوقتي."
    parts = []
    for a in alts:
        t = a["totals"]
        oldest = (
            f"، وأقدم طلب متأجل عمره {_n(t['oldestDeferredAgeDays'])} يوم"
            if t["oldestDeferredAgeDays"] is not None
            else ""
        )
        parts.append(
            f"«{a['labelAr']}»: {t['servedCount']} من {t['eligibleCount']} طلب، {_n(t['estimatedKg'])} كيلو تقديري، "
            f"{t['deferredCount']} متأجل{oldest}."
        )
    comp = plan_body.get("comparison") or {}
    if comp.get("noDifference"):
        parts.append("الخطتين بيخدموا نفس الطلبات، مفيش فرق.")
    return " ".join(parts)


def render_generated(output: dict, facts: dict) -> str | None:
    """Validate a model's segment list and fill numeric slots from facts. None means reject."""
    segments = output.get("segments")
    if not isinstance(segments, list) or not 1 <= len(segments) <= 12:
        return None
    if set(output.get("reasonCodes") or []) - {facts.get("reasonCode")}:
        return None
    if set(output.get("evidenceIds") or []) - set(facts.get("evidenceIds") or []):
        return None
    if not output.get("evidenceIds"):
        return None
    pieces: list[str] = []
    for seg in segments:
        if not isinstance(seg, dict):
            return None
        if "slot" in seg and seg["slot"] is not None:
            slot = seg["slot"]
            if slot not in ALLOWED_SLOTS or facts.get(slot) is None:
                return None
            value = facts[slot]
            pieces.append(_label(value) if slot in {"otherPolicy", "policy"} else _n(value))
        else:
            text = seg.get("text")
            if not isinstance(text, str) or len(text) > 200 or DIGITS.search(text) or BANNED.search(text):
                return None
            pieces.append(text)
    rendered = " ".join(p.strip() for p in pieces if p.strip())
    # The claim must agree with the facts: a model may not say it is served when it is deferred.
    if facts["status"] == "deferred" and "اتخدم" in rendered and "مش" not in rendered:
        return None
    return rendered
