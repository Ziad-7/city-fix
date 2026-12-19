# Pilot proposal (one page, draft)

**District:** one district chosen with the operator (candidate: حي مدينة نصر أول). **Operator:** the district's recycling/cleaning unit — to be named after agreement. **Duration:** 4 weeks after approval.

**What is tested:** whether staff find the two-policy comparison useful when the fleet changes, and whether residents can turn everyday Arabic into complete reports without staff rewriting them. CityBrain only proposes; staff approve and dispatch through their existing process.

**Success measures (decided before starting):**

| Measure | How it is collected |
| --- | --- |
| Share of plans staff approve without edits | Approval records (`agent_plans`) |
| Households served per vehicle-day and oldest waiting request, per policy | Approved plans vs completed pickups |
| Requests deferred in 2+ approved plans | `deferral_history` |
| Citizen drafts submitted without staff correction | Reports linked to assistant conversations (needs a consented flag) |
| Staff clarity rating (1–5) of explanations | Short anonymous form, consented |

**Review process:** weekly 30-minute review with the operator; any explanation that states an unsupported fact is logged and fixed before the next week. Stop rules: any approval that changed a pickup automatically, or any household data shown outside the admin role.

**Not claimed:** fuel or cost savings, CO₂, road travel times (distances are straight-line), or any outcome before the pilot runs.
