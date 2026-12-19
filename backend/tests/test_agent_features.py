"""Arabic interpretation, explanations, scenarios, memory, routing paths and overdue events."""

from datetime import UTC, date, datetime, timedelta

import pytest

from app.agent import limits
from app.agent.arabic import interpret_goal, normalize
from app.agent.events import scan_overdue
from app.agent.fixtures import DEMO_DEPOT, DEMO_DISTRICT, seed_agent_fixture
from app.agent.memory import deferral_history, procedures
from app.agent.provider import ScriptedProvider, set_provider
from app.models import AgentEvent, AgentPlan, Category, Incident, RecyclingPickup, WorkOrder

SERVICE_DATE = (datetime.now(UTC) + timedelta(days=1)).date().isoformat()


@pytest.fixture(autouse=True)
def _setup(db):
    seed_agent_fixture(db)
    db.commit()
    set_provider(None)
    limits.reset()
    yield
    set_provider("unset")
    limits.reset()


def _plan(client, admin_h, vehicles=1, key="k", district=DEMO_DISTRICT, service_date=SERVICE_DATE):
    body = {
        "district": district,
        "serviceDate": service_date,
        "constraints": {"vehicleCount": vehicles, "capacityKg": 100, "depot": DEMO_DEPOT},
    }
    r = client.post("/admin/agent/runs", json=body, headers={**admin_h, "Idempotency-Key": key})
    assert r.status_code == 200, r.text
    return r.json()["plan"]


def _approve(client, admin_h, plan, policy, key):
    alt = next(a for a in plan["alternatives"] if a["policy"] == policy)
    return client.post(
        f"/admin/agent/plans/{plan['planId']}/approve",
        json={
            "expectedRevision": plan["revision"],
            "selectedPolicy": policy,
            "artifactHash": alt["artifactHash"],
            "snapshotFingerprint": plan["snapshot"]["fingerprint"],
        },
        headers={**admin_h, "Idempotency-Key": key},
    )


# --- A. Arabic ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("goal", "expected"),
    [
        (
            "معانا عربيتين، كل واحدة تشيل ١٠٠ كيلو",
            {"vehicleCount": 2, "capacityKg": 100.0, "capacityScope": "per_vehicle"},
        ),
        ("معانا عربيتين حمولتهم ١٠٠ كيلو", {"vehicleCount": 2, "capacityScope": "ambiguous"}),
        ("عربية عطلت، خلّيها واحدة بنفس الحمولة", {"vehicleCount": 1, "fleetChange": "breakdown", "sameCapacity": True}),
        ("ما تزودش العربيات", {"noFleetIncrease": True}),
        ("٣ عربيات و٥٠ كيلو إجمالي", {"vehicleCount": 3, "capacityKg": 50.0, "capacityScope": "total"}),
    ],
)
def test_goal_interpretation(goal, expected):
    out = interpret_goal(goal, today=date(2026, 12, 15)).public()
    for key, value in expected.items():
        assert out[key] == value, (key, out)


def test_relative_dates_resolve_against_cairo_run_date():
    today = date(2026, 12, 31)
    assert interpret_goal("خطط لبكرة", today=today).service_date == "2027-01-01"
    assert interpret_goal("بعد بكره", today=today).service_date == "2027-01-02"
    assert interpret_goal("النهارده", today=today).service_date == "2026-12-31"
    assert normalize("١٢٣ إمبارح") == "123 امبارح"


# --- E. routing paths -----------------------------------------------------------------------------


def test_repeated_complaints_uses_only_cityops(client, admin_h):
    r = client.post(
        "/admin/agent/runs",
        json={"goal": "في شكاوي متكررة عن الحفر في الحي؟"},
        headers={**admin_h, "Idempotency-Key": "rc"},
    ).json()
    assert r["intent"] == "repeated_complaints"
    assert [t["role"] for t in r["tasks"]] == ["cityops"]
    assert r["providerUsage"]["solves"] == 0 and r["plan"] is None
    assert "repeatedClusters" in r["findings"] and "nothing is merged" in r["findings"]["note"]


def test_budget_and_fleet_stay_separate(client, admin_h):
    r = client.post(
        "/admin/agent/runs", json={"goal": "معايا ٢٠ ألف جنيه وعربيتين"}, headers={**admin_h, "Idempotency-Key": "bf"}
    ).json()
    assert r["intent"] == "budget_and_fleet"
    f = r["findings"]
    assert f["repairBudget"]["budgetEgp"] == 20000 and f["collection"]["vehicleCount"] == 2
    assert "joint optimum" in f["disclosure"]
    assert r["providerUsage"]["solves"] == 0


def test_mixed_incident_and_pickup_request_surfaces_scope_limit(client, admin_h):
    r = client.post(
        "/admin/agent/runs",
        json={"goal": "في ماسورة مكسورة ومعانا عربيتين للجمع"},
        headers={**admin_h, "Idempotency-Key": "mx"},
    ).json()
    assert r["status"] == "needs_input" and r["reasonCode"] == "mixed_scope" and r["tasks"] == []


# --- C. explanations --------------------------------------------------------------------------------


def test_deferral_explanation_cites_both_artifacts(client, admin_h):
    plan = _plan(client, admin_h)
    r = client.post(f"/admin/agent/plans/{plan['planId']}/explain", json={"policy": "smallest_first"}, headers=admin_h)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["pickupId"] == "RCY-DEMO-01" and data["source"] == "template"
    assert "3 طلبات" in data["textAr"] and "الأقدم أولاً" in data["textAr"]
    assert len(data["evidenceIds"]) == 2
    # Outside the authorized plan: no household details.
    out = client.post(
        f"/admin/agent/plans/{plan['planId']}/explain",
        json={"policy": "smallest_first", "pickupId": "RCY-3001"},
        headers=admin_h,
    )
    assert out.status_code == 404 and "lat" not in out.text


def test_generated_explanation_is_slot_filled_and_validated(client, admin_h):
    plan = _plan(client, admin_h)
    alt = next(a for a in plan["alternatives"] if a["policy"] == "smallest_first")
    good = {
        "segments": [
            {"text": "الطلب"},
            {"slot": "pickupId"},
            {"text": "اتأجل لأن"},
            {"slot": "servedCount"},
            {"text": "طلبات تانية ملت العربية، وفي خطة"},
            {"slot": "otherPolicy"},
            {"text": "بيتخدم."},
        ],
        "reasonCodes": ["capacity"],
        "evidenceIds": [alt["artifactHash"][:12]],
    }
    set_provider(ScriptedProvider({"explanation": [good]}))
    data = client.post(
        f"/admin/agent/plans/{plan['planId']}/explain", json={"policy": "smallest_first"}, headers=admin_h
    ).json()
    assert data["source"] == "model" and "RCY-DEMO-01" in data["textAr"] and "3" in data["textAr"]
    invented = {**good, "segments": [{"text": "هنجمعه الساعة ٥ ونوفر ٢٠٠ جنيه"}]}
    set_provider(ScriptedProvider({"explanation": [invented]}))
    data = client.post(
        f"/admin/agent/plans/{plan['planId']}/explain", json={"policy": "smallest_first"}, headers=admin_h
    ).json()
    assert data["source"] == "template" and data["fallbackReason"] == "rejected_generation"


# --- H. scenarios ---------------------------------------------------------------------------------


def test_scenario_is_frozen_isolated_and_unapprovable(client, admin_h, db):
    plan = _plan(client, admin_h, vehicles=2)
    url = f"/admin/agent/plans/{plan['planId']}/scenarios"
    assert client.post(url, json={"vehicleCount": 1, "capacityKg": 50}, headers=admin_h).status_code == 422
    # A pickup is accepted after planning: it stays in the frozen comparison...
    db.get(RecyclingPickup, "RCY-DEMO-03").status = "accepted"
    db.commit()
    sim = client.post(url, json={"vehicleCount": 1}, headers=admin_h).json()
    assert sim["isSimulation"] and sim["snapshot"]["frozen"]
    oldest = next(e for e in sim["effects"] if e["policy"] == "oldest_first")
    assert oldest["effectType"] == "fleet" and oldest["servedCount"] == [4, 2]
    all_ids = {i for a in sim["alternatives"] for i in a["served"] + [d["pickupId"] for d in a["deferred"]]}
    assert "RCY-DEMO-03" in all_ids
    # ...cannot be approved or replanned, and does not touch the current plan.
    assert (
        client.post(
            f"/admin/agent/plans/{sim['planId']}/approve",
            json={
                "expectedRevision": 1,
                "selectedPolicy": "oldest_first",
                "artifactHash": "a" * 64,
                "snapshotFingerprint": "b" * 64,
            },
            headers={**admin_h, "Idempotency-Key": "s"},
        ).status_code
        == 409
    )
    assert db.get(AgentPlan, plan["planId"]).status == "draft"
    # ...and "prepare for review" is the normal fresh replan, where the accepted pickup disappears.
    fresh = client.post(
        f"/admin/agent/plans/{plan['planId']}/replan",
        json={"constraints": {"vehicleCount": 1}},
        headers={**admin_h, "Idempotency-Key": "prep"},
    ).json()["plan"]
    fresh_ids = {i for a in fresh["alternatives"] for i in a["served"] + [d["pickupId"] for d in a["deferred"]]}
    assert "RCY-DEMO-03" not in fresh_ids
    policy = client.post(url, json={"policy": "smallest_first"}, headers=admin_h).json()
    assert policy["effects"][0]["effectType"] == "policy"
    client.post(url, json={"capacityKg": 150}, headers=admin_h)
    assert client.post(url, json={"vehicleCount": 3}, headers=admin_h).status_code == 429


# --- G. memory ------------------------------------------------------------------------------------


def test_deferral_history_counts_only_finalized_distinct_periods(client, admin_h, db):
    d1 = (datetime.now(UTC) + timedelta(days=1)).date().isoformat()
    d2 = (datetime.now(UTC) + timedelta(days=2)).date().isoformat()
    p1 = _plan(client, admin_h, key="a", service_date=d1)
    assert _approve(client, admin_h, p1, "smallest_first", "ap-a").status_code == 200
    p2 = _plan(client, admin_h, key="b", service_date=d2)
    rejected = client.post(
        f"/admin/agent/plans/{p2['planId']}/reject", json={"expectedRevision": 1, "comment": "لا"}, headers=admin_h
    )
    assert rejected.status_code == 200
    assert deferral_history(db, DEMO_DISTRICT, ["RCY-DEMO-01"])["RCY-DEMO-01"]["priorDeferrals"] == 1
    p3 = _plan(client, admin_h, key="c", service_date=d2)
    assert _approve(client, admin_h, p3, "smallest_first", "ap-c").status_code == 200
    p4 = _plan(client, admin_h, key="d", service_date=d2)
    smallest = next(a for a in p4["alternatives"] if a["policy"] == "smallest_first")
    first = next(d for d in smallest["deferred"] if d["pickupId"] == "RCY-DEMO-01")
    assert first["priorDeferrals"] == 2 and "2" in first["historyNoteAr"]
    # History never changes ranking: the same request is still the one deferred.
    assert smallest["oldestDeferredId"] == "RCY-DEMO-01"


def test_semantic_procedures_are_versioned_and_explicitly_empty():
    hit = procedures("approval")
    assert hit["results"] and hit["results"][0]["version"] == 1
    assert procedures("refrigerator_disposal") == {
        "collectionVersion": "procedures-v1",
        "topic": "refrigerator_disposal",
        "results": [],
        "empty": True,
    }


# --- G. events ------------------------------------------------------------------------------------


def _overdue_work_order(db):
    cat = db.query(Category).filter(Category.id == "pothole").one()
    inc = Incident(
        id="INC-AGT-1",
        category_id="pothole",
        title="حفرة تجريبية",
        lat=30.05,
        lng=31.33,
        address="تجريبي",
        status="assigned",
        created_at=datetime.now(UTC) - timedelta(days=cat.target_days + 3),
    )
    db.add(inc)
    db.flush()
    wo = WorkOrder(id="WO-AGT-1", incident_id=inc.id, department_id="roads", status="assigned")
    db.add(wo)
    db.commit()
    return inc, wo


def test_overdue_scan_is_idempotent_and_closes_resolved(client, admin_h, db):
    inc, wo = _overdue_work_order(db)
    first = scan_overdue(db)
    second = scan_overdue(db)
    mine = [e for e in db.query(AgentEvent).all() if e.entity_id == "WO-AGT-1"]
    assert len(mine) == 1 and mine[0].event_id if False else len(mine) == 1
    assert mine[0].advisory and "WO-AGT-1" in mine[0].advisory["textAr"] and mine[0].run_id
    assert mine[0].id in first["created"] and mine[0].id not in second["created"]
    assert db.get(WorkOrder, "WO-AGT-1").status.value == "assigned"  # advisory never mutates
    inbox = client.get("/admin/agent/events", headers=admin_h).json()["items"]
    assert any(e["evidence"]["workOrderId"] == "WO-AGT-1" for e in inbox)
    wo.status = "done"
    db.commit()
    third = scan_overdue(db)
    assert mine[0].id in third["resolved"] and not [i for i in third["created"] if i == mine[0].id]
    assert client.post(f"/admin/agent/events/{mine[0].id}/dismiss", headers=admin_h).status_code == 409


def test_stale_event_is_rejected_on_action(client, admin_h, db):
    inc, wo = _overdue_work_order(db)
    scan_overdue(db)
    event = db.query(AgentEvent).filter(AgentEvent.entity_id == "WO-AGT-1").one()
    wo.status = "done"
    db.commit()
    r = client.post(f"/admin/agent/events/{event.id}/request-plan", headers=admin_h)
    assert r.status_code == 409 and "stale" in r.text


def test_events_are_admin_only(client, roads_h):
    assert client.get("/admin/agent/events", headers=roads_h).status_code == 403
    assert client.post("/admin/agent/events/scan", headers=roads_h).status_code == 403
