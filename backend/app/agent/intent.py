"""Typed intents, the roles each path requires, and the request fields it needs."""

from __future__ import annotations

from app.agent.arabic import GoalInterpretation

# Required roles per path (CityBrain always coordinates). Roles not listed must never run.
PATHS: dict[str, dict] = {
    "collection_plan": {"actors": {"admin"}, "required": ["cityops", "citycycle"], "outcome": "plan"},
    "repeated_complaints": {"actors": {"admin"}, "required": ["cityops"], "outcome": "findings"},
    "budget_and_fleet": {"actors": {"admin"}, "required": ["cityops"], "outcome": "findings"},
    "overdue_advisory": {"actors": {"system"}, "required": ["cityops"], "outcome": "advisory"},
    "report_issue": {"actors": {"citizen"}, "required": ["fixfirst"], "outcome": "draft"},
    "mixed_scope": {"actors": {"admin"}, "required": [], "outcome": "clarification"},
}


def allowed_intents(actor_role: str) -> list[str]:
    return sorted(k for k, v in PATHS.items() if actor_role in v["actors"])


def classify(interp: GoalInterpretation, actor_role: str) -> str:
    """Deterministic routing rule. A model may propose an intent; the dispatcher checks it against this set."""
    if actor_role == "citizen":
        return "report_issue"
    if interp.mentions_repeated:
        return "repeated_complaints"
    if interp.budget_egp is not None:
        return "budget_and_fleet"
    if interp.mentions_incident and interp.vehicle_count is not None:
        return "mixed_scope"
    return "collection_plan"
