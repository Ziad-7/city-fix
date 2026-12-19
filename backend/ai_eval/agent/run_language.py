"""Arabic understanding and knowledge retrieval scores.

    python -m ai_eval.agent.run_language                    # development sets only, no network
    python -m ai_eval.agent.run_language --live             # also embeds questions and asks the model
    python -m ai_eval.agent.run_language --live --heldout   # score the held-out sets and save a record

The first planner set (dataset/planner_heldout.jsonl) became development data once its misses were fixed.
Tune on the development sets only: after looking at held-out misses, that set is development data too.
Labels are AI-authored and not yet reviewed by native Egyptian-Arabic speakers.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from datetime import UTC, datetime

from ai_eval.agent.run_comparison import HERE, RESULTS, RUN_DATE, _commit, _db, _sha

DEV_PLANNER = HERE / "dataset" / "planner_heldout.jsonl"
V2 = HERE / "dataset_v2"


def _rows(path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def planner(path) -> dict:
    from app.agent.arabic import interpret_goal
    from app.agent.intent import classify

    rows, misses, exact, hits, total, clarify = _rows(path), [], 0, 0, 0, 0
    for row in rows:
        interp = interpret_goal(row["text"], today=RUN_DATE)
        got = {**interp.public(), "intent": classify(interp, "admin")}
        want = {**row["expected"], "intent": row["intent"]}
        wrong = {k: [v, got.get(k)] for k, v in want.items() if got.get(k) != v}
        asks = got["capacityScope"] == "ambiguous" or got["intent"] == "mixed_scope"
        clarify += asks == row["clarify"]
        total += len(want)
        hits += len(want) - len(wrong)
        exact += not wrong
        if wrong or asks != row["clarify"]:
            misses.append({"id": row["id"], "wrong": wrong, "asks": asks})
    return {"n": len(rows), "exact": exact, "fields": [hits, total], "clarifyCorrect": clarify, "misses": misses}


def citizen(path) -> dict:
    from app.agent.incident import TIMING
    from app.ai.keywords import classify_keywords

    rows, misses = _rows(path), []
    score = {"category": 0, "emergency": 0, "timing": 0}
    for row in rows:
        triage = classify_keywords(row["text"], None)
        match = TIMING.search(row["text"])
        got = {
            "category": triage.options[0].category_id.value,
            "emergency": bool(triage.emergency),
            "timing": match.group(0) if match else None,
        }
        wrong = {k: [row[k], got[k]] for k in score if got[k] != row[k]}
        for k in score:
            score[k] += k not in wrong
        if wrong:
            misses.append({"id": row["id"], "wrong": wrong})
    return {"n": len(rows), "correct": score, "misses": misses}


def citizen_live(path, rpm: int) -> dict:
    """The same texts through the full FixFirst turn with the configured model."""
    from app.agent.incident import assistant_turn
    from app.agent.provider import get_provider
    from app.models import Profile

    db, engine, file = _db()
    db.add(Profile(id="eval-citizen", role="citizen"))
    db.commit()
    rows, misses, sources, wording = _rows(path), [], {}, {}
    score = {"category": 0, "emergency": 0, "timing": 0}
    try:
        for row in rows:
            start = time.perf_counter()
            out = asyncio.run(
                assistant_turn(db, {"sub": "eval-citizen", "role": "citizen"}, {"text": row["text"]}, get_provider())
            )
            sources[out["source"]] = sources.get(out["source"], 0) + 1
            wording[out["wordingSource"]] = wording.get(out["wordingSource"], 0) + 1
            got = {
                "category": out["suggestedCategory"],
                "emergency": bool(out["emergency"]),
                "timing": out["facts"].get("timing"),
            }
            wrong = {k: [row[k], got[k]] for k in score if got[k] != row[k]}
            for k in score:
                score[k] += k not in wrong
            if wrong:
                misses.append({"id": row["id"], "source": out["source"], "wrong": wrong})
            time.sleep(max(0.0, 3 * 60 / rpm - (time.perf_counter() - start)))
    finally:
        db.close()
        engine.dispose()
        os.unlink(file)
    return {"n": len(rows), "correct": score, "bySource": sources, "wording": wording, "misses": misses}


def knowledge(split: str, live: bool, rpm: int) -> dict:
    from app.agent.provider import get_provider
    from app.agent.retrieval import ask, retrieve

    db, engine, file = _db()
    rows = [r for r in _rows(V2 / "knowledge_questions.jsonl") if r["split"] == split]
    out = {"n": len(rows), "top1": 0, "top4": 0, "answerable": 0, "abstained": 0, "unanswerable": 0, "rows": []}
    try:
        for row in rows:
            start = time.perf_counter()
            found = asyncio.run(retrieve(db, row["text"], row["audience"]))
            ids = [p["id"] for p in found["passages"]]
            detail = {"id": row["id"], "mode": found["mode"], "expect": row["expect"], "got": found["scores"]}
            answered, right = bool(ids), bool(ids and ids[0] in row["expect"])
            if live:
                answer = asyncio.run(ask(db, row["text"], row["audience"], get_provider()))
                cited = [p["id"] for p in answer["passages"]]
                answered, right = answer["answered"], bool(set(cited) & set(row["expect"]))
                detail |= {"source": answer["source"], "reason": answer["fallbackReason"], "cited": cited}
            if row["expect"]:
                out["answerable"] += 1
                out["top1"] += right
                out["top4"] += bool(set(ids) & set(row["expect"]))
            else:
                out["unanswerable"] += 1
                out["abstained"] += not answered
            out["rows"].append(detail)
            if live:
                time.sleep(max(0.0, 60 / rpm - (time.perf_counter() - start)))
    finally:
        db.close()
        engine.dispose()
        os.unlink(file)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--heldout", action="store_true")
    parser.add_argument("--rpm", type=int, default=12)
    args = parser.parse_args()
    from app.agent import PROMPT_VERSION
    from app.config import settings

    if args.live and not (settings.citybrain_agent_enabled and settings.gemini_api_key):
        raise SystemExit("--live needs CITYBRAIN_AGENT_ENABLED=true and GEMINI_API_KEY")
    record: dict = {"plannerDev": planner(DEV_PLANNER), "knowledgeDev": knowledge("dev", args.live, args.rpm)}
    if args.heldout:
        record["plannerHeldout"] = planner(V2 / "planner_heldout_v2.jsonl")
        record["citizenHeldoutRules"] = citizen(V2 / "citizen_heldout_v2.jsonl")
        if args.live:
            record["citizenHeldoutModel"] = citizen_live(V2 / "citizen_heldout_v2.jsonl", args.rpm)
        record["knowledgeHeldout"] = knowledge("heldout", args.live, args.rpm)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        record |= {
            "runId": f"LANG-{stamp}-{'live' if args.live else 'offline'}",
            "commit": _commit(),
            "promptVersion": PROMPT_VERSION,
            "inputs": {p.name: _sha(p) for p in (DEV_PLANNER, *sorted(V2.glob("*.jsonl")))},
            "labelsReviewed": False,
        }
        RESULTS.mkdir(exist_ok=True)
        path = RESULTS / f"{record['runId']}.json"
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        print("wrote", path.name)
    for name, part in record.items():
        if isinstance(part, dict) and "n" in part:
            print(name, json.dumps(part, ensure_ascii=False))


if __name__ == "__main__":
    main()
