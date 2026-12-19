# CityBrain evaluation

```bash
cd backend
uv run python -m ai_eval.agent.run_comparison            # offline (default)
uv run python -m ai_eval.agent.run_comparison --live     # opt-in: CITYBRAIN_AGENT_ENABLED=true + GEMINI_API_KEY
```

| Section | Data | Measures |
| --- | --- | --- |
| `planner` | `dataset/planner_heldout.jsonl` (40) | exact field match, field accuracy, clarification precision/recall, errors by group |
| `citizen` | `dataset/citizen_dialogues.jsonl` (20) | category, retained timing, emergency, question/draft decisions, invented facts, unconfirmed submissions |
| `operational` | 20 generated scenarios (seed 7) | (A) greedy first-fit + nearest neighbour, (B) deterministic orchestration with OR-Tools; with `--live` also (D) three agents. (C) single agent is reported `not_run` until a live runner is added |
| `repeatedDeferrals` | 3 simulated days per policy | households served, requests deferred 2+ times |
| `scale` | 10 / 50 / 100 / 101 pickups | p50/p95 latency, omitted-record disclosure, complete accounting |

Each run writes `results/<runId>.json` with the commit, policy/prompt versions, dataset hashes, sample counts, failures and latency. Failed attempts stay in the denominators. `planner_dev.jsonl` is for development and never reported.

**Labels are AI-authored and unreviewed** (see `dataset/manifest.json`). Record a native-speaker review there before quoting these numbers externally. Offline results describe deterministic components only, not live model quality.
