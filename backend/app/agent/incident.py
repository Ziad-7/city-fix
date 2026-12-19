"""FixFirst citizen conversation: Egyptian-Arabic text in, a question or an editable formal draft out.

A conversation turn never files a report. Submission goes through the existing ``POST /reports``
(with its Idempotency-Key) only after the citizen confirms the draft in the client.
"""

from __future__ import annotations

import ast
import re
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.agent.arabic import NUMBER_WORDS, normalize
from app.agent.budget import Budget
from app.agent.explanations import DIGITS
from app.agent.memory import MAX_TURNS, conversation_ttl, load_conversation
from app.agent.orchestrator import RunContext, accept_result, new_id, run_specialist, start_task
from app.agent.retrieval import tokens
from app.agent.schemas import AgentResult
from app.ai.keywords import DEFAULT_SEVERITY, classify_keywords
from app.ai.schemas import CategoryId
from app.models import AssistantConversation, Category, Department

TIMING = re.compile(
    r"(بقال(?:ه|ها|هم|نا|ي)\s+(?:يوم|اسبوع|أسبوع|شهر|سنه|سنة|ساعه|ساعة|يومين|اسبوعين|أسبوعين|شهرين|ساعتين"
    r"|\S+\s+(?:ايام|أيام|يوم|ساعات|اسابيع|أسابيع|شهور))|من\s+(?:ساعتين|اسبوعين|أسبوعين|شهرين|سنه|سنة)"
    r"|من\s+(?:امبارح|إمبارح|امبارحه|النهارده|الصبح|بالليل|يومين|تلات\s+ايام|اسبوع|أسبوع|شهر|\S+\s+(?:ايام|أيام|ساعات))|امبارح|إمبارح|النهارده|من\s+ساعه|من\s+ساعة)"
)
VAGUE_PLACES = ("قدام البيت", "جنب البيت", "عندنا", "هنا", "في الشارع", "تحت البيت", "قدام بيتنا")
PLACE_HINTS = re.compile(
    r"(?<!ال)(?:شارع|ش\.|ميدان|عماره|عمارة|برج|مدرسه|مدرسة|جامع|مسجد|كنيسه|كنيسة|محطه|محطة|تقاطع|ناصيه|ناصية)\s+\S+"
)
NAMED_PLACE = re.compile(r"(?:شارع|ش\.|ميدان|كوبري|تقاطع|محور|طريق)\s+[ء-ي0-9٠-٩]{3,}")
CORRECTION = re.compile(r"^(?:لا|لأ|مش|قصدي|تصحيح|اقصد|أقصد)\b")


def _now() -> datetime:
    return datetime.now(UTC)


def _naive(dt: datetime) -> datetime:
    return dt.astimezone(UTC).replace(tzinfo=None)


def _extract_timing(text: str) -> str | None:
    """The last timing phrase wins, so "لا مش من امبارح، من يومين" keeps the corrected value."""
    found = [m.group(1).strip() for m in TIMING.finditer(text)]
    return found[-1] if found else None


def _has_specific_place(text: str) -> bool:
    return bool(PLACE_HINTS.search(text))


def _update_facts(facts: dict, text: str, pin: dict | None, address: str | None, asked: str | None) -> None:
    timing = _extract_timing(text)
    is_correction = bool(CORRECTION.match(text.strip()))
    if timing and (is_correction or not facts.get("timing")):
        facts["timing"] = timing
    if pin:
        facts["pin"] = pin
    if address:
        facts["locationText"] = address.strip()[:300]
    elif asked == "location" or _has_specific_place(text):
        if _has_specific_place(text) or asked == "location":
            facts["locationText"] = text.strip()[:300]
    if asked != "location" and not (is_correction and timing and len(text) < 60):
        if is_correction and facts.get("description"):
            facts["description"] = text.strip()[:1000]  # explicit correction replaces the description
        else:
            facts["description"] = ((facts.get("description") or "") + " " + text.strip()).strip()[:1000]
    facts["vaguePlace"] = any(v in normalize(facts.get("description") or "") for v in map(normalize, VAGUE_PLACES))


# Details a resident must state themselves; a generated draft may never introduce them.
SENSITIVE = re.compile(
    r"(?:مصاب|اصاب|وفاه|قتل|ضحي|حريق|انفجار|بسبب|نتيجه|سيتم|سوف|هيتصلح|هنصلح|تعويض|جنيه|طفل|اطفال|خطير|كارث)"
)
ASKS_PLACE = re.compile(r"(?:فين|مكان|شارع|عنوان|علامه|خريطه|موقع)")


def _quoted(value, source: str) -> str | None:
    """Keep a model-extracted detail only if it is the resident's own words."""
    if not isinstance(value, str):
        return None
    # Models sometimes end a quote with a stray mark or a letter from another script.
    value = re.sub(r"[^ء-ي0-9٠-٩a-zA-Z]+$", "", re.sub(r"[^\u0600-\u06FF\sa-zA-Z0-9.,/-]", "", value)).strip()
    if not 3 <= len(value) <= 200:
        return None
    return value if normalize(value) in normalize(source) else None


def _numbers(plain: str) -> set[int]:
    """Every count in normalized text: digits, number words and duals ("يومين")."""
    found = {int(n) for n in re.findall(r"\d+", plain)}
    for word in re.findall(r"[ء-ي]+", plain):
        for form in (word, word[1:] if word[0] in "بول" else word):
            if form in NUMBER_WORDS:
                found.add(NUMBER_WORDS[form])
        if re.fullmatch(r"[بول]?(?:يومين|اسبوعين|شهرين|ساعتين|سنتين|مرتين)", word):
            found.add(2)
    return found


def check_draft(text, source: str) -> str | None:
    """Accept a generated description only if it adds no number, time, place or sensitive claim."""
    if not isinstance(text, str) or not 15 <= len(text.strip()) <= 500:
        return None
    plain, said = normalize(text), normalize(source)
    if _numbers(plain) - _numbers(said):
        return None
    if any(m.group(0) not in said for m in SENSITIVE.finditer(plain)):
        return None
    for pattern in (TIMING, PLACE_HINTS):
        if any(normalize(m.group(0)) not in said for m in pattern.finditer(text)):
            return None
    words = set(tokens(text))
    if not words or len(words & set(tokens(source))) / len(words) < 0.3:
        return None
    return text.strip().rstrip(".")


def check_question(text) -> str | None:
    """One short question about the place, with no numbers or claims."""
    if not isinstance(text, str) or not 10 <= len(text.strip()) <= 180 or text.count("؟") != 1:
        return None
    plain = normalize(text)
    if DIGITS.search(text) or SENSITIVE.search(plain) or not ASKS_PLACE.search(plain):
        return None
    return text.strip()


def _model_category(args: dict, triage: dict, text: str) -> None:
    """The model may correct the category. Emergency detection stays with the rules and can only add."""
    try:
        chosen = CategoryId(args.get("categoryId"))
    except ValueError:
        return
    if chosen.value == triage["categoryId"] or (chosen == CategoryId.other and triage["categoryId"] != "other"):
        return
    hinted = classify_keywords(text, chosen)
    same = hinted.options[0].category_id == chosen
    severity = hinted.severity if same or hinted.emergency else DEFAULT_SEVERITY[chosen]
    triage.update(categoryId=chosen.value, severity=severity.value, categorySource="model")


def _draft(facts: dict, category_label: str, wording: str | None = None) -> str:
    parts = [f"بلاغ عن {category_label}: {wording or facts['description'].strip().rstrip('.')}."]
    if facts.get("timing"):
        parts.append(f"بحسب المُبلِّغ، المشكلة موجودة {facts['timing']}.")
    if facts.get("locationText"):
        parts.append(f"الموقع كما وصفه المُبلِّغ: {facts['locationText']}.")
    elif facts.get("pin"):
        parts.append("الموقع محدد بعلامة على الخريطة.")
    parts.append("الشدة والسبب غير مؤكدين ويحددهم الفريق المختص بعد المعاينة.")
    return " ".join(parts)


def _nearby_calls(ctx: RunContext) -> list[list]:
    """Arguments of the nearby searches already made in this turn."""
    return [ast.literal_eval(key[1]) for key in ctx.tool_seen if key[0] == "find_nearby_reports"]


async def assistant_turn(db: Session, user: dict, body: dict, provider) -> dict:
    owner = user["sub"]
    now = _now()
    if body.get("conversationId"):
        conv = load_conversation(db, owner, body["conversationId"])
        if body.get("draftVersion") is not None and body["draftVersion"] != conv.draft_version:
            raise HTTPException(409, "draft changed; reload the conversation")
        state = dict(conv.state)
    else:
        conv = None
        state = {"facts": {}, "turns": [], "asked": None, "suggestion": None, "draft": None}
    facts = dict(state.get("facts") or {})
    pin = body.get("pin")
    _update_facts(facts, body["text"], pin, body.get("address"), state.get("asked"))

    ctx = RunContext(
        db=db,
        run_id=new_id("RUN"),
        actor_id=owner,
        actor_role="citizen",
        intent="report_issue",
        request={"text": facts.get("description", ""), "pin": facts.get("pin")},
        budget=Budget.citizen(),
        provider=provider,
    )
    ctx.provenance["citybrain"] = "fallback"
    task = start_task(
        ctx, "fixfirst", "Inspect the report, check duplicates if located, then draft or ask one question."
    )
    out = await run_specialist(
        ctx, task, [("triage_report", {}, lambda c: any(k[0] == "triage_report" for k in c.tool_seen))]
    )
    triage = next((o for o in out["observations"] if o["evidenceId"].startswith("triage:")), None)
    finish = out["finishArgs"]
    said = facts.get("description") or ""
    if triage and finish:
        _model_category(finish, triage, said)
        everything = " ".join([said, body["text"]])
        if not facts.get("timing") and (timing := _quoted(finish.get("timingQuote"), everything)):
            facts["timing"] = timing
        place = _quoted(finish.get("placeQuote"), everything)
        vague = place and any(normalize(v) in normalize(place) for v in VAGUE_PLACES)
        # The rules keep the whole message when it mentions a place; the resident's own short phrase is clearer.
        # A quote alone never counts as an exact place: "جنب مدرسة" still needs the question.
        exact = bool(place and (NAMED_PLACE.search(place) or facts.get("pin")))
        if exact and not vague and facts.get("locationText") in (None, body["text"], body["text"].strip()):
            facts["locationText"] = place
    duplicates: list[dict] = []
    searched = {dict(eval_args).get("categoryId") for eval_args in _nearby_calls(ctx)}
    if triage and facts.get("pin") and triage["categoryId"] not in searched:
        try:
            from app.agent.tools import execute

            near = await execute(ctx, "fixfirst", "find_nearby_reports", {"categoryId": triage["categoryId"]})
            out["observations"].append(near)
            duplicates = near["matches"]
        except Exception:  # noqa: BLE001 - optional duplicate context must not block intake
            duplicates = []
    else:
        near = next((o for o in reversed(out["observations"]) if o["evidenceId"].startswith("nearby:")), None)
        duplicates = near["matches"] if near else []
    accept_result(
        ctx,
        task,
        AgentResult(
            taskId=task["taskId"],
            role="fixfirst",
            status="completed" if triage else "failed",
            contextVersion=ctx.context_version,
            evidenceRefs=sorted({o["evidenceId"] for o in out["observations"]}),
            provenance="model" if out["provenance"] == "model" else "fallback",
            failureCode=out["failed"],
        ),
    )
    category = db.get(Category, triage["categoryId"]) if triage else None
    label = category.label_ar if category else "مشكلة"
    emergency = None
    if triage and triage["emergency"]:
        dept = db.get(Department, category.department_id) if category and category.department_id else None
        emergency = {
            "emergency": True,
            "messageAr": "لو في خطر مباشر على حد، ابعد عن المكان واتصل بالطوارئ فوراً"
            + (f"، أو بالخط الساخن {dept.external_hotline}" if dept and dept.external_hotline else "")
            + ". البلاغ هنا مش بديل عن الطوارئ.",
        }
    missing = []
    if not facts.get("description") or len(facts["description"]) < 5:
        missing.append("description")
    if not facts.get("pin") and not facts.get("locationText"):
        missing.append("location")
    previous_draft = state.get("draft")
    wording_source = "template"
    if missing:
        question = (
            "فين المكان بالظبط؟ حدد العلامة على الخريطة أو اكتب اسم الشارع وعلامة مميزة قريبة."
            if "location" in missing
            else "ممكن توصف المشكلة في جملة؟"
        )
        written = check_question(finish.get("questionAr")) if "location" in missing else None
        if written:
            question, wording_source = written, "model"
        state.update(asked=missing[0], draft=None)
        response_kind = "question"
        draft = None
    else:
        wording = check_draft(finish.get("draftAr"), f"{said} {facts.get('locationText') or ''} {label}")
        wording_source = "model" if wording else "template"
        draft = {
            "textAr": _draft(facts, label, wording),
            "categoryId": triage["categoryId"] if triage else "other",
            "severitySuggested": triage["severity"] if triage else None,
            "severityConfirmed": False,
            "location": {"pin": facts.get("pin"), "text": facts.get("locationText")},
        }
        state.update(asked=None, draft=draft)
        response_kind = "draft"
        question = None
    turns = (state.get("turns") or []) + [{"role": "citizen", "text": body["text"][:1000], "at": now.isoformat()}]
    state["turns"] = turns[-MAX_TURNS:]
    state["facts"] = facts
    if conv is None:
        conv = AssistantConversation(
            id=new_id("CNV"),
            owner_id=owner,
            draft_version=0,
            state=state,
            expires_at=_naive(now + conversation_ttl()),
            created_at=_naive(now),
            updated_at=_naive(now),
        )
        db.add(conv)
    # Any edit invalidates the previous suggestions and bumps the version.
    conv.draft_version = (conv.draft_version or 0) + 1
    conv.state = state
    conv.updated_at = _naive(now)
    conv.expires_at = _naive(now + conversation_ttl())
    db.commit()
    return {
        "conversationId": conv.id,
        "draftVersion": conv.draft_version,
        "kind": response_kind,
        "questionAr": question,
        "draft": draft,
        "previousDraftInvalidated": previous_draft is not None,
        "suggestedCategory": triage["categoryId"] if triage else None,
        "suggestedSeverity": triage["severity"] if triage else None,
        "missingFields": missing,
        "duplicateCandidates": duplicates,
        "emergency": emergency,
        "facts": {k: facts.get(k) for k in ("timing", "locationText") if facts.get(k)},
        "source": "model"
        if out["provenance"] == "model"
        else ("mixed" if out["provenance"] == "mixed" else "fallback"),
        # Who worded the visible text. The specialist's provenance above covers the analysis only.
        "wordingSource": wording_source,
        "submitted": False,
        "submitNote": "Nothing is filed until you confirm; submission uses the normal report form.",
        "retentionNote": f"Conversation kept {int(conversation_ttl().total_seconds() // 3600)} hours; you can delete it.",
        "tasks": [{"role": t["role"], "status": t["status"], "provenance": t["provenance"]} for t in ctx.tasks],
    }
