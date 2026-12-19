"""CityBrain collection planning: acceptance fixture, policies, accounting, replanning and approval."""

from datetime import UTC, datetime, timedelta

import pytest

from app.agent import limits
from app.agent.context import load_snapshot
from app.agent.fixtures import DEMO_DEPOT, DEMO_DISTRICT, seed_agent_fixture
from app.agent.policies import reserve
from app.agent.provider import set_provider
from app.models import AgentPlan, RecyclingPickup, Weighing

SERVICE_DATE = (datetime.now(UTC) + timedelta(days=1)).date().isoformat()


@pytest.fixture(autouse=True)
def _no_provider():
    set_provider(None)
    limits.reset()
    yield
    set_provider("unset")
    limits.reset()


@pytest.fixture
def fixture_ids(db):
    ids = seed_agent_fixture(db)
    db.commit()
    return ids


def _body(vehicles=2, capacity=100, goal=""):
    return {
        "goal": goal,
        "district": DEMO_DISTRICT,
        "serviceDate": SERVICE_DATE,
        "constraints": {"vehicleCount": vehicles, "capacityKg": capacity, "depot": DEMO_DEPOT},
    }


def _run(client, admin_h, body, key="k1"):
    return client.post("/admin/agent/runs", json=body, headers={**admin_h, "Idempotency-Key": key})


def _alt(plan, policy):
    return next(a for a in plan["alternatives"] if a["policy"] == policy)


def test_first_fit_policies_match_acceptance_numbers(db, fixture_ids):
    snap = load_snapshot(db, DEMO_DISTRICT, SERVICE_DATE)
    assert [c.id for c in snap.candidates] == fixture_ids
    two = reserve(snap.candidates, "oldest_first", 2, 100)
    assert sorted(two.selected) == sorted(fixture_ids) and not two.deferred
    oldest = reserve(snap.candidates, "oldest_first", 1, 100)
    assert oldest.selected == ["RCY-DEMO-01", "RCY-DEMO-04"]
    smallest = reserve(snap.candidates, "smallest_first", 1, 100)
    assert smallest.selected == ["RCY-DEMO-04", "RCY-DEMO-03", "RCY-DEMO-02"]
    assert [d["pickupId"] for d in smallest.deferred] == ["RCY-DEMO-01"]


def test_two_vehicles_serve_all_and_policies_show_no_difference(client, admin_h, fixture_ids):
    r = _run(client, admin_h, _body())
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["status"] == "degraded" and data["source"] == "fallback"  # no provider configured: labelled
    plan = data["plan"]
    for policy in ("oldest_first", "smallest_first"):
        alt = _alt(plan, policy)
        assert alt["status"] == "valid"
        assert alt["totals"]["servedCount"] == 4 and alt["totals"]["estimatedKg"] == 180
    assert plan["comparison"]["noDifference"] is True
    assert data["providerUsage"]["solverCalls"] == 1  # identical candidate sets share one solve
    roles = [a["role"] for a in data["agents"] if a["participated"]]
    assert roles == ["citybrain", "cityops", "citycycle"]


def test_one_vehicle_tradeoff_through_api(client, admin_h, fixture_ids):
    data = _run(client, admin_h, _body(vehicles=1)).json()
    plan = data["plan"]
    oldest, smallest = _alt(plan, "oldest_first"), _alt(plan, "smallest_first")
    assert oldest["totals"]["servedCount"] == 2 and oldest["totals"]["estimatedKg"] == 100
    assert smallest["totals"]["servedCount"] == 3 and smallest["totals"]["estimatedKg"] == 100
    assert smallest["oldestDeferredId"] == "RCY-DEMO-01"
    assert {d["reason"] for d in smallest["deferred"]} == {"capacity"}
    assert plan["comparison"]["noDifference"] is False
    assert data["providerUsage"]["solves"] == 2


def test_every_candidate_accounted_once(client, admin_h, db, fixture_ids):
    bad = db.get(RecyclingPickup, "RCY-DEMO-04")
    bad.items = [{"materialId": "paper_cardboard", "estimatedKg": 0}]
    db.commit()
    plan = _run(client, admin_h, _body(vehicles=1)).json()["plan"]
    assert plan["snapshot"]["excluded"] == [{"pickupId": "RCY-DEMO-04", "reason": "missing_or_invalid_weight"}]
    for alt in plan["alternatives"]:
        ids = alt["served"] + [d["pickupId"] for d in alt["deferred"]]
        assert sorted(ids) == ["RCY-DEMO-01", "RCY-DEMO-02", "RCY-DEMO-03"]
        assert len(ids) == len(set(ids))


def test_planning_and_approval_never_mutate_operations(client, admin_h, db, fixture_ids):
    before = [(p.id, p.status, p.collector_id) for p in db.query(RecyclingPickup).order_by(RecyclingPickup.id)]
    weighings = db.query(Weighing).count()
    data = _run(client, admin_h, _body(vehicles=1)).json()
    plan = data["plan"]
    alt = _alt(plan, "smallest_first")
    r = client.post(
        f"/admin/agent/plans/{plan['planId']}/approve",
        json={
            "expectedRevision": 1,
            "selectedPolicy": "smallest_first",
            "artifactHash": alt["artifactHash"],
            "snapshotFingerprint": plan["snapshot"]["fingerprint"],
        },
        headers={**admin_h, "Idempotency-Key": "ap1"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["plan"]["approvalStatus"] == "approved"
    db.expire_all()
    after = [(p.id, p.status, p.collector_id) for p in db.query(RecyclingPickup).order_by(RecyclingPickup.id)]
    assert before == after and db.query(Weighing).count() == weighings
    # Identical retry returns the original result; a changed body with the same key conflicts.
    again = client.post(
        f"/admin/agent/plans/{plan['planId']}/approve",
        json={
            "expectedRevision": 1,
            "selectedPolicy": "smallest_first",
            "artifactHash": alt["artifactHash"],
            "snapshotFingerprint": plan["snapshot"]["fingerprint"],
        },
        headers={**admin_h, "Idempotency-Key": "ap1"},
    )
    assert again.status_code == 200 and again.json()["replayed"] is True
    other = _alt(plan, "oldest_first")
    conflict = client.post(
        f"/admin/agent/plans/{plan['planId']}/approve",
        json={
            "expectedRevision": 1,
            "selectedPolicy": "oldest_first",
            "artifactHash": other["artifactHash"],
            "snapshotFingerprint": plan["snapshot"]["fingerprint"],
        },
        headers={**admin_h, "Idempotency-Key": "ap1"},
    )
    assert conflict.status_code == 409


def test_approval_rejects_tampering_and_stale_data(client, admin_h, db, fixture_ids):
    plan = _run(client, admin_h, _body(vehicles=1)).json()["plan"]
    alt = _alt(plan, "oldest_first")
    base = {
        "expectedRevision": 1,
        "selectedPolicy": "oldest_first",
        "artifactHash": alt["artifactHash"],
        "snapshotFingerprint": plan["snapshot"]["fingerprint"],
    }
    url = f"/admin/agent/plans/{plan['planId']}/approve"
    assert (
        client.post(
            url, json={**base, "artifactHash": "0" * 64}, headers={**admin_h, "Idempotency-Key": "a"}
        ).status_code
        == 409
    )
    assert (
        client.post(url, json={**base, "expectedRevision": 2}, headers={**admin_h, "Idempotency-Key": "b"}).status_code
        == 409
    )
    # A served pickup gets accepted by a collector after planning: approval must refuse.
    p = db.get(RecyclingPickup, "RCY-DEMO-01")
    p.status = "accepted"
    db.commit()
    r = client.post(url, json=base, headers={**admin_h, "Idempotency-Key": "c"})
    assert r.status_code == 409 and "RCY-DEMO-01" in r.text


def test_expired_plan_cannot_be_approved(client, admin_h, db, fixture_ids):
    plan = _run(client, admin_h, _body(vehicles=1)).json()["plan"]
    row = db.get(AgentPlan, plan["planId"])
    row.expires_at = datetime(2020, 1, 1)
    db.commit()
    alt = _alt(plan, "oldest_first")
    r = client.post(
        f"/admin/agent/plans/{plan['planId']}/approve",
        json={
            "expectedRevision": 1,
            "selectedPolicy": "oldest_first",
            "artifactHash": alt["artifactHash"],
            "snapshotFingerprint": plan["snapshot"]["fingerprint"],
        },
        headers={**admin_h, "Idempotency-Key": "x"},
    )
    assert r.status_code == 409 and "expired" in r.text


def test_replan_two_to_one_uses_fresh_snapshot_and_supersedes(client, admin_h, db, fixture_ids):
    first = _run(client, admin_h, _body()).json()["plan"]
    # Data changes between revisions: one pickup gets accepted by a collector.
    db.get(RecyclingPickup, "RCY-DEMO-02").status = "accepted"
    db.commit()
    r = client.post(
        f"/admin/agent/plans/{first['planId']}/replan",
        json={"goal": "عربية عطلت، خلّيها واحدة بنفس الحمولة", "confirmInterpreted": True},
        headers={**admin_h, "Idempotency-Key": "r1"},
    )
    assert r.status_code == 200, r.text
    second = r.json()["plan"]
    assert second["revision"] == 2 and second["parentPlanId"] == first["planId"]
    assert second["constraints"]["vehicleCount"] == 1 and second["constraints"]["capacityKg"] == 100
    assert second["snapshot"]["fingerprint"] != first["snapshot"]["fingerprint"]
    comp = second["revisionComparison"]
    assert comp["dataChanges"]["noLongerAvailable"] == ["RCY-DEMO-02"]
    assert db.get(AgentPlan, first["planId"]).status == "superseded"
    # The superseded revision can no longer be replanned or approved.
    again = client.post(
        f"/admin/agent/plans/{first['planId']}/replan",
        json={"constraints": {"vehicleCount": 1}},
        headers={**admin_h, "Idempotency-Key": "r2"},
    )
    assert again.status_code == 409


def test_replan_requires_confirmation_and_never_increases_fleet(client, admin_h, fixture_ids):
    first = _run(client, admin_h, _body()).json()["plan"]
    pending = client.post(
        f"/admin/agent/plans/{first['planId']}/replan",
        json={"goal": "عربية عطلت، خلّيها واحدة بنفس الحمولة"},
        headers={**admin_h, "Idempotency-Key": "p1"},
    ).json()
    assert pending["status"] == "needs_input" and pending["reasonCode"] == "confirm_interpreted"
    assert pending["interpreted"] == {"vehicleCount": 1} and pending["plan"] is None
    blocked = client.post(
        f"/admin/agent/plans/{first['planId']}/replan",
        json={"goal": "ما تزودش العربيات", "constraints": {"vehicleCount": 3}},
        headers={**admin_h, "Idempotency-Key": "p2"},
    ).json()
    assert blocked["status"] == "needs_input" and blocked["reasonCode"] == "fleet_increase_forbidden"


def test_idempotent_create_and_key_conflict(client, admin_h, fixture_ids):
    a = _run(client, admin_h, _body(), key="same").json()
    b = _run(client, admin_h, _body(), key="same").json()
    assert a["runId"] == b["runId"]
    c = _run(client, admin_h, _body(vehicles=1), key="same")
    assert c.status_code == 409
    assert client.post("/admin/agent/runs", json=_body(), headers=admin_h).status_code == 400


def test_authorization_boundaries(client, admin_h, roads_h, citizen_h, fixture_ids):
    body = _body()
    assert client.post("/admin/agent/runs", json=body, headers={"Idempotency-Key": "z"}).status_code == 401
    assert client.post("/admin/agent/runs", json=body, headers={**roads_h, "Idempotency-Key": "z"}).status_code == 403
    cit = {**citizen_h, "Idempotency-Key": "z"}
    assert client.post("/admin/agent/runs", json=body, headers=cit).status_code == 403
    run = _run(client, admin_h, body).json()
    assert client.get(f"/admin/agent/runs/{run['runId']}", headers=roads_h).status_code == 403
    assert client.get(f"/admin/agent/runs/{run['runId']}", headers=admin_h).status_code == 200
    # Caller-supplied role/scope fields are rejected by the strict schema.
    assert _run(client, admin_h, {**body, "role": "admin"}, key="q").status_code == 422


def test_unknown_district_and_missing_fields(client, admin_h, fixture_ids):
    r = _run(client, admin_h, {**_body(), "district": "حي غير موجود"}).json()
    assert r["status"] == "needs_input" and r["reasonCode"] == "unsupported_district"
    r = _run(
        client, admin_h, {"goal": "خطط للجمع", "district": DEMO_DISTRICT, "serviceDate": SERVICE_DATE}, key="m"
    ).json()
    assert r["reasonCode"] == "missing_fields"
    assert set(r["missingFields"]) == {"vehicleCount", "capacityKg", "depot"}


def test_no_eligible_pickups_is_a_valid_zero_work_result(client, admin_h, db):
    seed_agent_fixture(db, district="حي فاضي تجريبي")
    for p in db.query(RecyclingPickup).filter(RecyclingPickup.district == "حي فاضي تجريبي"):
        p.status = "cancelled"
    db.commit()
    r = _run(client, admin_h, {**_body(), "district": "حي فاضي تجريبي"}).json()
    assert r["plan"]["snapshot"]["eligibleCount"] == 0
    assert all(a["totals"]["servedCount"] == 0 for a in r["plan"]["alternatives"])


def test_ambiguous_capacity_asks_before_any_solver_call(client, admin_h, fixture_ids):
    body = {
        "goal": "معانا عربيتين حمولتهم ١٠٠ كيلو",
        "district": DEMO_DISTRICT,
        "serviceDate": SERVICE_DATE,
        "constraints": {"depot": DEMO_DEPOT},
    }
    r = _run(client, admin_h, body).json()
    assert r["status"] == "needs_input" and r["reasonCode"] == "clarification_required"
    assert r["questions"][0]["field"] == "capacityScope"
    assert r["providerUsage"]["solves"] == 0
    resolved = _run(
        client, admin_h, {**body, "capacityScope": "per_vehicle", "confirmInterpreted": True}, key="k2"
    ).json()
    assert resolved["plan"]["constraints"] == {"vehicleCount": 2, "capacityKg": 100.0, "depot": DEMO_DEPOT}


def test_goal_conflicting_with_form_is_not_overwritten(client, admin_h, fixture_ids):
    r = _run(client, admin_h, _body(vehicles=3, goal="معانا عربيتين، كل واحدة تشيل ١٠٠ كيلو")).json()
    assert r["reasonCode"] == "constraint_conflict"
    assert r["conflicts"][0] == {"field": "vehicleCount", "form": 3, "goal": 2}
