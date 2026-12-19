# Prior work vs event work

The organizers' policy on existing projects is unconfirmed. This is the factual split, by commit.

| Existed before the event (on `main` at `2541ea1`) | Added for the event (CityBrain changes on top of `2541ea1`) |
| --- | --- |
| Citizen mobile app, citizen web, admin Command Center | CityBrain planner page in the Command Center; conversation panel in the citizen web report flow |
| FastAPI backend, incidents, work orders, budget knapsack, insights | `backend/app/agent/` (CityBrain, CityOps, CityCycle, FixFirst roles, dispatcher, budgets, validation) |
| Gemini triage with keyword fallback; transcription; photo safeguards | Arabic goal interpretation, grounded explanations, citizen drafting conversation |
| CityCycle pickups, collectors, weighings, OR-Tools CVRP preview endpoint | Two service policies over one snapshot, plan revisions, approval records, replanning, what-if scenarios (the solver itself was only refactored into a reusable function) |
| Overdue rule for incidents | Proactive overdue work-order advisories with idempotent events |
| 33-case synthetic triage evaluation | `backend/ai_eval/agent/` harness, 40 planner + 20 citizen held-out items (AI-authored, unreviewed) |
| SolveThe17 Track 4 package | This package |
