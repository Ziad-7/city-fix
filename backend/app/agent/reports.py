"""Grounded management reports: the server computes every fact, a model may only connect them.

A fact's ``display`` phrase carries both the number and what it counts, so generated text cannot attach
a number to the wrong meaning. Anything else in generated text (digits, number words, trend, cause,
money, promises) is rejected, and a labelled template is used.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.agent.arabic import normalize
from app.agent.budget import Budget, BudgetExhausted
from app.agent.explanations import BANNED, DIGITS, tidy
from app.agent.orchestrator import new_id
from app.agent.provider import ProviderFailure
from app.logic.citypulse import citypulse
from app.logic.dashboard import resolved_at_map
from app.logic.overdue import aware, hours_late, is_open, is_overdue
from app.models import AgentRun, Category, Department, Incident, RecyclingPickup, Weighing

REPORT_VERSION = "report-v1"
PERIODS = {"day": (1, "آخر يوم"), "week": (7, "آخر ٧ أيام"), "month": (30, "آخر ٣٠ يوم")}
SECTIONS = {
    "overview": "الصورة العامة",
    "operations": "التشغيل والمتأخرات",
    "recycling": "إعادة التدوير",
    "outlook": "اللي محتاج متابعة",
}
MUST_MENTION = ("created", "resolved", "overdue")
NUMBER_WORDS = re.compile(
    r"(?<![ء-ي])(?:و|ب|ل)?(?:واحد|واحده|اتنين|اثنين|تلاته|ثلاثه|اربعه|خمسه|سته|سبعه|تمانيه|ثمانيه|تسعه|عشره|"
    r"عشرين|تلاتين|خمسين|ميه|مايه|الف|نص|نصف|ربع|ضعف)(?![ء-ي])"
)
CLAIMS = re.compile(
    r"(?:زاد|زياد|ارتفع|ارتفاع|قل(?![ء-ي])|قلت|انخفض|انخفاض|نقص|تحسن|اتحسن|تدهور|اسوا|احسن|افضل|اكتر|اقل|اعلي|"
    r"بسبب|نتيجه|لان(?![ء-ي])|عشان|النهارده|انهارده|امبارح|بكره|اليوم(?![ء-ي])|الاسبوع|الشهر|السنه|هيتحل|هنحل|هيخلص|%|في الميه)"
)


def _count(n: int, one: str, two: str, few: str, many: str) -> str:
    """Egyptian Arabic counting: 1, 2, 3-10 take different noun forms."""
    if n == 1:
        return one
    if n == 2:
        return two
    return f"{n} {few if 3 <= n % 100 <= 10 else many}"


def _reports(n: int, tail: str) -> str:
    if n == 0:
        return f"مفيش بلاغات {tail}"
    if n == 1:
        tail = tail.replace("حلها", "حله").replace("مفتوحة", "مفتوح").replace("عدّت ميعادها", "عدّى ميعاده")
        tail = tail.replace("ميعادها", "ميعاده").replace("تأخيرها", "تأخيره")
    return _count(n, "بلاغ واحد", "بلاغين", "بلاغات", "بلاغ") + f" {tail}"


def _fact(fid: str, label: str, value, display: str, source: str, previous=None, **extra) -> dict:
    fact = {"id": fid, "labelAr": label, "value": value, "display": display, "source": source, **extra}
    if previous is not None:
        delta = round(value - previous, 1)
        fact["previous"] = previous
        fact["changeDisplay"] = (
            "(زي الفترة اللي قبلها)"
            if delta == 0
            else "(الفترة اللي قبلها كانت صفر)"
            if not previous
            else f"({'أكتر' if delta > 0 else 'أقل'} من الفترة اللي قبلها بـ {abs(delta):g})"
        )
    return fact


def build_facts(db: Session, period: str, now: datetime | None = None) -> dict:
    """City-wide facts for the window [now - period, now] against the window before it."""
    now = (now or datetime.now(UTC)).astimezone(UTC)
    days, label = PERIODS[period]
    since, before = now - timedelta(days=days), now - timedelta(days=2 * days)
    cats = {c.id: c for c in db.query(Category).all()}
    depts = {d.id: d for d in db.query(Department).all()}
    incidents = db.query(Incident).filter(Incident.created_at <= now.replace(tzinfo=None)).all()
    by_id = {i.id: i for i in incidents}
    open_now = [i for i in incidents if is_open(i)]
    late = [i for i in open_now if is_overdue(i, cats.get(i.category_id), now)]
    done = {k: at for k, at in resolved_at_map(db).items() if k in by_id and at <= now}

    def created(a, b):
        return [i for i in incidents if a <= aware(i.created_at) < b]

    cur, prev = created(since, now + timedelta(seconds=1)), created(before, since)
    res_cur = [k for k, at in done.items() if at >= since]
    res_prev = [k for k, at in done.items() if before <= at < since]
    facts = [
        _fact(
            "created",
            "بلاغات جديدة",
            len(cur),
            _reports(len(cur), "جديدة" if 3 <= len(cur) % 100 <= 10 else "جديد"),
            "incidents.created_at",
            len(prev),
        ),  # noqa: E501
        _fact(
            "resolved",
            "بلاغات اتحلت",
            len(res_cur),
            _reports(len(res_cur), "اتسجل حلها"),
            "activity_log.status=resolved",
            len(res_prev),
        ),  # noqa: E501
        _fact(
            "open",
            "بلاغات مفتوحة دلوقتي",
            len(open_now),
            _reports(len(open_now), "لسه مفتوحة دلوقتي"),
            "incidents.status",
        ),  # noqa: E501
        _fact(
            "overdue",
            "بلاغات متأخرة دلوقتي",
            len(late),
            _reports(len(late), "عدّت ميعادها المستهدف"),
            "createdAt + category.targetDays",
        ),  # noqa: E501
    ]
    if res_cur:
        hours = sorted((done[k] - aware(by_id[k].created_at)).total_seconds() / 3600 for k in res_cur)
        median = round((hours[(len(hours) - 1) // 2] + hours[len(hours) // 2]) / 2, 1)
        facts.append(
            _fact(
                "medianHours",
                "وسيط وقت الحل",
                median,
                f"وسيط وقت الحل {median:g} ساعة (من {_count(len(hours), 'بلاغ واحد', 'بلاغين', 'بلاغات', 'بلاغ')})",
                "resolved activity - createdAt",
            )
        )
    if cur:
        counts: dict[str, int] = {}
        for i in cur:
            counts[i.category_id] = counts.get(i.category_id, 0) + 1
        top, n = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0]
        name = cats[top].label_ar if top in cats else top
        facts.append(
            _fact(
                "topCategory",
                "أكتر نوع بلاغات",
                n,
                f"أكتر نوع «{name}» ({n} من {len(cur)})",
                "incidents.category_id",
                categoryId=top,
            )  # noqa: E501
        )
    if late:
        per: dict[str, int] = {}
        for i in late:
            per[i.department_id or ""] = per.get(i.department_id or "", 0) + 1
        dept, n = sorted(per.items(), key=lambda kv: (-kv[1], kv[0]))[0]
        name = depts[dept].name_ar if dept in depts else "من غير جهة محددة"
        facts.append(
            _fact(
                "topLateDepartment",
                "أكتر جهة عندها متأخر",
                n,
                f"أكتر جهة عندها متأخر: {name} ({n} من {len(late)})",
                "overdue by department",
                departmentId=dept,
            )  # noqa: E501
        )
    naive = [x.replace(tzinfo=None) for x in (before, since, now)]
    pickups = db.query(RecyclingPickup).filter(RecyclingPickup.status == "requested").count()
    facts.append(
        _fact(
            "pickupsWaiting",
            "طلبات تدوير مستنية جامع",
            pickups,
            f"{_count(pickups, 'طلب تدوير واحد', 'طلبين تدوير', 'طلبات تدوير', 'طلب تدوير') if pickups else 'مفيش طلبات تدوير'} مستنية جامع",
            "recycling_pickups.status=requested",
        )  # noqa: E501
    )
    weigh = db.query(Weighing.kg, Weighing.at).filter(Weighing.at >= naive[0], Weighing.at <= naive[2]).all()
    kg = round(sum(w.kg for w in weigh if w.at >= naive[1]), 1)
    kg_prev = round(sum(w.kg for w in weigh if w.at < naive[1]), 1)
    facts.append(
        _fact(
            "recycledKg",
            "كيلو اتوزن",
            kg,
            f"{kg:g} كيلو مواد اتوزنت" if kg else "مفيش مواد اتوزنت",
            "recycling_weighings.kg",
            kg_prev,
        )  # noqa: E501
    )
    pulse = citypulse(db, {"role": "admin"}, now=now)
    risky = pulse["sla"]["byLevel"].get("high", 0)
    facts.append(
        _fact(
            "atRisk",
            "بلاغات قريبة من التأخير",
            risky,
            _reports(risky, "لسه في ميعادها بس احتمال تأخيرها عالي"),
            "CityPulse due-date risk",
        )  # noqa: E501
    )
    soon = len(pulse["bins"]["fillingSoon"])
    facts.append(
        _fact(
            "binsSoon",
            "حاويات هتتملي قريب",
            soon,
            f"{_count(soon, 'حاوية ذكية واحدة', 'حاويتين ذكيتين', 'حاويات ذكية', 'حاوية ذكية') if soon else 'مفيش حاويات ذكية'} متوقع تتملي خلال {pulse['horizonHours']} ساعة",  # noqa: E501
            "CityPulse bin forecast",
        )
    )
    total = pulse["volume"]["total"]
    if total["status"] == "ok":
        facts.append(
            _fact(
                "nextWeek",
                "المتوقع الأسبوع الجاي",
                total["expected"],
                f"المتوقع الأسبوع الجاي بين {total['low']} و{total['high']} بلاغ",
                "CityPulse weekly volume, 80% range",
            )  # noqa: E501
        )
    attention = [
        {
            "incidentId": i.id,
            "titleAr": i.title,
            "departmentAr": depts[i.department_id].name_ar if i.department_id in depts else None,
            "hoursLate": hours_late(i, cats.get(i.category_id), now),
            "priorityScore": i.priority_score or 0,
        }
        for i in sorted(late, key=lambda i: (-(i.priority_score or 0), aware(i.created_at), i.id))[:5]
    ]
    return {
        "period": period,
        "periodLabelAr": label,
        "from": since.isoformat().replace("+00:00", "Z"),
        "to": now.isoformat().replace("+00:00", "Z"),
        "scope": "city_wide",
        "syntheticReports": pulse["syntheticReports"],
        "facts": facts,
        "attention": attention,
    }


LAYOUT = {
    "overview": ("created", "resolved", "topCategory", "nextWeek"),
    "operations": ("open", "overdue", "topLateDepartment", "medianHours"),
    "recycling": ("pickupsWaiting", "recycledKg"),
    "outlook": ("atRisk", "binsSoon"),
}


def template_sections(data: dict) -> list[dict]:
    facts = {f["id"]: f for f in data["facts"]}
    out = []
    for sid, ids in LAYOUT.items():
        used = [i for i in ids if i in facts]
        if not used:
            continue
        parts = [" ".join(x for x in (facts[i]["display"], facts[i].get("changeDisplay")) if x) for i in used]
        out.append({"id": sid, "titleAr": SECTIONS[sid], "textAr": "، ".join(parts) + ".", "factIds": used})
    return out


# Words allowed between two facts. They place facts side by side; anything else could claim that one
# figure explains, causes or belongs to the other, which no fact supports.
LINK_WORDS = frozenset(
    normalize(
        "و مع ومع وجود بينما بجانب جانب إلى وإلى كمان وكمان فيه وفيه كما أيضا وأيضا كذلك وكذلك في وفي المقابل ومعاهم معاهم "
        "بالإضافة وبالإضافة تم وتم تسجيل رصد سجلنا وسجلنا عندنا وعندنا لدينا ولدينا يوجد ويوجد "
        "يفضل ويفضل نحتاج ونحتاج لمراجعة مراجعة ومراجعة المهم والمهم الأول"
    ).split()
)


def _neutral_link(text: str) -> bool:
    return all(w in LINK_WORDS for w in re.findall(r"\w+", normalize(text)))


def _lead_in(text: str) -> str:
    """Drop a full stop that cuts a short lead-in off from the fact it introduces ("سجلنا. 8 طلبات")."""
    body = text.rstrip()
    if not body.endswith((".", ":", "،")):
        return text
    words = re.split(r"[.؟!،؛:]", body[:-1])[-1].split()
    return body[:-1] if 1 <= len(words) <= 3 else text


def render_report(output: dict, data: dict) -> tuple[list[dict] | None, str | None]:
    """Validate generated sections and fill the slots. Returns (sections, rejection reason)."""
    facts = {f["id"]: f for f in data["facts"]}
    sections = output.get("sections")
    if not isinstance(sections, list) or not 2 <= len(sections) <= 4:
        return None, "section_count"
    out, used_all = [], set()
    for section in sections:
        if not isinstance(section, dict) or section.get("id") not in SECTIONS:
            return None, "unknown_section"
        if any(s["id"] == section["id"] for s in out):
            return None, "repeated_section"
        segments = section.get("segments")
        if not isinstance(segments, list) or not 1 <= len(segments) <= 14:
            return None, "segment_count"
        pieces, used = [], []
        for position, seg in enumerate(segments):
            if not isinstance(seg, dict):
                return None, "malformed_segment"
            if seg.get("fact"):
                if seg["fact"] not in facts:
                    return None, "unknown_fact"
                display = facts[seg["fact"]]["display"]
                if used and display.startswith("مفيش") and "وجود" in pieces[-1]:
                    pieces[-1] = "و"
                used.append(seg["fact"])
                pieces.append(display)
            elif seg.get("change"):
                change = facts.get(seg["change"], {}).get("changeDisplay")
                # A change only makes sense straight after the number it belongs to.
                if not change or not used or used[-1] != seg["change"]:
                    return None, "misplaced_change"
                pieces.append(change)
            else:
                text = seg.get("text")
                if not isinstance(text, str) or len(text) > 220:
                    return None, "malformed_segment"
                plain = normalize(text)
                if DIGITS.search(text) or NUMBER_WORDS.search(plain):
                    return None, "number_in_text"
                if CLAIMS.search(plain) or BANNED.search(text):
                    return None, "unsupported_claim"
                following = segments[position + 1] if position + 1 < len(segments) else None
                before_fact = isinstance(following, dict) and bool(following.get("fact"))
                if before_fact and used and not _neutral_link(text):
                    return None, "unsupported_link"
                if following is None and re.fullmatch(r"[\s.،]*(و|مع|مع وجود|بينما|بجانب|كمان)[\s.،]*", text):
                    return None, "unfinished_sentence"
                pieces.append(_lead_in(text) if before_fact else text)
        if not used:
            return None, "section_without_fact"
        if used_all & set(used):
            return None, "repeated_fact"
        used_all |= set(used)
        text = " ".join(p.strip() for p in pieces if p.strip())
        text = re.sub(r"(?<!\w)و\s+(?=\w)", "و", text)  # the conjunction is written joined to its word
        text = tidy(text if text.rstrip().endswith((".", "؟", "!")) else text + ".")
        out.append({"id": section["id"], "titleAr": SECTIONS[section["id"]], "textAr": text, "factIds": used})
    if set(MUST_MENTION) - used_all:
        return None, "missing_required_fact"
    return out, None


async def management_report(db: Session, actor: dict, period: str, provider) -> dict:
    data = build_facts(db, period)
    sections, source, reason = template_sections(data), "template", None
    budget = Budget(deadline_s=16.0, max_model_calls=2, max_tool_calls=0, max_solves=0, max_tasks=0)
    attempts = 0
    if provider is not None:
        context = {
            "period": data["periodLabelAr"],
            "allowedSections": list(SECTIONS),
            "mustMention": list(MUST_MENTION),
            "facts": [
                {k: f[k] for k in ("id", "labelAr", "display", "changeDisplay") if k in f} for f in data["facts"]
            ],
        }
        for _ in range(2):
            try:
                budget.use_model("citybrain")
                attempts += 1
                raw = await provider.complete_json(
                    "report", "Write the report from these facts only.", context, min(10.0, budget.remaining_s())
                )
            except ProviderFailure as exc:
                reason = exc.code
                break
            except BudgetExhausted as exc:
                reason = f"budget_{exc.what}"
                break
            rendered, reason = render_report(raw, data)
            if rendered:
                sections, source = rendered, "model"
                break
            context["rejected"] = reason
    used = list(getattr(provider, "models_used", []) or [])
    now = datetime.now(UTC).replace(tzinfo=None)
    result = {
        "reportId": new_id("RPT"),
        "version": REPORT_VERSION,
        "generatedAt": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        **data,
        "sections": sections,
        "source": source,
        "model": used[-1] if source == "model" and used else None,
        "fallbackReason": None if source == "model" else (reason or "no_provider"),
        "modelAttempts": attempts,
    }
    db.add(
        AgentRun(
            id=result["reportId"],
            actor_id=actor["sub"],
            kind="report",
            intent="management_report",
            status="ready" if source == "model" else "degraded",
            source="model" if source == "model" else "fallback",
            reason_code=result["fallbackReason"],
            request_hash="-",
            request={"period": period},
            result=result,
            trace=[],
            usage={"modelCalls": attempts, "modelsUsed": used},
            created_at=now,
            completed_at=now,
        )
    )
    db.commit()
    return result


def list_reports(db: Session, limit: int = 10) -> list[dict]:
    rows = db.query(AgentRun).filter(AgentRun.kind == "report").order_by(AgentRun.created_at.desc()).limit(limit).all()
    return [
        {k: r.result[k] for k in ("reportId", "generatedAt", "period", "periodLabelAr", "source")}
        for r in rows
        if r.result
    ]


def get_report(db: Session, report_id: str) -> dict | None:
    row = db.get(AgentRun, report_id)
    return row.result if row is not None and row.kind == "report" else None
