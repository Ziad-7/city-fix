"""FixFirst citizen conversation: owner isolation, drafts, corrections, emergencies, no unconfirmed writes."""

import pytest

from app.agent import limits
from app.agent.provider import set_provider
from app.models import Report

LEAK = "في ماسورة مكسورة قدام البيت والمياه مغرقة الشارع من امبارح"
PIN = {"lat": 30.0561, "lng": 31.3301}


@pytest.fixture(autouse=True)
def _setup():
    set_provider(None)
    limits.reset()
    yield
    set_provider("unset")
    limits.reset()


def _turn(client, headers, **body):
    r = client.post("/me/assistant/turns", json=body, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_water_leak_dialogue_asks_location_then_drafts_without_filing(client, citizen_h, db):
    reports_before = db.query(Report).count()
    first = _turn(client, citizen_h, text=LEAK)
    assert first["kind"] == "question" and "location" in first["missingFields"]
    assert first["suggestedCategory"] == "water_pipe_burst"
    assert first["facts"]["timing"] == "من امبارح"
    second = _turn(
        client,
        citizen_h,
        text="شارع عباس العقاد عند الصيدلية",
        conversationId=first["conversationId"],
        draftVersion=first["draftVersion"],
        pin=PIN,
    )
    assert second["kind"] == "draft"
    draft = second["draft"]["textAr"]
    assert "من امبارح" in draft and "عباس العقاد" in draft
    assert second["draft"]["severityConfirmed"] is False and "غير مؤكدين" in draft
    for invented in ("سبب", "مصاب", "هيتصلح"):
        assert invented not in draft.replace("السبب غير", "")
    assert second["submitted"] is False and db.query(Report).count() == reports_before


def test_correction_updates_timing_and_invalidates_previous_draft(client, citizen_h):
    first = _turn(client, citizen_h, text=LEAK, pin=PIN)
    assert first["kind"] == "draft"
    fixed = _turn(
        client,
        citizen_h,
        text="لا مش من امبارح، من يومين",
        conversationId=first["conversationId"],
        draftVersion=first["draftVersion"],
    )
    assert fixed["facts"]["timing"] == "من يومين" and fixed["previousDraftInvalidated"] is True
    assert "من يومين" in fixed["draft"]["textAr"] and fixed["draftVersion"] == first["draftVersion"] + 1
    stale = client.post(
        "/me/assistant/turns",
        headers=citizen_h,
        json={"text": "تعديل", "conversationId": first["conversationId"], "draftVersion": first["draftVersion"]},
    )
    assert stale.status_code == 409


def test_conversation_is_owner_bound_and_deletable(client, citizen_h, other_citizen_h, admin_h):
    first = _turn(client, citizen_h, text=LEAK)
    cid = first["conversationId"]
    assert client.get(f"/me/assistant/conversations/{cid}", headers=other_citizen_h).status_code == 404
    hijack = client.post("/me/assistant/turns", headers=other_citizen_h, json={"text": "x", "conversationId": cid})
    assert hijack.status_code == 404
    assert client.post("/me/assistant/turns", headers=admin_h, json={"text": LEAK}).status_code == 403
    assert client.delete(f"/me/assistant/conversations/{cid}", headers=citizen_h).status_code == 204
    assert client.get(f"/me/assistant/conversations/{cid}", headers=citizen_h).status_code == 404


def test_emergency_rules_apply_immediately(client, citizen_h):
    r = _turn(client, citizen_h, text="في ريحه غاز جامدة في العمارة")
    assert r["emergency"] and r["emergency"]["emergency"] is True
    assert r["suggestedSeverity"] == "critical"


def test_duplicate_candidates_are_suggested_not_merged(client, citizen_h, db):
    from app.models import Incident

    inc = db.query(Incident).filter(Incident.category_id == "water_pipe_burst").first()
    if inc is None:
        pytest.skip("seed has no water incident")
    r = _turn(client, citizen_h, text="ماسورة مكسورة والمية بتطلع", pin={"lat": inc.lat, "lng": inc.lng})
    assert isinstance(r["duplicateCandidates"], list)
    assert r["submitted"] is False
