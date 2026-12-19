# CityBrain multi-agent status

**Snapshot:** 2026-12-19 · **Base commit:** `2541ea1` (main) plus the uncommitted CityBrain changes described here · **Plan:** `implementation.md` (Track 2, AI Summit 2026)

This page says what is implemented, what is simulated, and what is unverified. "Implemented" means code plus automated tests in this repository. It does not by itself mean the live model was evaluated; what was run live is listed under "Live provider run" below. Every run without a configured provider is labelled `source: "fallback"` and `status: "degraded"`.

## Module map (phase 0)

| Module | Before this change | Now | Tool or agent? |
| --- | --- | --- | --- |
| CityBrain | Gemini triage client, keyword fallback, budget knapsack, insights | Coordinator role: intent proposal (validated against the actor's allowed intents), delegation, reconciliation, one correction round, Arabic summary from templates | Agent (model optional) + deterministic dispatcher |
| CityOps | Incident, work-order, overdue, hotspot and budget services | Operations role over `list_eligible_pickups`, `assess_collection_constraints`, `inspect_operations`, `get_citypulse_context` | Agent wrapper around existing read-only services |
| CityCycle | Pickup lifecycle, OR-Tools CVRP preview (`/admin/recycling/routes/optimize`) | Collection role over `preview_collection_routes`, `validate_collection_plan`; the solver was refactored into a pure `solve_cvrp()` that both the old endpoint and the agent use | Agent wrapper; solver unchanged |
| FixFirst | Keyword/Gemini triage, nearby duplicates | Citizen conversation role over `triage_report`, `find_nearby_reports`; drafts only, never submits | Agent wrapper |
| CityPulse | Hotspots, bin forecasts | Statistical forecasts over recorded data (`logic/citypulse.py`): report volume, late-report risk, hotspots, bin overflow. Shown to staff and given to CityOps as context; a forecast can never create a routable pickup | Tool only, no language model |
| CityServe | Service requests | Unchanged; no agent | — |

## Implemented (with tests)

| Feature | Where | Tests |
| --- | --- | --- |
| A. Arabic goal interpretation: Eastern digits, dual forms (عربيتين), per-vehicle vs total capacity, ambiguity question, breakdown/`خلّيها واحدة`, `بنفس الحمولة`, `ما تزودش`, relative dates in Africa/Cairo, budget amounts, district aliases resolved only against authorized district ids | `backend/app/agent/arabic.py`, `service.merge_request` | `tests/test_agent_features.py`, `tests/test_agent_collection.py` |
| Explicit form values win; conflicts become a question; interpreted values need `confirmInterpreted` before any solver call | `service.merge_request` | `test_goal_conflicting_with_form_is_not_overwritten`, `test_ambiguous_capacity_asks_before_any_solver_call` |
| B. Two policies over one snapshot: oldest-first (default) and smallest-first, first-fit reservation in integer grams with stable id tie-breaks, then OR-Tools routing of the selected ids; disclosed as heuristic | `agent/policies.py`, `agent/comparison.py` | `test_first_fit_policies_match_acceptance_numbers`, `test_one_vehicle_tradeoff_through_api` |
| One solve per distinct candidate set, reused within a snapshot; two-solve cap per run; mandatory validation is a server gate outside the model's tool budget | `comparison.SolveCache`, `budget.py`, `validation.py` | `test_two_vehicles_serve_all_and_policies_show_no_difference` (1 solve), one-vehicle case (2 solves) |
| Complete accounting: every candidate appears once as served, deferred (`capacity`, `exceeds_vehicle_capacity`, `solver_dropped`) or excluded (`missing_or_invalid_weight`, `missing_coordinates`, `created_after_service_date`, `candidate_limit`) | `context.py`, `validation.py` | `test_every_candidate_accounted_once`, scale run (101 pickups) |
| Plan contract: `alternatives[]`, `selectedPolicy`, `recommendedPolicy`, `comparison` (with `noDifference`), `policyVersion`, snapshot fingerprint, expiry, `distanceModel: "haversine"`, per-deferral age and prior-deferral count | `service._plan_body` | collection tests |
| Approval bound to revision, policy, artifact hash and snapshot fingerprint; freshness recheck of served pickups; 15-minute expiry; conditional update; idempotent replay; key reuse with a different body is `409`; approval changes no pickup, collector or work-order record | `service.approve` | `test_planning_and_approval_never_mutate_operations`, `test_approval_rejects_tampering_and_stale_data`, `test_expired_plan_cannot_be_approved` |
| Replan: new linked run, fresh snapshot, revision + 1, new context version, parent superseded only if still a draft; changes caused by newly accepted/cancelled jobs reported separately from fleet changes | `service.replan`, `revision_comparison` | `test_replan_two_to_one_uses_fresh_snapshot_and_supersedes`, `test_replan_requires_confirmation_and_never_increases_fleet` |
| C. Grounded explanations: server facts, typed reason codes, evidence ids, numeric slots filled by the server; model text with digits, money, times or promises is rejected and a labelled template is used | `agent/explanations.py`, `POST /admin/agent/plans/{id}/explain` | `test_deferral_explanation_cites_both_artifacts`, `test_generated_explanation_is_slot_filled_and_validated` |
| E. Intent routing with required roles per path; CityBrain cannot pick an intent outside the actor's scope; repeated complaints use CityOps only; budget + fleet kept separate; mixed incident/pickup asks to split | `agent/intent.py`, `agent/paths.py` | `test_repeated_complaints_uses_only_cityops`, `test_budget_and_fleet_stay_separate`, `test_mixed_incident_and_pickup_request_surfaces_scope_limit`, `test_citybrain_cannot_choose_an_intent_outside_the_actor_scope` |
| Role isolation and tool validation: unknown tools, other roles' tools, specialist delegation, extra args, inflated constraints, out-of-snapshot ids and repeated calls are rejected and traced | `agent/tools.py`, `orchestrator.run_specialist` | `test_role_isolation_rejects_forbidden_actions_and_server_substitutes`, `test_extra_args_and_out_of_snapshot_ids_are_rejected`, `test_looping_specialist_is_capped` |
| Conflict handling: unsupported claims (times, money, promises) or ineligible ids trigger one linked correction task; unresolved conflicts return `needs_input` / `unresolved_conflict` without a plan | `orchestrator._correction_round` | `test_unsupported_claim_triggers_one_correction_round`, `test_unresolved_conflict_blocks_the_proposal` |
| Messages and context: server-assigned ids, one accepted terminal result per task, wrong run / stale context / unknown evidence rejected | `orchestrator.accept_result` | `test_stale_duplicate_and_foreign_results_are_rejected` |
| Shared budget: 45 s, 12 model calls, 10 tools, 2 solves, 4 tasks, 1 correction; per-role caps 4/3/5/3; citizen turns 10 s, 3 calls, 4 tools | `agent/budget.py` | `test_shared_budget_and_per_role_caps` |
| Provenance: `model` only when every required role was model-backed; `mixed` when a deterministic substitute contributed; `fallback` otherwise; per-agent provenance in `agents[]`/`tasks[]` | `orchestrator.overall_source` | `test_invalid_model_json_and_provider_failure_fall_back_per_role`, `test_no_provider_is_labelled_fallback_not_live` |
| Privacy: models receive opaque ids, ages and kg only; injected goal text cannot change limits; traces carry no addresses or household keys | `context.model_view`, `_model_context` | `test_model_context_and_traces_exclude_personal_data` |
| F. Citizen conversation: owner-bound, expiring, deletable; keeps reported timing; asks for a location when only "قدام البيت" is given; formal draft that marks severity/cause as unconfirmed; emergency guidance from existing rules; duplicate candidates suggested, never merged; stale draft version is `409`; no report is filed by a turn | `agent/incident.py`, `/me/assistant/*` | `tests/test_agent_citizen.py` |
| G. Memory: short-term conversation state; episodic deferral counts from approved, non-simulated plans only (distinct service dates); curated semantic procedures with explicit empty results | `agent/memory.py`, `agent/knowledge/procedures.json` | `test_deferral_history_counts_only_finalized_distinct_periods`, `test_semantic_procedures_are_versioned_and_explicitly_empty` |
| G. Proactive events: overdue work orders (existing overdue rule), idempotent event key per due episode, advisory run created with no admin prompt, resolved events close, stale actions rejected, per-scan and per-department caps; never dispatches | `agent/events.py`, `scripts/agent_events.py`, `/admin/agent/events*` | `test_overdue_scan_is_idempotent_and_closes_resolved`, `test_stale_event_is_rejected_on_action` |
| H. What-if: frozen snapshot, exactly one changed constraint (or policy), fleet vs policy effects, changed pickup ids, unchanged results reported, up to three per plan, cannot be approved; "prepare for review" is the normal fresh replan | `agent/scenarios.py` | `test_scenario_is_frozen_isolated_and_unapprovable` |
| Management reports: the server computes every figure; the model writes sentences around named slots; text with its own digits, time words, promises, unknown slots or an invented link between two figures is rejected and a labelled template is used | `agent/reports.py` | `tests/test_agent_insights.py` |
| Municipal knowledge answers: hybrid keyword + embedding search over a small curated collection and live category targets; every sentence needs a retrieved citation, and an unsupported question is declined | `agent/retrieval.py`, `agent/knowledge/municipal.json` | `tests/test_agent_insights.py` |
| CityPulse forecasts with a backtest shown next to each forecast; synthetic history is counted and labelled | `logic/citypulse.py` | `tests/test_agent_insights.py` |
| Citizen updates: staff ask for a draft, edit it and press send; each recipient gets their own name and report number; a status change after drafting makes the draft stale (`409`); sending is idempotent and in-app only | `agent/updates.py` | `tests/test_agent_insights.py` |
| Values only the model read from a goal need a real quote from it, and are shown as `modelSuggested` until the admin confirms them | `orchestrator.verified_fields` | `tests/test_agent_insights.py` |
| Route map with one colour per vehicle, stop order, depot and deferred requests; straight lines, labelled as such | `apps/admin-web/src/components/citybrain/RouteMap.tsx` | browser check |
| Persistence | Alembic `0003_citybrain_agents` (6 additive tables, RLS on) | `tests/test_migrations.py` incl. `test_delivery_revision_upgrades_to_citybrain_head` (ran on disposable PostgreSQL 16 in this session) |
| Evaluation harness (offline) | `backend/ai_eval/agent/` | first run recorded, see below |
| Command Center planner page and citizen conversation panel | `apps/admin-web/src/app/(app)/citybrain/`, `apps/web` | see the frontend section of the progress record in `implementation.md` |

## Live provider run

Run `EVAL-20261219T152411Z-live` (19 December 2026), prompts v2, `gemini-3.5-flash-lite` with `gemini-3.1-flash-lite` as backup, paced to 12 provider calls a minute:

- 8 planning scenarios: every required role was model-backed in all 8 (`source: "model"`), with no errors and no fallback.
- All 8 ended with the same totals as the deterministic plan. The model chooses tools and delegation; it does not improve coverage or distance.
- Planning took 16.8 s at the median and 19.1 s at the 95th percentile, excluding the pacing between scenarios.
- The planner and citizen held-out scores in that record come from the rules, not from the model.

The free quota returned HTTP 429 after roughly 30 calls in a minute during manual testing. A 429 or 503 switches to the backup model once, then to the labelled deterministic path.

## Egyptian Arabic evaluation (unseen set, live)

Run `LANG-20261219T155339Z-live` (19 December 2026), prompts v3. This was the only run of `ai_eval/agent/dataset_v2/` before anything in it was fixed, so these are the held-out numbers:

| Task | With the model | Rules only |
| --- | --- | --- |
| Report category | 23/24 | 20/24 |
| Emergency detection | 23/24 | 23/24 |
| Reported timing kept | 23/24 | 24/24 |
| Knowledge questions answered correctly | 10/12 | not run |
| Unanswerable questions declined | 6/6 | not run |
| Planner goal, exact match | not run | 18/32 |
| Planner goal, fields | not run | 73/91 |

The missed emergency was a dog bite with bleeding; bleeding is now an emergency rule. After the misses were fixed the rules score 31/32 (planner), 21/24 (category), 24/24 (emergency) and 24/24 (timing) on the same items. **That set is now development data**: quote the table above, not the later scores, and write a new set before claiming an improvement. Still wrong: Q04, Q27, R14, R17, R20.

## Simulated or synthetic

- **Forecast history.** `python -m scripts.seed_demo_history` adds about ten weeks of closed reports with ids starting `INC-DEMO-`; `--remove` deletes them. The CityPulse page and the reports say when they are present. Forecasts, late-risk percentages and the backtest built on them show that the feature works, not that it is accurate for Cairo.

- All acceptance and evaluation pickups are synthetic (`RCY-DEMO-*` in the district "مدينة نصر ثان (بيانات تجريبية)", plus generated evaluation scenarios). Fleet sizes and capacities are scenario inputs; nothing reads live fleet availability.
- The 80/45/35/20 kg fixture illustrates a policy trade-off. It is not a pilot outcome.
- Distances are straight-line Haversine planning distances, not road travel time.
- Evaluation labels were written by Claude and have not been reviewed by native Egyptian-Arabic speakers.

## Not verified / not done

- **Baseline C (single agent) has not been run.** The live evaluation covers the three-agent path only, on 8 scenarios, which is too few to claim a success rate.
- **No human review** of the Arabic datasets, no reviewer ratings (1–5), no field or collector feedback.
- **Rate limits are single-process** (`agent/limits.py`). Several workers each allow the limit.
- **The plan summary is still a template.** The model writes the citizen draft or question, plan explanations, reports, knowledge answers and citizen updates, each inside server checks and labelled when the template was used instead.
- **CityPulse accuracy on real data is unknown.** The method is a four-week average with a range from past errors. Vehicle-change events are not implemented.
- **The knowledge collection is small** (23 passages). Legal passages are summaries of press and published sources, not official texts, and have not been reviewed by a lawyer or the municipality.
- **Multimodal intake inside the assistant and a CityServe agent** are not started.
- **Submission package checks** (team eligibility, faculty letter, finalist instructions) cannot be verified from the repository.

## First evaluation failures, since fixed (offline run `EVAL-20261215T082027Z-offline`)

Planner held-out set (40 items): 31 exact, field accuracy 0.892, clarification precision 1.0 / recall 0.667. Misses: number words without a digit for 3+ vehicles in formal Arabic (`ثلاث سيارات`, `تلات عربيات`, `أربع سيارات`), the Arabic decimal separator `٫`, a correction that names the old count first (`مش ٣ عربيات، خليها اتنين`), plural capacity without a count (`العربيات تشيل ١٢٠ كيلو` should ask), and two negations (`مش عايز أزود`, `يُرجى عدم زيادة`). These were fixed on 19 December 2026 (40/40 on this set, which is now development data); the newer unseen set is above.

## Configuration (names only)

`CITYBRAIN_AGENT_ENABLED`, `GEMINI_API_KEY`, `CITYBRAIN_AGENT_MODEL` (falls back to `GEMINI_MODEL`), `CITYBRAIN_AGENT_BACKUP_MODEL` (used once after a 429 or 503), `CITYBRAIN_CONVERSATION_TTL_HOURS` (default 24).
