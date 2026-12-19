"""Citizen updates: a grounded draft per incident that a staff member edits and sends.

Nothing is sent automatically. The model never sees a resident's name or contact details: personal parts
({الاسم}, {رقم البلاغ}) stay as placeholders until the server fills them separately for each recipient.
"""

from __future__ import annotations

import hashlib
import re
import uuid

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.agent.arabic import normalize
from app.agent.explanations import DIGITS, tidy
from app.agent.provider import ProviderFailure
from app.agent.reports import NUMBER_WORDS
from app.helpers import now_utc
from app.logic.overdue import is_overdue
from app.logic.status import add_incident_note
from app.models import (
    Category,
    Department,
    Incident,
    IncidentFollower,
    Notification,
    Profile,
    PushDelivery,
    PushToken,
    Report,
)

NAME, REF = "{الاسم}", "{رقم البلاغ}"
MAX_TEXT = 600
STATUS_PHRASE = {
    "received": "البلاغ وصلنا ومستني المراجعة",
    "triaged": "البلاغ اتراجع واتصنف ومستني يتحول للجهة المختصة",
    "assigned": "البلاغ اتحول لجهة {dept}",
    "in_progress": "جهة {dept} بدأت شغل على البلاغ",
    "resolved": "جهة {dept} سجلت إن المشكلة اتحلت",
    "closed": "البلاغ اتقفل",
}
PROMISES = re.compile(
    r"(?:نضمن|مضمون|اكيد|نوعد|هيتصلح|هنصلح|هيتحل|هنحل|هيوصل|هنوصل|بكره|غدا|خلال|قريب|تعويض|جنيه|بسبب|نتيجه)"
)


def _load(db: Session, claims: dict, incident_id: str) -> Incident:
    incident = db.get(Incident, incident_id)
    if incident is None:
        raise HTTPException(404, "البلاغ مش موجود")
    if claims["role"] != "admin" and incident.department_id != claims["department"]:
        raise HTTPException(403, "مش مسموح")
    return incident


def recipients(db: Session, incident_id: str) -> list[dict]:
    """Reporters get their own report number; people who only follow get the follower wording."""
    people: dict[str, dict] = {}
    for report in db.query(Report).filter(Report.incident_id == incident_id).order_by(Report.created_at, Report.id):
        people.setdefault(report.reporter_id, {"userId": report.reporter_id, "kind": "reporter", "reportId": report.id})
    for follower in db.query(IncidentFollower).filter(IncidentFollower.incident_id == incident_id):
        people.setdefault(follower.user_id, {"userId": follower.user_id, "kind": "follower", "reportId": None})
    return list(people.values())


def _facts(db: Session, incident: Incident) -> dict:
    cat = db.get(Category, incident.category_id)
    dept = db.get(Department, incident.department_id) if incident.department_id else None
    status = getattr(incident.status, "value", incident.status)
    dept_name = dept.name_ar if dept else "مرافق الحي"
    return {
        "status": status,
        "statusPhrase": STATUS_PHRASE[status].format(dept=dept_name),
        "categoryAr": cat.label_ar if cat else "مشكلة",
        "departmentAr": dept_name,
        "overdue": is_overdue(incident, cat),
        "hotline": dept.external_hotline if dept else None,
    }


def state_token(incident: Incident, facts: dict) -> str:
    """Binds a draft to the state it describes: a later status change makes the draft stale."""
    return hashlib.sha256(f"{incident.id}|{facts['status']}|{facts['departmentAr']}".encode()).hexdigest()[:32]


def _slots(facts: dict) -> dict[str, str]:
    slots = {
        "greeting": f"أهلا {NAME}",
        "reportRef": f"بخصوص {REF} عن «{facts['categoryAr']}»",
        "statusPhrase": facts["statusPhrase"],
    }
    if facts["overdue"]:
        slots["lateApology"] = "البلاغ عدى المدة المستهدفة وبنعتذر عن التأخير"
    if facts["hotline"] and facts["status"] not in ("resolved", "closed"):
        slots["hotline"] = f"للحالات العاجلة الخط الساخن {facts['hotline']}"
    return slots


def template_update(facts: dict) -> str:
    slots = _slots(facts)
    parts = [f"{slots['greeting']}، {slots['reportRef']}: {slots['statusPhrase']}."]
    parts += [slots[k] + "." for k in ("lateApology", "hotline") if k in slots]
    parts.append("شكرا إنك بتساعد الحي.")
    return " ".join(parts)


def render_update(output: dict, facts: dict) -> tuple[str | None, str | None]:
    """Validate generated segments and fill the slots. Returns (text, rejection reason)."""
    slots, segments = _slots(facts), output.get("segments")
    if not isinstance(segments, list) or not 2 <= len(segments) <= 14:
        return None, "segment_count"
    pieces: list[str] = []
    used: list[str] = []
    for seg in segments:
        if not isinstance(seg, dict):
            return None, "malformed_segment"
        if seg.get("slot"):
            if seg["slot"] not in slots or seg["slot"] in used:
                return None, "bad_slot"
            used.append(seg["slot"])
            # Each slot is a complete clause, so it ends its own sentence; tidy() drops doubled marks.
            stop = {"greeting": "،", "reportRef": ":"}.get(seg["slot"], ".")
            pieces.append(slots[seg["slot"]] + stop)
            continue
        text = seg.get("text")
        if not isinstance(text, str) or len(text) > 200:
            return None, "malformed_segment"
        plain = normalize(text)
        if DIGITS.search(text) or NUMBER_WORDS.search(plain):
            return None, "number_in_text"
        if PROMISES.search(plain) or "{" in text:
            return None, "unsupported_claim"
        pieces.append(text)
    if {"greeting", "reportRef", "statusPhrase"} - set(used):
        return None, "missing_required_slot"
    if "lateApology" in slots and "lateApology" not in used:
        return None, "late_not_disclosed"
    text = tidy(" ".join(p.strip() for p in pieces if p.strip()))
    return (text, None) if len(text) <= MAX_TEXT else (None, "too_long")


def personalize(text: str, person: dict, name: str | None) -> str:
    """Fill one recipient's own details. Without a name the greeting stays neutral."""
    first = (name or "").strip().split(" ")[0]
    text = text.replace(NAME, first) if first else re.sub(r"\s*" + re.escape(NAME), "", text)
    return text.replace(REF, f"بلاغك رقم {person['reportId']}" if person["reportId"] else "البلاغ اللي بتتابعه")


def review_warnings(text: str) -> list[str]:
    """Shown to the staff member, who decides. Sending is always a person's action."""
    out = []
    if PROMISES.search(normalize(text)):
        out.append("النص فيه كلمة ممكن تتفهم كوعد أو سبب مؤكد. راجعها قبل الإرسال.")
    if REF not in text:
        out.append("النص مفيهوش رقم البلاغ، فالساكن ممكن ميعرفش الرسالة عن إيه.")
    return out


async def draft_update(db: Session, claims: dict, incident_id: str, note: str | None, provider) -> dict:
    incident = _load(db, claims, incident_id)
    facts = _facts(db, incident)
    people = recipients(db, incident_id)
    text, source = template_update(facts), "template"
    reason: str | None = "no_provider"
    if provider is not None:
        slots = _slots(facts)
        must = [k for k in ("greeting", "reportRef", "statusPhrase", "lateApology") if k in slots]
        context: dict = {"allowedSlots": slots, "mustUse": must}
        if note:
            context["staffNote"] = note[:300]
        for _ in range(2):
            try:
                raw = await provider.complete_json("update", "Write the update for this report.", context, 7.0)
            except ProviderFailure as exc:
                reason = exc.code
                break
            rendered, reason = render_update(raw, facts)
            if rendered:
                text, source = rendered, "model"
                break
            context["rejected"] = reason
    used = getattr(provider, "models_used", None) or [None]
    sample = people[0] if people else {"reportId": None}
    return {
        "incidentId": incident.id,
        "textAr": text,
        "previewAr": personalize(text, sample, None),
        "source": source,
        "model": used[-1] if source == "model" else None,
        "fallbackReason": None if source == "model" else reason,
        "stateToken": state_token(incident, facts),
        "recipients": {
            "total": len(people),
            "reporters": sum(1 for p in people if p["kind"] == "reporter"),
            "followers": sum(1 for p in people if p["kind"] == "follower"),
        },
        "warnings": review_warnings(text),
        "sent": False,
    }


def send_update(db: Session, claims: dict, incident_id: str, body: dict, key: str) -> dict:
    """Create one in-app notification per recipient, filled with that person's own details."""
    incident = _load(db, claims, incident_id)
    text = body["textAr"].strip()
    action = hashlib.sha256(f"{claims['sub']}|{key}".encode()).hexdigest()[:24]
    event_key = f"incident:{incident_id}:staff-update:{action}"
    already = db.query(Notification).filter(Notification.event_key == event_key).count()
    if already:
        return {"incidentId": incident_id, "sentTo": already, "replayed": True}
    if body["stateToken"] != state_token(incident, _facts(db, incident)):
        raise HTTPException(409, "حالة البلاغ اتغيرت بعد كتابة المسودة. اعمل مسودة جديدة.")
    unknown = re.findall(r"\{[^}]*\}", text.replace(NAME, "").replace(REF, ""))
    if unknown:
        raise HTTPException(422, f"خانة مش معروفة في النص: {unknown[0]}")
    people = recipients(db, incident_id)
    if not people:
        raise HTTPException(409, "مفيش مبلغين أو متابعين للبلاغ ده")
    names = {p.id: p.name for p in db.query(Profile).filter(Profile.id.in_([p["userId"] for p in people])).all()}
    dept = db.get(Department, incident.department_id) if incident.department_id else None
    sender = dept.name_ar if dept else "الحي"
    for person in people:
        data = {"incidentId": incident_id, "type": "staff_update"}
        if person["reportId"]:
            data["reportId"] = person["reportId"]
        row = Notification(
            id=str(uuid.uuid4()),
            recipient_id=person["userId"],
            kind="incident_status",
            title=f"رسالة من {sender}",
            body=personalize(text, person, names.get(person["userId"])),
            data=data,
            event_key=event_key,
            created_at=now_utc().replace(tzinfo=None),
        )
        db.add(row)
        db.flush()
        for token in db.query(PushToken).filter(PushToken.user_id == person["userId"], PushToken.active.is_(True)):
            db.add(PushDelivery(id=str(uuid.uuid4()), notification_id=row.id, push_token_id=token.id, status="pending"))
    # The public timeline shows that a message went out, never its personal text or who received it.
    add_incident_note(db, incident, "اتبعتت رسالة متابعة للمبلغين والمتابعين", sender)
    db.commit()
    return {"incidentId": incident_id, "sentTo": len(people), "replayed": False}
