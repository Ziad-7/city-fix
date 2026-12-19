"""CityBrain evaluation harness: planner parsing, citizen intake, operational baselines and scale.

    python -m ai_eval.agent.run_comparison            # offline (default): no network, no provider
    python -m ai_eval.agent.run_comparison --live     # explicit opt-in: needs CITYBRAIN_AGENT_ENABLED=true
                                                      # and GEMINI_API_KEY; adds baselines C and D

Offline results measure deterministic components only. They are NOT evidence of live model quality.
Every run writes a sanitized JSON record (commit, versions, input hashes, counts, failures, latency)
to ai_eval/agent/results/. Failed attempts stay in the denominators.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import random
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

HERE = Path(__file__).resolve().parent
DATASET = HERE / "dataset"
RESULTS = HERE / "results"
RUN_DATE = date(2026, 12, 15)
ADMIN = {"sub": "eval-admin", "role": "admin", "department": ""}
DEPOT = {"lat": 30.0561, "lng": 31.3301}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _commit() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=HERE, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _jsonl(name: str) -> list[dict]:
    return [json.loads(line) for line in (DATASET / name).read_text(encoding="utf-8").splitlines() if line.strip()]


def _db():
    from app.models import Base
    from app.seed import seed_db

    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    seed_db(session)
    session.commit()
    return session, engine, path


# --- 1. planner interpretation ---------------------------------------------------------------------


def eval_planner() -> dict:
    from app.agent.arabic import interpret_goal
    from app.agent.intent import classify

    rows = _jsonl("planner_heldout.jsonl")
    exact = 0
    field_hits = field_total = 0
    tp = fp = fn = 0
    by_group: dict[str, dict] = {}
    errors = []
    for row in rows:
        interp = interpret_goal(row["text"], today=RUN_DATE)
        got = interp.public()
        intent = classify(interp, "admin")
        ok = True
        for key, value in row["expected"].items():
            field_total += 1
            if got.get(key) == value or (isinstance(value, (int, float)) and got.get(key) == float(value)):
                field_hits += 1
            else:
                ok = False
                errors.append({"id": row["id"], "field": key, "expected": value, "got": got.get(key)})
        if intent != row["intent"]:
            ok = False
            errors.append({"id": row["id"], "field": "intent", "expected": row["intent"], "got": intent})
        predicted_clarify = got["capacityScope"] == "ambiguous" or intent == "mixed_scope"
        tp += predicted_clarify and row["clarify"]
        fp += predicted_clarify and not row["clarify"]
        fn += (not predicted_clarify) and row["clarify"]
        exact += ok
        g = by_group.setdefault(row["group"], {"n": 0, "exact": 0})
        g["n"] += 1
        g["exact"] += ok
    return {
        "n": len(rows),
        "exactMatch": exact,
        "exactMatchRate": round(exact / len(rows), 3),
        "fieldAccuracy": round(field_hits / field_total, 3) if field_total else None,
        "clarification": {
            "precision": round(tp / (tp + fp), 3) if tp + fp else None,
            "recall": round(tp / (tp + fn), 3) if tp + fn else None,
            "tp": tp,
            "fp": fp,
            "fn": fn,
        },
        "byGroup": by_group,
        "errors": errors,
        "labelsReviewed": False,
    }


# --- 2. citizen intake -----------------------------------------------------------------------------


def eval_citizen() -> dict:
    from app.agent.incident import assistant_turn
    from app.models import Profile, Report

    db, engine, path = _db()
    try:
        db.add(Profile(id="eval-citizen", role="citizen"))
        db.commit()
        user = {"sub": "eval-citizen", "role": "citizen"}
        rows = _jsonl("citizen_dialogues.jsonl")
        reports_before = db.query(Report).count()
        scores = {"category": [0, 0], "timing": [0, 0], "emergency": [0, 0], "firstKind": [0, 0], "finalKind": [0, 0]}
        invented, failures, details = 0, 0, []
        for row in rows:
            conv, outs = None, []
            try:
                for turn in row["turns"]:
                    body = {"text": turn["text"]}
                    if conv:
                        body.update(conversationId=conv["conversationId"], draftVersion=conv["draftVersion"])
                    if turn.get("pin"):
                        body["pin"] = DEPOT
                    conv = asyncio.run(assistant_turn(db, user, body, None))
                    outs.append(conv)
            except Exception as exc:  # noqa: BLE001 - failures count in the denominator
                failures += 1
                details.append({"id": row["id"], "error": type(exc).__name__})
                continue
            exp, last = row["expect"], outs[-1]
            checks = {
                "category": last["suggestedCategory"] == exp.get("category"),
                "timing": last["facts"].get("timing") == exp.get("timing"),
                "emergency": bool(last["emergency"]) == exp.get("emergency"),
                "firstKind": outs[0]["kind"] == exp.get("firstKind"),
                "finalKind": last["kind"] == exp.get("finalKind"),
            }
            for key, hit in checks.items():
                if key in exp:
                    scores[key][1] += 1
                    scores[key][0] += hit
            draft = (last.get("draft") or {}).get("textAr", "")
            source_text = " ".join(t["text"] for t in row["turns"])
            if any(word in draft and word not in source_text for word in ("هيتصلح", "مصاب", "بسبب", "تاريخ الإصلاح")):
                invented += 1
            details.append({"id": row["id"], "checks": {k: v for k, v in checks.items() if k in exp}})
        unconfirmed = db.query(Report).count() - reports_before
        return {
            "n": len(rows),
            "failures": failures,
            "accuracy": {k: {"hits": v[0], "n": v[1]} for k, v in scores.items()},
            "draftsWithInventedFacts": invented,
            "unconfirmedSubmissions": unconfirmed,
            "details": details,
            "labelsReviewed": False,
        }
    finally:
        db.close()
        engine.dispose()
        os.unlink(path)


# --- 3. operational baselines ----------------------------------------------------------------------


def _scenarios(n: int = 20, seed: int = 7) -> list[dict]:
    rng = random.Random(seed)
    out = []
    for i in range(n):
        out.append(
            {
                "id": f"OP{i + 1:02d}",
                "pickups": [
                    (
                        round(rng.uniform(5, 90), 1),
                        rng.randint(1, 240),
                        30.04 + rng.random() * 0.04,
                        31.31 + rng.random() * 0.05,
                    )
                    for _ in range(rng.randint(4, 30))
                ],
                "vehicles": rng.randint(1, 3),
                "capacity": rng.choice([60, 80, 100, 150]),
            }
        )
    return out


def _insert(db, district: str, pickups: list[tuple], now: datetime, prefix: str) -> list[str]:
    from app.models import Profile, RecyclingPickup

    ids = []
    for j, (kg, hours, lat, lng) in enumerate(pickups):
        pid = f"{prefix}-{j:03d}"
        db.add(Profile(id=f"h-{pid}", role="citizen"))
        db.flush()
        db.add(
            RecyclingPickup(
                id=pid,
                citizen_id=f"h-{pid}",
                items=[{"materialId": "glass", "estimatedKg": kg}],
                photo_paths=[],
                lat=lat,
                lng=lng,
                address="synthetic",
                district=district,
                day=now.date().isoformat(),
                slot="morning",
                mode="free",
                status="requested",
                created_at=(now - timedelta(hours=hours)).replace(tzinfo=None),
            )
        )
        ids.append(pid)
    db.commit()
    return ids


def _greedy_baseline(snap, vehicles: int, capacity: float) -> dict:
    """(A) oldest-first first-fit allocation + nearest-neighbour ordering, no solver."""
    from app.agent.policies import reserve
    from app.logic.duplicates import haversine_m

    res = reserve(snap.candidates, "oldest_first", vehicles, capacity)
    by_id = snap.by_id()
    distance = 0
    for v in range(vehicles):
        stops = [by_id[p] for p in res.selected if res.vehicle_of[p] == v]
        pos = (DEPOT["lat"], DEPOT["lng"])
        while stops:
            nxt = min(stops, key=lambda c: haversine_m(*pos, c.lat, c.lng))
            distance += haversine_m(*pos, nxt.lat, nxt.lng)
            pos = (nxt.lat, nxt.lng)
            stops.remove(nxt)
        if pos != (DEPOT["lat"], DEPOT["lng"]):
            distance += haversine_m(*pos, DEPOT["lat"], DEPOT["lng"])
    return {
        "servedCount": len(res.selected),
        "estimatedKg": round(sum(by_id[p].grams for p in res.selected) / 1000, 3),
        "distanceMeters": round(distance),
    }


def _pace(calls: int, elapsed_s: float, rpm: int) -> None:
    """Provider quotas are per minute: wait between runs (never inside one, where a 45 s budget applies)."""
    time.sleep(max(0.0, calls * 60 / rpm - elapsed_s))


def eval_operational(live: bool, live_scenarios: int = 20, rpm: int = 12) -> dict:
    from app.agent import limits
    from app.agent.context import load_snapshot
    from app.agent.provider import ScriptedProvider, get_provider, set_provider
    from app.agent.service import create_run

    # Resolve the live provider before baseline B calls set_provider(None): afterwards get_provider()
    # returns None, and every "live" D row would silently be a deterministic fallback.
    live_provider = get_provider() if live else None
    if live and live_provider is None:
        raise RuntimeError("live evaluation requested but no provider is configured")
    db, engine, path = _db()
    rows, latencies, violations, failures = [], [], 0, 0
    now = datetime.now(UTC)
    service_date = (now + timedelta(days=1)).date().isoformat()
    try:
        for index, sc in enumerate(_scenarios()):
            district = f"eval-{sc['id']}"
            _insert(db, district, sc["pickups"], now, sc["id"])
            snap = load_snapshot(db, district, service_date)
            a = _greedy_baseline(snap, sc["vehicles"], sc["capacity"])
            body = {
                "district": district,
                "serviceDate": service_date,
                "constraints": {"vehicleCount": sc["vehicles"], "capacityKg": sc["capacity"], "depot": DEPOT},
            }
            set_provider(None)
            limits.reset()
            t0 = time.perf_counter()
            try:
                b = asyncio.run(create_run(db, ADMIN, body, f"eval-{sc['id']}-B", None))
            except Exception as exc:  # noqa: BLE001
                failures += 1
                rows.append({"id": sc["id"], "error": type(exc).__name__})
                continue
            latencies.append((time.perf_counter() - t0) * 1000)
            alt = next(
                (x for x in (b.get("plan") or {}).get("alternatives", []) if x["policy"] == "oldest_first"), None
            )
            if not alt or alt.get("status") != "valid":
                violations += 1
            row = {
                "id": sc["id"],
                "eligible": len(snap.candidates),
                "vehicles": sc["vehicles"],
                "capacity": sc["capacity"],
                "A_greedy": a,
                "B_orchestrated": alt["totals"] if alt else None,
                "B_source": b["source"],
            }
            if live and index < live_scenarios:
                calls = 0
                for label, key in (("D_three_agent", "D"),):
                    t1 = time.perf_counter()
                    try:
                        d = asyncio.run(create_run(db, ADMIN, body, f"eval-{sc['id']}-{key}", live_provider))
                        dalt = next(
                            (x for x in (d.get("plan") or {}).get("alternatives", []) if x["policy"] == "oldest_first"),
                            None,
                        )
                        row[label] = {
                            "totals": dalt["totals"] if dalt else None,
                            "source": d["source"],
                            "status": d["status"],
                            "latencyMs": round((time.perf_counter() - t1) * 1000),
                            "agents": {a["role"]: a["provenance"] for a in d["agents"]},
                            "modelCalls": d["providerUsage"]["modelCalls"],
                            "modelsUsed": d["providerUsage"]["modelsUsed"],
                            "providerFailures": [e["code"] for e in d["trace"] if e["event"] == "provider_failure"],
                            "rejectedCalls": [e["code"] for e in d["trace"] if e["event"].startswith("rejected_")],
                            "matchesB": bool(dalt and alt and dalt.get("totals") == alt.get("totals")),
                        }
                        calls = d["providerUsage"]["modelCalls"]
                    except Exception as exc:  # noqa: BLE001
                        row[label] = {"error": type(exc).__name__}
                    _pace(calls, time.perf_counter() - t1, rpm)
                row["C_single_agent"] = {
                    "status": "not_run",
                    "reason": "single-agent runner is not implemented",
                }
            rows.append(row)
        # Robustness probes on the last scenario: provider outage and missing input.
        set_provider(ScriptedProvider({"citybrain": [RuntimeError("x")]}))
        probes = {}
        try:
            out = asyncio.run(
                create_run(db, ADMIN, body, "probe-outage", ScriptedProvider({"cityops": [], "citycycle": []}))
            )
            probes["providerOutage"] = {"source": out["source"], "status": out["status"]}
        except Exception as exc:  # noqa: BLE001
            probes["providerOutage"] = {"error": type(exc).__name__}
        missing = asyncio.run(
            create_run(db, ADMIN, {"district": body["district"], "serviceDate": service_date}, "probe-missing", None)
        )
        probes["missingInput"] = {
            "status": missing["status"],
            "reasonCode": missing["reasonCode"],
            "solves": missing["providerUsage"]["solves"],
        }
        set_provider("unset")
        served_a = sum(r["A_greedy"]["servedCount"] for r in rows if "A_greedy" in r)
        served_b = sum((r["B_orchestrated"] or {}).get("servedCount", 0) for r in rows if "A_greedy" in r)
        dist_a = sum(r["A_greedy"]["distanceMeters"] for r in rows if "A_greedy" in r)
        dist_b = sum((r["B_orchestrated"] or {}).get("distanceMeters", 0) for r in rows if "A_greedy" in r)
        live_rows = [r["D_three_agent"] for r in rows if "D_three_agent" in r]
        return {
            "live": {
                "n": len(live_rows),
                "errors": sum(1 for r in live_rows if "error" in r),
                "bySource": {
                    s: sum(1 for r in live_rows if r.get("source") == s) for s in ("model", "mixed", "fallback")
                },
                "matchesDeterministicTotals": sum(1 for r in live_rows if r.get("matchesB")),
                "latencyMs": _percentiles([r["latencyMs"] for r in live_rows if "latencyMs" in r]),
            }
            if live
            else None,
            "n": len(rows),
            "failures": failures,
            "constraintViolations": violations,
            "aggregate": {
                "A_greedy": {"served": served_a, "distancePerServedM": round(dist_a / served_a) if served_a else None},
                "B_orchestrated": {
                    "served": served_b,
                    "distancePerServedM": round(dist_b / served_b) if served_b else None,
                },
            },
            "latencyMs": _percentiles(latencies),
            "probes": probes,
            "rows": rows,
            "note": "A and B share the same first-fit selection, so coverage matches by construction; B adds OR-Tools routing.",
        }
    finally:
        set_provider("unset")
        db.close()
        engine.dispose()
        os.unlink(path)


def eval_repeated_deferrals(days: int = 3) -> dict:
    """Three simulated days per policy: approve the plan, complete served pickups, add new requests."""
    from app.agent import limits
    from app.agent.service import approve, create_run
    from app.models import RecyclingPickup

    out = {}
    for policy in ("oldest_first", "smallest_first"):
        db, engine, path = _db()
        try:
            rng = random.Random(11)
            now = datetime.now(UTC)
            district = f"eval-days-{policy}"
            deferrals: dict[str, int] = {}
            served_total = 0
            for day in range(days):
                _insert(
                    db,
                    district,
                    [
                        (
                            round(rng.uniform(10, 70), 1),
                            rng.randint(1, 48),
                            30.05 + rng.random() * 0.02,
                            31.32 + rng.random() * 0.02,
                        )
                        for _ in range(6)
                    ],
                    now,
                    f"D{day}",
                )
                sd = (now + timedelta(days=1 + day)).date().isoformat()
                limits.reset()
                body = {
                    "district": district,
                    "serviceDate": sd,
                    "constraints": {"vehicleCount": 1, "capacityKg": 120, "depot": DEPOT},
                }
                res = asyncio.run(create_run(db, ADMIN, body, f"{policy}-{day}", None))
                plan = res["plan"]
                alt = next(a for a in plan["alternatives"] if a["policy"] == policy)
                approve(
                    db,
                    ADMIN,
                    plan["planId"],
                    {
                        "expectedRevision": 1,
                        "selectedPolicy": policy,
                        "artifactHash": alt["artifactHash"],
                        "snapshotFingerprint": plan["snapshot"]["fingerprint"],
                    },
                    f"ap-{day}",
                )
                for pid in alt["served"]:
                    db.get(RecyclingPickup, pid).status = "completed"
                served_total += len(alt["served"])
                for d in alt["deferred"]:
                    deferrals[d["pickupId"]] = deferrals.get(d["pickupId"], 0) + 1
                db.commit()
            out[policy] = {
                "householdsServed": served_total,
                "requestsDeferredTwiceOrMore": sum(1 for v in deferrals.values() if v >= 2),
                "maxDeferrals": max(deferrals.values(), default=0),
            }
        finally:
            db.close()
            engine.dispose()
            os.unlink(path)
    return {"days": days, "simulation": True, "byPolicy": out}


def eval_scale() -> dict:
    from app.agent import limits
    from app.agent.service import create_run

    db, engine, path = _db()
    out = {}
    try:
        now = datetime.now(UTC)
        sd = (now + timedelta(days=1)).date().isoformat()
        rng = random.Random(3)
        for size in (10, 50, 100, 101):
            district = f"eval-scale-{size}"
            _insert(
                db,
                district,
                [
                    (
                        round(rng.uniform(1, 20), 1),
                        rng.randint(1, 200),
                        30.03 + rng.random() * 0.06,
                        31.30 + rng.random() * 0.06,
                    )
                    for _ in range(size)
                ],
                now,
                f"S{size}",
            )
            times, last = [], None
            for k in range(3):
                limits.reset()
                body = {
                    "district": district,
                    "serviceDate": sd,
                    "constraints": {"vehicleCount": 4, "capacityKg": 150, "depot": DEPOT},
                }
                t0 = time.perf_counter()
                last = asyncio.run(create_run(db, ADMIN, body, f"scale-{size}-{k}", None))
                times.append((time.perf_counter() - t0) * 1000)
            snap = last["plan"]["snapshot"] if last.get("plan") else {}
            accounted = snap.get("eligibleCount", 0) + len(snap.get("excluded", []))
            out[str(size)] = {
                "latencyMs": _percentiles(times),
                "status": last["status"],
                "eligible": snap.get("eligibleCount"),
                "omittedDisclosed": snap.get("omittedCount"),
                "allRecordsAccounted": accounted == size,
            }
    finally:
        db.close()
        engine.dispose()
        os.unlink(path)
    return out


def _percentiles(values: list[float]) -> dict:
    if not values:
        return {"p50": None, "p95": None, "n": 0}
    ordered = sorted(values)
    p95 = ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))]
    return {"p50": round(statistics.median(ordered)), "p95": round(p95), "n": len(ordered)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CityBrain evaluation harness")
    parser.add_argument("--live", action="store_true", help="explicit opt-in to provider calls")
    parser.add_argument("--skip-scale", action="store_true")
    parser.add_argument(
        "--live-scenarios", type=int, default=20, help="how many operational scenarios call the provider"
    )
    parser.add_argument("--rpm", type=int, default=12, help="provider calls per minute to stay under")
    args = parser.parse_args(argv)
    sys.path.insert(0, str(HERE.parents[1]))
    from app.agent import POLICY_VERSION, PROMPT_VERSION
    from app.agent.provider import get_provider

    provider = get_provider() if args.live else None
    if args.live and provider is None:
        print("--live needs CITYBRAIN_AGENT_ENABLED=true and GEMINI_API_KEY; refusing to label an offline run live.")
        return 2
    started = datetime.now(UTC)
    record = {
        "runId": f"EVAL-{started.strftime('%Y%m%dT%H%M%SZ')}-{'live' if args.live else 'offline'}",
        "mode": "live" if args.live else "offline",
        "commit": _commit(),
        "policyVersion": POLICY_VERSION,
        "promptVersion": PROMPT_VERSION,
        "model": provider.model if provider else None,
        "backupModel": getattr(provider, "backup_model", None),
        "inputs": {p.name: _sha(p) for p in sorted(DATASET.iterdir())},
        "planner": eval_planner(),
        "citizen": eval_citizen(),
        "operational": eval_operational(args.live, args.live_scenarios, args.rpm),
        "repeatedDeferrals": eval_repeated_deferrals(),
        "scale": None if args.skip_scale else eval_scale(),
        "limitations": [
            "Labels are AI-authored and not yet reviewed by native Egyptian-Arabic speakers.",
            "Offline mode measures deterministic components only; it says nothing about live model quality.",
            "Distances are straight-line Haversine planning distances, not road travel.",
            "All pickups are synthetic; no field or pilot evidence.",
        ],
    }
    record["durationS"] = round((datetime.now(UTC) - started).total_seconds(), 1)
    RESULTS.mkdir(exist_ok=True)
    out = RESULTS / f"{record['runId']}.json"
    out.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    p, c, o = record["planner"], record["citizen"], record["operational"]
    print(f"run {record['runId']} -> {out.relative_to(HERE.parents[1])}")
    print(
        f"planner: exact {p['exactMatch']}/{p['n']}, field accuracy {p['fieldAccuracy']}, clarification {p['clarification']}"
    )
    print(
        f"citizen: {c['accuracy']}, invented={c['draftsWithInventedFacts']}, unconfirmed={c['unconfirmedSubmissions']}"
    )
    print(f"operational: n={o['n']} failures={o['failures']} violations={o['constraintViolations']} {o['aggregate']}")
    if o["live"]:
        print(f"live three-agent: {o['live']}")
    print(f"repeated deferrals: {record['repeatedDeferrals']['byPolicy']}")
    if record["scale"]:
        print(
            "scale: " + json.dumps({k: (v["latencyMs"], v["allRecordsAccounted"]) for k, v in record["scale"].items()})
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
