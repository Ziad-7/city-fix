"""Deterministic Egyptian-Arabic goal interpretation for collection planning.

The parser proposes typed fields; it never decides on its own. Explicit form values win, conflicts
become a clarification question, and interpreted values need admin confirmation before any solver call.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

CAIRO = ZoneInfo("Africa/Cairo")

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_DIACRITICS = {ord(c): None for c in "ًٌٍَُِّْٰٓٔـ"}

NUMBER_WORDS = {
    "واحده": 1,
    "واحد": 1,
    "اتنين": 2,
    "اثنين": 2,
    "تلاته": 3,
    "ثلاثه": 3,
    "اربعه": 4,
    "خمسه": 5,
    "سته": 6,
    "سبعه": 7,
    "تمانيه": 8,
    "ثمانيه": 8,
    "تسعه": 9,
    "عشره": 10,
    # Counted-noun forms: "تلات عربيات", "أربع سيارات".
    "تلات": 3,
    "تلت": 3,
    "ثلاث": 3,
    "اربع": 4,
    "خمس": 5,
    "ست": 6,
    "سبع": 7,
    "تمان": 8,
    "تمن": 8,
    "ثماني": 8,
    "ثمان": 8,
    "تسع": 9,
    "عشر": 10,
}
# Longest first, so "تلاته" is never read as "تلات" plus a stray letter.
_NUMBER = "|".join(sorted(NUMBER_WORDS, key=len, reverse=True))
VEHICLE_NOUNS = r"(?:عربيات|عربيه|عربية|سيارات|سياره|مركبات|مركبه|تروسيكلات|تروسيكل)"
DUAL_VEHICLES = r"(?:عربيتين|سيارتين|مركبتين|تروسيكلين)"
KG = r"(?:كيلو(?:جرام)?|كجم|كغ|kg)"
PER_VEHICLE = re.compile(
    r"(?:كل\s+(?:واحده|عربيه|سياره|مركبه)|للعربيه|لكل\s+(?:عربيه|سياره|مركبه)|الواحده|(?<![ء-ي])(?:ال)?(?:عربيه|سياره|مركبه)\s+ب\s*\d)"
)
TOTAL = re.compile(r"(?:اجمالي|الاجمالي|مجموع|المجموع|في\s+الكل|كلهم\s+مع\s+بعض|الحموله\s+الكليه)")
PLURAL_CAPACITY = re.compile(r"(?:حمولتهم|حمولتهن|سعتهم|(?<![ء-ي])(?:ال)?(?:عربيات|سيارات|مركبات|تروسيكلات)(?![ء-ي]))")
BREAKDOWN = re.compile(r"(?:عطلت|تعطلت|باظت|بايظه|عطلانه|خربت|خربانه|خرجت\s+من\s+الخدمه|معطله|وقفت|مش\s+شغاله)")
ADD_VEHICLE = re.compile(r"(?:رجعت|زود\s+عربيه|زودوا\s+عربيه|عربيه\s+زياده|ضيف(?:وا|ي)?\s+عربيه|اتصلحت)")
SAME_CAPACITY = re.compile(r"(?:بنفس\s+الحموله|نفس\s+الحموله|بنفس\s+السعه)")
NO_INCREASE = re.compile(
    r"(?:ما\s*تزودش|متزودش|ما\s*نزودش|منزودش|"
    r"(?<![ء-ي])(?:مش|لا|بلاش|عدم|دون|بدون|من\s+غير)\s+(?:[ء-ي]+\s+){0,2}?(?:[انتي]زود[ء-ي]*|[نتي]زيد|زياده|زيادات)|(?:من\s+غير|بدون|دون)\s+(?:اي\s+)?تغيير\s+(?:في\s+)?عدد)"
)
# "مش ٣ عربيات، خليها اتنين": the number after "مش" is the one being corrected away.
NEGATED_NUMBER = re.compile(
    rf"(?<![ء-ي])مش\s+(?:(?:\d+(?:\.\d+)?|{_NUMBER})(?:\s*(?:{VEHICLE_NOUNS}|{KG}))?|{DUAL_VEHICLES})(?![ء-ي])"
)
TENS = {
    "عشره": 10, "عشرين": 20, "تلاتين": 30, "ثلاثين": 30, "اربعين": 40, "خمسين": 50,
    "ستين": 60, "سبعين": 70, "تمانين": 80, "ثمانين": 80, "تسعين": 90, "ميه": 100, "مئه": 100,
}  # fmt: skip
MONEY = re.compile(r"(\d+(?:\.\d+)?)\s*(الف|ألف)?\s*(?:جنيه|ج\.م|egp)")
INCIDENT_WORDS = ("ماسوره", "حفره", "مطب", "اناره", "عمود", "بلاعه", "صرف", "كسر", "تسريب", "مياه", "سلك")
PICKUP_WORDS = ("جمع", "تدوير", "روبابيكيا", "بيك اب", "طلبات", "خطه", "خطط", "مسار", "عربي", "حموله")
REPEATED_WORDS = ("متكرر", "شكاوي", "بلاغات كتير", "تكرار", "تتكرر", "بتتكرر", "اتكرر", "بتشتكي", "بيشتكوا", "بيشتكي")


def normalize(text: str) -> str:
    """Digits to ASCII, alef/yaa/taa-marbuta folded, diacritics and tatweel removed."""
    text = (text or "").translate(_DIGITS).translate(_DIACRITICS)
    text = text.translate(str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه", "،": ","}))
    text = re.sub(r"(?<=\d)٫(?=\d)", ".", text)  # Arabic decimal separator
    text = re.sub(r"(?<=\d)٬(?=\d{3})", "", text)  # Arabic thousands separator
    return re.sub(r"\s+", " ", text).strip().lower()


def cairo_today(now: datetime | None = None) -> date:
    now = now or datetime.now(tz=CAIRO)
    return now.astimezone(CAIRO).date() if now.tzinfo else now.date()


@dataclass
class GoalInterpretation:
    vehicle_count: int | None = None
    capacity_kg: float | None = None
    capacity_scope: str | None = None  # per_vehicle, total, ambiguous
    service_date: str | None = None
    district_alias: str | None = None
    budget_egp: int | None = None
    fleet_change: str | None = None  # breakdown, addition
    same_capacity: bool = False
    no_fleet_increase: bool = False
    mentions_incident: bool = False
    mentions_pickup: bool = False
    mentions_repeated: bool = False
    questions: list[dict] = field(default_factory=list)

    def public(self) -> dict:
        return {
            "vehicleCount": self.vehicle_count,
            "capacityKg": self.capacity_kg,
            "capacityScope": self.capacity_scope,
            "serviceDate": self.service_date,
            "districtAlias": self.district_alias,
            "budgetEgp": self.budget_egp,
            "fleetChange": self.fleet_change,
            "sameCapacity": self.same_capacity,
            "noFleetIncrease": self.no_fleet_increase,
        }


def _vehicle_count(text: str) -> int | None:
    # An explicit "make it N" is the latest word on the count.
    match = re.search(rf"خلي(?:ها|هم)\s+(\d+|{_NUMBER})(?![ء-ي\d])", text)
    if match:
        word = match.group(1)
        return int(word) if word.isdigit() else NUMBER_WORDS[word]
    if re.search(DUAL_VEHICLES, text):
        return 2
    match = re.search(rf"(\d+)\s*{VEHICLE_NOUNS}", text)
    if match:
        return int(match.group(1))
    match = re.search(rf"{VEHICLE_NOUNS}\s+(واحده|واحد)\b", text)
    if match:
        return 1
    match = re.search(rf"(?<![ء-ي])[بو]?({_NUMBER})\s+{VEHICLE_NOUNS}", text)
    if match:
        return NUMBER_WORDS[match.group(1)]
    match = re.search(rf"عدد\s+(?:ال)?(?:عربيات|سيارات|مركبات|شاحنات)\s+(\d+|{_NUMBER})(?![ء-ي\d])", text)
    if match is None:  # "هما تلاته" right after a corrected count
        match = re.search(rf"(?:هما|هم)\s+(\d+|{_NUMBER})(?![ء-ي\d])", text)
    if match:
        word = match.group(1)
        return int(word) if word.isdigit() else NUMBER_WORDS[word]
    return 1 if re.search(r"(?<![ء-ي])ب(?:عربيه|سياره|مركبه)(?![ء-ي])", text) else None


def _capacity(text: str) -> float | None:
    match = re.search(rf"(\d+(?:\.\d+)?)\s*{KG}", text)
    if match:
        return float(match.group(1))
    match = re.search(r"(?<![ء-ي])(?:(نص|نصف|ربع|\d+(?:\.\d+)?)\s+)?(طن|اطنان)(?![ء-ي])", text)
    if match:
        amount = match.group(1)
        return 1000 * ({"نص": 0.5, "نصف": 0.5, "ربع": 0.25}.get(amount) or float(amount or 1))
    # "حمولة ١٥٠" without a unit still states a weight.
    match = re.search(r"(?:حموله|سعه)\s+(\d+(?:\.\d+)?)(?!\s*(?:عربي|سيار|مركب))", text)
    return float(match.group(1)) if match else None


def _relative_date(text: str, today: date) -> str | None:
    match = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    if match:
        try:
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3))).isoformat()
        except ValueError:
            return None
    if re.search(r"بعد\s+(?:بكره|بكرا|غدا?)(?![ء-ي])", text):
        return (today + timedelta(days=2)).isoformat()
    if re.search(r"(?<!\S)[لب]?(?:بكره|بكرا|غدا|الغد)(?!\S)", text):
        return (today + timedelta(days=1)).isoformat()
    if re.search(r"(?<!\S)[لب]?(?:النهارده|النهاردا|اليوم)(?!\S)", text):
        return today.isoformat()
    return None


def interpret_goal(goal: str, *, today: date | None = None) -> GoalInterpretation:
    """Propose typed fields from an Arabic goal. Never raises on odd input."""
    text = normalize(goal)
    today = today or cairo_today()
    out = GoalInterpretation()
    if not text:
        return out
    out.no_fleet_increase = bool(NO_INCREASE.search(text))
    stated = NEGATED_NUMBER.sub(" ", text)
    out.vehicle_count = _vehicle_count(stated)
    out.capacity_kg = _capacity(stated)
    out.same_capacity = bool(SAME_CAPACITY.search(text))
    if BREAKDOWN.search(text):
        out.fleet_change = "breakdown"
    elif ADD_VEHICLE.search(text) and not out.no_fleet_increase:
        out.fleet_change = "addition"
    if out.capacity_kg is not None:
        if PER_VEHICLE.search(text):
            out.capacity_scope = "per_vehicle"
        elif TOTAL.search(text):
            out.capacity_scope = "total"
        elif (out.vehicle_count or 1) > 1 or (out.vehicle_count is None and PLURAL_CAPACITY.search(text)):
            out.capacity_scope = "ambiguous"
            out.questions.append(
                {
                    "field": "capacityScope",
                    "questionAr": f"الـ{_fmt(out.capacity_kg)} كيلو دي حمولة كل عربية لوحدها ولا إجمالي العربيات كلها؟",
                    "options": ["per_vehicle", "total"],
                }
            )
        else:
            out.capacity_scope = "per_vehicle"
    out.service_date = _relative_date(text, today)
    money = MONEY.search(re.sub(rf"(?<![ء-ي])({'|'.join(TENS)})\s+الف", lambda m: f"{TENS[m.group(1)]} الف", text))
    if money:
        amount = float(money.group(1)) * (1000 if money.group(2) else 1)
        out.budget_egp = int(amount)
    out.mentions_incident = any(word in text for word in INCIDENT_WORDS)
    out.mentions_pickup = any(word in text for word in PICKUP_WORDS) or out.vehicle_count is not None
    out.mentions_repeated = any(word in text for word in REPEATED_WORDS)
    match = re.search(
        r"(?:في|ف|بحي|حي)\s+((?:مدينه\s+نصر|مصر\s+الجديده|المعادي|الزمالك|شبرا|حلوان)(?:\s+(?:اول|ثان|تاني))?)", text
    )
    if match:
        out.district_alias = match.group(1)
    return out


def _fmt(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def resolve_district(alias: str | None, known: list[str]) -> tuple[str | None, list[str]]:
    """Match a spoken district against authorized district ids. Returns (match, candidates)."""
    if not alias:
        return None, []
    wanted = normalize(alias).replace("تاني", "ثان")
    candidates = [d for d in known if wanted in normalize(d) or normalize(d) in wanted]
    exact = [d for d in candidates if normalize(d) == wanted]
    if exact:
        return exact[0], exact
    if len(candidates) == 1:
        return candidates[0], candidates
    return None, candidates
