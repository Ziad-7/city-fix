"""CityPulse: explainable forecasts over existing records (no model call, no writes).

Four signals, each with its method, sample size and an explicit "insufficient data" state:

* volume: next week's new reports, with an 80% range and a rolling backtest against a naive baseline
* sla: chance that an open report passes its due date, from past resolution times (Kaplan-Meier)
* hotspots: places where reports repeat and grew against the week before
* bins: smart bins expected to fill inside the horizon (existing telemetry forecast)
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.logic.bin_forecast import forecast_bins
from app.logic.dashboard import resolved_at_map
from app.logic.hotspots import cluster_points
from app.logic.overdue import aware, due_at, is_open
from app.models import Category, Incident, SmartBin

VERSION = "citypulse-v1"
DEMO_PREFIX = "INC-DEMO-"  # labelled synthetic history, see scripts/seed_demo_history.py
WEEK = timedelta(days=7)
MAX_WEEKS = 12
MIN_WEEKS = 4
MIN_RESOLVED = 8
Z80 = 1.2816
HOTSPOT_RADIUS_M = 250
HOTSPOT_MIN = 3


# --- weekly volume -----------------------------------------------------------------------------


def _moving_mean(history: list[int]) -> float:
    recent = history[-4:]
    return sum(recent) / len(recent)


def _last_week(history: list[int]) -> float:
    return float(history[-1])


METHODS = {"moving_mean_4w": _moving_mean, "last_week": _last_week}


def _range(history: list[int], center: float) -> tuple[int, int]:
    """80% range: at least Poisson noise, wider when the weeks themselves vary more than that."""
    recent = history[-8:]
    mean = sum(recent) / len(recent)
    spread = sum((x - mean) ** 2 for x in recent) / max(1, len(recent) - 1)
    margin = Z80 * math.sqrt(max(center, spread, 0.5))
    return max(0, math.floor(center - margin)), math.ceil(center + margin)


def forecast_series(history: list[int]) -> dict:
    """One-step-ahead forecast for a weekly series (oldest first) plus its rolling backtest."""
    weeks = len(history)
    if weeks < MIN_WEEKS:
        return {
            "status": "insufficient_data",
            "weeks": weeks,
            "expected": None,
            "low": None,
            "high": None,
            "method": None,
            "backtest": None,
        }
    origins = range(2, weeks)
    errors = {
        name: sum(abs(fn(history[:i]) - history[i]) for i in origins) / len(origins) for name, fn in METHODS.items()
    }
    method = min(METHODS, key=lambda name: (errors[name], name != "moving_mean_4w"))
    covered = 0
    for i in origins:
        low, high = _range(history[:i], METHODS[method](history[:i]))
        covered += low <= history[i] <= high
    expected = METHODS[method](history)
    low, high = _range(history, expected)
    return {
        "status": "ok",
        "weeks": weeks,
        "expected": round(expected, 1),
        "low": low,
        "high": high,
        "method": method,
        "backtest": {
            "n": len(origins),
            "mae": round(errors[method], 2),
            "naiveMae": round(errors["last_week"], 2),
            "rangeCovered": covered,
        },
    }


def _volume(incidents: list[Incident], cats: dict[str, Category], now: datetime) -> dict:
    if not incidents:
        return {"total": forecast_series([]), "categories": []}
    first = min(aware(i.created_at) for i in incidents)
    weeks = min(MAX_WEEKS, int((now - first) / WEEK))
    buckets: dict[str, list[int]] = defaultdict(lambda: [0] * weeks)
    total = [0] * weeks
    for inc in incidents:
        back = int((now - aware(inc.created_at)) / WEEK)
        if 0 <= back < weeks:
            buckets[inc.category_id][weeks - 1 - back] += 1
            total[weeks - 1 - back] += 1

    def row(history: list[int]) -> dict:
        out = {"history": history, **forecast_series(history)}
        # Was the week that just ended above the range we would have given for it?
        out["aboveExpected"] = False
        if len(history) > MIN_WEEKS:
            before = forecast_series(history[:-1])
            out["aboveExpected"] = history[-1] > before["high"]
        return out

    rows = [{"categoryId": c, "labelAr": cats[c].label_ar if c in cats else c, **row(h)} for c, h in buckets.items()]
    rows.sort(key=lambda r: (-(r["expected"] or 0), -sum(r["history"]), r["categoryId"]))
    return {"total": row(total), "categories": rows}


# --- due-date risk -----------------------------------------------------------------------------


def survival(samples: list[tuple[float, bool]], at: float) -> float:
    """Kaplan-Meier: share of reports still open after ``at`` hours. Open reports count as censored."""
    alive = 1.0
    ordered = sorted(samples)
    n = len(ordered)
    for index, (hours, resolved) in enumerate(ordered):
        if hours > at:
            break
        if resolved:
            alive *= 1 - 1 / (n - index)
    return alive


def _sla(incidents: list[Incident], cats: dict[str, Category], resolved: dict, now: datetime) -> dict:
    pools: dict[str, list[tuple[float, bool]]] = defaultdict(list)
    for inc in incidents:
        created = aware(inc.created_at)
        done = resolved.get(inc.id)
        if done and done >= created:
            sample = ((done - created).total_seconds() / 3600, True)
        elif is_open(inc):
            sample = ((now - created).total_seconds() / 3600, False)
        else:
            continue
        for key in (f"category:{inc.category_id}", f"department:{inc.department_id}", "all"):
            pools[key].append(sample)
    items = []
    for inc in incidents:
        if not is_open(inc):
            continue
        cat = cats.get(inc.category_id)
        due = due_at(inc, cat)
        left = (due - now).total_seconds() / 3600
        if left <= 0:
            continue  # already late: shown by the overdue rule, not a prediction
        age = (now - aware(inc.created_at)).total_seconds() / 3600
        target = age + left
        chance, basis, n = None, "rule", 0
        for key in (f"category:{inc.category_id}", f"department:{inc.department_id}", "all"):
            done_n = sum(1 for _, finished in pools[key] if finished)
            if done_n < MIN_RESOLVED:
                continue
            still = survival(pools[key], age)
            if still > 0:
                chance, basis, n = survival(pools[key], target) / still, key.split(":")[0], done_n
                break
        if chance is not None:
            level = "high" if chance >= 0.5 else ("medium" if chance >= 0.25 else "low")
        else:
            level = "high" if left <= 12 else ("medium" if left <= target * 0.25 else "low")
        items.append(
            {
                "incidentId": inc.id,
                "categoryId": inc.category_id,
                "labelAr": cat.label_ar if cat else inc.category_id,
                "departmentId": inc.department_id,
                "hoursLeft": round(left, 1),
                "chanceLate": round(chance, 2) if chance is not None else None,
                "level": level,
                "basis": basis,
                "resolvedSamples": n,
            }
        )
    order = {"high": 0, "medium": 1, "low": 2}
    items.sort(key=lambda i: (order[i["level"]], i["hoursLeft"], i["incidentId"]))
    return {"openNotLate": len(items), "byLevel": dict(Counter(i["level"] for i in items)), "items": items[:20]}


# --- growing places ----------------------------------------------------------------------------


def _hotspots(incidents: list[Incident], cats: dict[str, Category], now: datetime) -> list[dict]:
    recent = [i for i in incidents if now - aware(i.created_at) <= 2 * WEEK]
    by_id = {i.id: i for i in recent}
    by_category: dict[str, list[dict]] = defaultdict(list)
    for i in recent:
        by_category[i.category_id].append({"id": i.id, "lat": i.lat, "lng": i.lng})
    out = []
    for category_id, points in by_category.items():
        for cluster in cluster_points(points, HOTSPOT_RADIUS_M, HOTSPOT_MIN):
            rows = [by_id[p["id"]] for p in cluster]
            this_week = sum(1 for r in rows if now - aware(r.created_at) <= WEEK)
            before = len(rows) - this_week
            out.append(
                {
                    "categoryId": category_id,
                    "labelAr": cats[category_id].label_ar if category_id in cats else category_id,
                    "lat": round(sum(r.lat for r in rows) / len(rows), 3),
                    "lng": round(sum(r.lng for r in rows) / len(rows), 3),
                    "thisWeek": this_week,
                    "weekBefore": before,
                    "growing": this_week >= HOTSPOT_MIN and this_week > before,
                    "incidentIds": sorted(r.id for r in rows),
                }
            )
    out.sort(key=lambda h: (not h["growing"], -h["thisWeek"], h["categoryId"], h["incidentIds"]))
    return out[:10]


def _bins(db: Session, claims: dict, horizon_hours: int, now: datetime) -> dict:
    rows = forecast_bins(db, claims, horizon_hours, now=now)["items"]
    names = {b.id: b for b in db.query(SmartBin).filter(SmartBin.id.in_([r["binId"] for r in rows])).all()}
    soon = [
        {
            "binId": r["binId"],
            "name": names[r["binId"]].name,
            "isSimulated": bool(names[r["binId"]].is_simulated),
            "currentFillPct": r["currentFillPct"],
            "hoursToFull": round(r["hoursToFull"], 1),
            "sampleCount": r["sampleCount"],
        }
        for r in rows
        if r["hoursToFull"] is not None and r["hoursToFull"] <= horizon_hours
    ]
    soon.sort(key=lambda b: (b["hoursToFull"], b["binId"]))
    return {
        "total": len(rows),
        "withForecast": sum(1 for r in rows if r["method"] == "linear"),
        "fillingSoon": soon,
    }


def citypulse(db: Session, claims: dict, *, horizon_hours: int = 48, now: datetime | None = None) -> dict:
    """Staff see their own department; admins see the whole city."""
    now = (now or datetime.now(UTC)).astimezone(UTC)
    query = db.query(Incident).filter(Incident.created_at <= now.replace(tzinfo=None))
    if claims.get("role") == "staff":
        query = query.filter(Incident.department_id == claims["department"])
    incidents = query.order_by(Incident.id).all()
    cats = {c.id: c for c in db.query(Category).all()}
    return {
        "version": VERSION,
        "generatedAt": now.isoformat().replace("+00:00", "Z"),
        "scope": claims["department"] if claims.get("role") == "staff" else "city_wide",
        "horizonHours": horizon_hours,
        "syntheticReports": sum(1 for i in incidents if i.id.startswith(DEMO_PREFIX)),
        "volume": _volume(incidents, cats, now),
        "sla": _sla(incidents, cats, resolved_at_map(db), now),
        "hotspots": _hotspots(incidents, cats, now),
        "bins": _bins(db, claims, horizon_hours, now),
        "disclaimer": "Statistical forecasts from past records. They never create, assign or close anything.",
    }
