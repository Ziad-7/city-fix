"""CityPulse forecasts, grounded reports, knowledge answers, citizen updates and Arabic understanding (Phase 3)."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from app.agent import limits, reports, retrieval, updates
from app.agent.arabic import interpret_goal
from app.agent.explanations import tidy
from app.agent.fixtures import DEMO_DEPOT, DEMO_DISTRICT, seed_agent_fixture
from app.agent.incident import check_draft, check_question
from app.agent.orchestrator import verified_fields
from app.agent.provider import ProviderFailure, ScriptedProvider, set_provider
from app.agent.reports import build_facts, render_report, template_sections
from app.ai.keywords import classify_keywords
from app.logic.citypulse import citypulse, forecast_series, survival
from app.models import ActivityLog, AgentPlan, Incident, Notification, RecyclingPickup, Report

ADMIN = {"sub": "admin", "role": "admin", "department": ""}


@pytest.fixture(autouse=True)
def _setup():
    set_provider(None)
    limits.reset()
    yield
    set_provider("unset")
    limits.reset()


# --- CityPulse -------------------------------------------------------------------------------------


def test_forecast_needs_four_weeks_and_reports_its_backtest():
    short = forecast_series([3, 4, 5])
    assert short["status"] == "insufficient_data" and short["expected"] is None and short["low"] is None
    steady = forecast_series([10, 10, 10, 10, 10, 10])
    assert steady["status"] == "ok" and steady["expected"] == 10
    assert steady["low"] < 10 < steady["high"]
    assert steady["backtest"] == {"n": 4, "mae": 0, "naiveMae": 0, "rangeCovered": 4}


def test_survival_counts_open_reports_as_censored():
    samples = [(10, True), (20, True), (30, False), (40, True)]
    assert survival(samples, 5) == 1
    assert survival(samples, 20) == pytest.approx(0.5)
    assert survival(samples, 35) == pytest.approx(0.5)  # the open report is not a resolution
    assert survival(samples, 40) == 0


def test_citypulse_is_read_only_and_scoped_to_the_department(client, db, admin_h, roads_h, citizen_h):
    before = db.query(ActivityLog).count()
    city = client.get("/admin/citypulse", headers=admin_h).json()
    roads = client.get("/admin/citypulse", headers=roads_h).json()
    assert city["scope"] == "city_wide" and roads["scope"] != "city_wide"
    assert roads["sla"]["openNotLate"] <= city["sla"]["openNotLate"]
    assert {i["departmentId"] for i in roads["sla"]["items"]} <= {roads["scope"]}
    assert client.get("/admin/citypulse", headers=citizen_h).status_code == 403
    assert client.get("/admin/citypulse").status_code == 401
    assert db.query(ActivityLog).count() == before


def test_due_date_risk_falls_back_to_a_labelled_rule_without_enough_history(db):
    for item in citypulse(db, ADMIN)["sla"]["items"]:
        if item["basis"] == "rule":
            assert item["chanceLate"] is None
        else:
            assert item["resolvedSamples"] >= 8 and 0 <= item["chanceLate"] <= 1


def test_demo_history_is_labelled_counted_and_removable(db):
    from scripts.seed_demo_history import add, remove

    plain = citypulse(db, ADMIN)
    assert plain["syntheticReports"] == 0
    added = add(db)
    db.flush()
    pulse = citypulse(db, ADMIN)
    assert pulse["syntheticReports"] == added and pulse["volume"]["total"]["status"] == "ok"
    assert pulse["volume"]["total"]["history"][-1] == sum(
        1 for i in db.query(Incident) if (datetime.now(UTC).replace(tzinfo=None) - i.created_at).days < 7
    )
    assert remove(db) == added
    db.flush()
    db.expire_all()
    assert citypulse(db, ADMIN)["syntheticReports"] == 0


# --- management reports ----------------------------------------------------------------------------


def _sections(**change):
    out = [
        {
            "id": "overview",
            "segments": [{"text": "سجلنا"}, {"fact": "created"}, {"text": "، ومعاهم"}, {"fact": "resolved"}],
        },
        {"id": "operations", "segments": [{"text": "وعندنا"}, {"fact": "overdue"}]},
    ]
    if change:
        out[0] = {**out[0], **change}
    return {"sections": out}


def test_report_numbers_come_from_the_database(db):
    data = build_facts(db, "week")
    facts = {f["id"]: f for f in data["facts"]}
    assert facts["open"]["value"] == sum(
        1 for i in db.query(Incident) if getattr(i.status, "value", i.status) not in ("resolved", "closed")
    )
    sections, reason = render_report(_sections(), data)
    assert reason is None and facts["created"]["display"] in sections[0]["textAr"]
    assert [s["id"] for s in template_sections(data)][:2] == ["overview", "operations"]


@pytest.mark.parametrize(
    ("segments", "reason"),
    [
        ([{"text": "سجلنا 12 بلاغ"}, {"fact": "created"}, {"fact": "resolved"}], "number_in_text"),
        ([{"text": "البلاغات زادت"}, {"fact": "created"}, {"fact": "resolved"}], "unsupported_claim"),
        ([{"text": "سجلنا النهاردة"}, {"fact": "created"}, {"fact": "resolved"}], "unsupported_claim"),
        ([{"text": "بسبب الإهمال"}, {"fact": "created"}, {"fact": "resolved"}], "unsupported_claim"),
        ([{"fact": "budget"}], "unknown_fact"),
        ([{"change": "created"}, {"fact": "created"}], "misplaced_change"),
        ([{"fact": "created"}], "missing_required_fact"),
    ],
)
def test_report_rejects_ungrounded_text(db, segments, reason):
    assert render_report(_sections(segments=segments), build_facts(db, "week")) == (None, reason)


def test_report_endpoint_labels_source_retries_once_and_is_admin_only(client, admin_h, roads_h):
    plain = client.post("/admin/agent/reports", json={"period": "week"}, headers=admin_h).json()
    assert plain["source"] == "template" and plain["fallbackReason"] == "no_provider"
    bad = _sections(segments=[{"text": "99"}, {"fact": "created"}])
    set_provider(ScriptedProvider({"report": [bad, _sections()]}))
    written = client.post("/admin/agent/reports", json={"period": "month"}, headers=admin_h).json()
    assert written["source"] == "model" and written["modelAttempts"] == 2 and written["fallbackReason"] is None
    set_provider(ScriptedProvider({"report": [bad, bad]}))
    rejected = client.post("/admin/agent/reports", json={"period": "day"}, headers=admin_h).json()
    assert rejected["source"] == "template" and rejected["fallbackReason"] == "number_in_text"
    listed = client.get("/admin/agent/reports", headers=admin_h).json()["items"]
    assert {plain["reportId"], written["reportId"], rejected["reportId"]} <= {r["reportId"] for r in listed}
    saved = client.get(f"/admin/agent/reports/{written['reportId']}", headers=admin_h).json()
    assert saved["sections"] == written["sections"]
    assert client.get("/admin/agent/reports", headers=roads_h).status_code == 403
    assert client.post("/admin/agent/reports", json={"period": "year"}, headers=admin_h).status_code == 422


# --- municipal knowledge ---------------------------------------------------------------------------

OIL = "أرمي زيت القلي فين؟"


def _ask(client, headers, question, path="/me/assistant/ask"):
    r = client.post(path, json={"question": question}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_knowledge_quotes_the_source_without_a_model(client, citizen_h):
    out = _ask(client, citizen_h, OIL)
    assert out["answered"] and out["source"] == "passage" and out["retrieval"] == "keyword"
    assert out["passages"][0]["id"] == "KB-SORT-OIL" and out["textAr"] == out["passages"][0]["textAr"]


def test_knowledge_abstains_and_never_calls_the_model_without_a_source(client, citizen_h):
    provider = ScriptedProvider({"knowledge": [{"answerable": True, "sentences": []}]})
    set_provider(provider)
    out = _ask(client, citizen_h, "مواعيد قطر إسكندرية إيه؟")
    assert out["answered"] is False and out["source"] == "none" and out["passages"] == []
    assert provider.calls == []


@pytest.mark.parametrize(
    ("sentence", "reason"),
    [
        ({"textAr": "اجمع زيت القلي وسلمه.", "citations": ["KB-MADE-UP"]}, "bad_citation"),
        ({"textAr": "اجمع زيت القلي في 47 إزازة.", "citations": ["KB-SORT-OIL"]}, "unsupported_number"),
        ({"textAr": "عربيات الإسعاف بتوصل للمستشفى بسرعة كبيرة.", "citations": ["KB-SORT-OIL"]}, "weak_support"),
    ],
)
def test_knowledge_rejects_unsupported_answers(client, citizen_h, sentence, reason):
    set_provider(ScriptedProvider({"knowledge": [{"answerable": True, "sentences": [sentence]}]}))
    out = _ask(client, citizen_h, OIL)
    assert out["source"] == "passage" and out["fallbackReason"] == reason


def test_citizens_never_see_staff_passages(client, db, admin_h, citizen_h):
    question = "اعتماد خطة الجمع بيحرك العربيات؟"
    staff_only = {p["id"] for p in retrieval.collection()["passages"] if p["audience"] == "staff"}
    assert staff_only
    assert not staff_only & {p["id"] for p in retrieval.passages_for(db, "citizen")}
    staff = _ask(client, admin_h, question, "/admin/agent/ask")
    assert staff["passages"][0]["id"] == "KB-PLAN-APPROVE"
    assert client.post("/admin/agent/ask", json={"question": question}, headers=citizen_h).status_code == 403
    assert client.post("/me/assistant/ask", json={"question": question}, headers=admin_h).status_code == 403


def test_every_passage_names_its_source_and_index_matches_the_text():
    passages = retrieval.collection()["passages"]
    assert len({p["id"] for p in passages}) == len(passages)
    for p in passages:
        assert p["source"] and p["audience"] in ("all", "staff")
        assert "/" not in p["source"]  # readers see a name, not a repository path
        if p.get("url"):
            assert p["url"].startswith("https://") and p["checkedOn"]
    assert {retrieval.passage_hash(p) for p in passages} == set(retrieval.stored_vectors())


# --- citizen updates -------------------------------------------------------------------------------


def _reported(db):
    return db.query(Report).filter(Report.incident_id == "INC-501").first()


def test_update_draft_sends_nothing_and_send_is_personal_and_idempotent(client, db, admin_h, citizen):
    before = db.query(Notification).count()
    draft = client.post("/admin/incidents/INC-501/update-draft", json={}, headers=admin_h).json()
    assert draft["source"] == "template" and draft["sent"] is False and draft["recipients"]["total"] >= 1
    assert db.query(Notification).count() == before
    body = {"textAr": draft["textAr"], "stateToken": draft["stateToken"]}
    assert client.post("/admin/incidents/INC-501/updates", json=body, headers=admin_h).status_code == 400
    headers = {**admin_h, "Idempotency-Key": "upd-1"}
    sent = client.post("/admin/incidents/INC-501/updates", json=body, headers=headers).json()
    assert sent == {"incidentId": "INC-501", "sentTo": draft["recipients"]["total"], "replayed": False}
    again = client.post("/admin/incidents/INC-501/updates", json=body, headers=headers).json()
    assert again["replayed"] is True and again["sentTo"] == sent["sentTo"]
    assert db.query(Notification).count() == before + sent["sentTo"]
    mine = [
        n
        for n in client.get("/notifications", headers=citizen["headers"]).json()["items"]
        if n["data"].get("type") == "staff_update"
    ]
    assert len(mine) == 1 and "{" not in mine[0]["body"]
    own = db.query(Report).filter(Report.reporter_id == citizen["id"], Report.incident_id == "INC-501").first()
    if own is not None:
        assert own.id in mine[0]["body"]


def test_update_goes_stale_when_the_status_changes(client, db, admin_h):
    draft = client.post("/admin/incidents/INC-501/update-draft", json={}, headers=admin_h).json()
    incident = db.get(Incident, "INC-501")
    current = getattr(incident.status, "value", incident.status)
    incident.status = "resolved" if current != "resolved" else "closed"
    db.flush()
    r = client.post(
        "/admin/incidents/INC-501/updates",
        json={"textAr": draft["textAr"], "stateToken": draft["stateToken"]},
        headers={**admin_h, "Idempotency-Key": "upd-2"},
    )
    assert r.status_code == 409


def test_updates_respect_department_scope_and_roles(client, db, roads_h, citizen_h):
    department = client.get("/admin/citypulse", headers=roads_h).json()["scope"]
    foreign = db.query(Incident).filter(Incident.department_id != department).first()
    url = f"/admin/incidents/{foreign.id}/update-draft"
    assert client.post(url, json={}, headers=roads_h).status_code == 403
    assert client.post(url, json={}, headers=citizen_h).status_code == 403
    assert client.post("/admin/incidents/INC-NONE/update-draft", json={}, headers=roads_h).status_code == 404


@pytest.mark.parametrize(
    ("segments", "reason"),
    [
        ([{"slot": "greeting"}, {"slot": "reportRef"}], "missing_required_slot"),
        (
            [{"slot": "greeting"}, {"slot": "reportRef"}, {"slot": "statusPhrase"}, {"text": "هيتصلح قريب"}],
            "unsupported_claim",
        ),
        (
            [{"slot": "greeting"}, {"slot": "reportRef"}, {"slot": "statusPhrase"}, {"text": "كمان 3 أيام"}],
            "number_in_text",
        ),
        ([{"slot": "greeting"}, {"slot": "address"}], "bad_slot"),
    ],
)
def test_generated_updates_cannot_promise_or_invent(db, segments, reason):
    facts = {**updates._facts(db, db.get(Incident, "INC-501")), "overdue": False}
    assert updates.render_update({"segments": segments}, facts) == (None, reason)


def test_late_reports_must_say_so(db):
    facts = {**updates._facts(db, db.get(Incident, "INC-501")), "overdue": True}
    segments = [{"slot": "greeting"}, {"slot": "reportRef"}, {"slot": "statusPhrase"}]
    assert updates.render_update({"segments": segments}, facts) == (None, "late_not_disclosed")
    assert "عدى المدة" in updates.template_update(facts)


# --- Arabic understanding --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("goal", "expected"),
    [
        ("تلات عربيات بكرة", {"vehicleCount": 3}),
        ("باستخدام أربع سيارات", {"vehicleCount": 4}),
        ("مش ٣ عربيات، خليها اتنين", {"vehicleCount": 2}),
        ("عربية بحمولة ١٠٠٫٥ كيلو للعربية", {"capacityKg": 100.5, "capacityScope": "per_vehicle"}),
        ("العربيات تشيل ١٢٠ كيلو", {"capacityScope": "ambiguous"}),
        ("مش عايز أزود عربيات", {"noFleetIncrease": True}),
        ("يُرجى عدم زيادة عدد المركبات", {"noFleetIncrease": True}),
        ("عربية واحدة بتشيل نص طن", {"vehicleCount": 1, "capacityKg": 500.0, "capacityScope": "per_vehicle"}),
        ("معانا خمسين ألف جنيه", {"budgetEgp": 50000}),
        ("لا استنى، مش عربيتين، هما تلاتة", {"vehicleCount": 3}),
        ("بعد غد بواسطة أربع مركبات", {"vehicleCount": 4}),
        ("فيه عربية باظت", {"fleetChange": "breakdown"}),
    ],
)
def test_goal_wording_that_used_to_be_missed(goal, expected):
    out = interpret_goal(goal).public()
    assert {k: out[k] for k in expected} == expected


@pytest.mark.parametrize(
    ("text", "category", "emergency"),
    [
        ("في ماسورة مكسورة من امبارح", "water_pipe_burst", False),
        ("سلك كهربا عريان جنب مدرسة", "exposed_wire", True),
        ("الرصيف مكسور ومحتاج تصليح", "broken_sidewalk", False),
        ("كلب عض بنت صغيرة ودمها نازل", "stray_dogs", True),
        ("كلاب كتير بتنبح", "stray_dogs", False),
        ("حاجة غريبة في المنطقة", "other", False),
    ],
)
def test_triage_reads_the_noun_before_the_damage_word(text, category, emergency):
    out = classify_keywords(text, None)
    assert out.options[0].category_id.value == category and bool(out.emergency) is emergency


def test_model_read_fields_need_a_real_quote_and_a_sane_value():
    goal = "معانا سبع عربيات وكل عربية نص طن"
    raw = [
        {"field": "vehicleCount", "value": 7, "quote": "سبع عربيات"},
        {"field": "capacityPerVehicleKg", "value": 500, "quote": "نص طن"},
        {"field": "capacityTotalKg", "value": 900, "quote": "تسعمية كيلو"},
        {"field": "district", "value": 1, "quote": "عربيات"},
        "junk",
    ]
    assert verified_fields(raw, goal) == {
        "vehicleCount": {"value": 7, "quote": "سبع عربيات"},
        "capacityPerVehicleKg": {"value": 500.0, "quote": "نص طن"},
    }
    assert verified_fields([{"field": "vehicleCount", "value": 99, "quote": "سبع عربيات"}], goal) == {}


def test_model_read_values_are_shown_and_never_planned_unasked(client, db, admin_h):
    seed_agent_fixture(db)
    db.commit()

    def coordinator(task, context):
        return {
            "action": "delegate_task",
            "recipient": "cityops",
            "args": {
                "intent": "collection_plan",
                "fields": [{"field": "capacityPerVehicleKg", "value": 120, "quote": "مية وعشرين كيلو"}],
            },
        }

    set_provider(ScriptedProvider({"citybrain": coordinator}))
    body = {
        "goal": "عربيتين كل واحدة مية وعشرين كيلو",
        "district": DEMO_DISTRICT,
        "serviceDate": (datetime.now(UTC) + timedelta(days=1)).date().isoformat(),
        "constraints": {"depot": DEMO_DEPOT},
        "confirmInterpreted": True,
    }
    out = client.post("/admin/agent/runs", json=body, headers={**admin_h, "Idempotency-Key": "m1"}).json()
    assert out["status"] == "needs_input" and out["plan"] is None
    assert out["modelSuggested"] == {"capacityKg": {"value": 120.0, "quote": "مية وعشرين كيلو"}}
    assert db.query(AgentPlan).count() == 0
    body["constraints"] |= {"capacityKg": 120}
    done = client.post("/admin/agent/runs", json=body, headers={**admin_h, "Idempotency-Key": "m2"}).json()
    assert done["plan"]["constraints"]["capacityKg"] == 120


# --- FixFirst wording ------------------------------------------------------------------------------

SAID = "الزبالة متكومة في شارع الطيران ومحدش شالها من تلات أيام"


def test_draft_wording_is_accepted_only_when_it_adds_nothing():
    assert check_draft("الزبالة متكومة في شارع الطيران منذ ثلاثة أيام ومحدش شالها.", SAID)
    assert check_draft("الزبالة متكومة في شارع الطيران منذ أربعة أيام ومحدش شالها.", SAID) is None
    assert check_draft("الزبالة متكومة في شارع النزهة ومحدش شالها.", SAID) is None
    assert check_draft("الزبالة متكومة في شارع الطيران ومحدش شالها وفيه طفل مصاب.", SAID) is None
    assert check_draft(None, SAID) is None
    assert check_question("فين المكان بالظبط؟") and check_question("الفريق جاي حالاً؟") is None


def test_model_wording_reaches_the_citizen_with_its_label(client, citizen_h, db):
    filed = db.query(Report).count()
    closing = {
        "categoryId": "garbage",
        "draftAr": "الزبالة متكومة في شارع الطيران ومحدش شالها.",
        "questionAr": "",
        "timingQuote": "من تلات أيام밖",
        "placeQuote": "في شارع الطيران",
    }
    set_provider(
        ScriptedProvider(
            {
                "fixfirst": [
                    {"action": "call_tool", "tool": "triage_report", "args": {}},
                    {"action": "call_tool", "tool": "find_nearby_reports", "args": {"categoryId": "garbage"}},
                    {"action": "finish", "args": closing},
                ]
            }
        )
    )
    out = client.post("/me/assistant/turns", json={"text": SAID, "pin": DEMO_DEPOT}, headers=citizen_h).json()
    assert out["source"] == "model" and out["wordingSource"] == "model"
    assert out["facts"] == {"timing": "من تلات أيام", "locationText": "في شارع الطيران"}
    assert "ومحدش شالها" in out["draft"]["textAr"] and db.query(Report).count() == filed


def test_a_vague_quote_does_not_replace_the_location_question(client, citizen_h):
    closing = {
        "categoryId": "exposed_wire",
        "draftAr": "",
        "questionAr": "",
        "timingQuote": "",
        "placeQuote": "جنب مدرسة",
    }
    set_provider(
        ScriptedProvider(
            {
                "fixfirst": [
                    {"action": "call_tool", "tool": "triage_report", "args": {}},
                    {"action": "finish", "args": closing},
                ]
            }
        )
    )
    out = client.post("/me/assistant/turns", json={"text": "سلك كهربا عريان جنب مدرسة"}, headers=citizen_h).json()
    assert out["kind"] == "question" and out["missingFields"] == ["location"] and out["emergency"]["emergency"] is True


# --- map data --------------------------------------------------------------------------------------


def test_deferred_stops_have_coordinates_for_the_map_but_models_never_get_them(client, db, admin_h):
    seed_agent_fixture(db)
    db.commit()
    seen = []

    def spy(task, context):
        seen.append(str(context))
        raise ProviderFailure("provider_unavailable")

    set_provider(ScriptedProvider({r: spy for r in ("citybrain", "cityops", "citycycle")}))
    body = {
        "district": DEMO_DISTRICT,
        "serviceDate": (datetime.now(UTC) + timedelta(days=1)).date().isoformat(),
        "constraints": {"vehicleCount": 1, "capacityKg": 100, "depot": DEMO_DEPOT},
    }
    plan = client.post("/admin/agent/runs", json=body, headers={**admin_h, "Idempotency-Key": "map"}).json()["plan"]
    deferred = [d for a in plan["alternatives"] for d in a["deferred"]]
    assert deferred and seen
    for d in deferred:
        row = db.get(RecyclingPickup, d["pickupId"])
        assert (d["lat"], d["lng"]) == (row.lat, row.lng)
        assert not any(str(row.lat) in s or str(row.lng) in s for s in seen)


def test_punctuation_is_tidied():
    assert tidy("أهلا ، ، بخصوص رقم: . البلاغ ,تم . . شكرا") == "أهلا، بخصوص رقم: البلاغ، تم. شكرا"


def test_embedding_failure_falls_back_to_keywords(monkeypatch, db):
    async def broken(*args, **kwargs):
        return None

    monkeypatch.setattr(retrieval, "embed", broken)
    found = asyncio.run(retrieval.retrieve(db, OIL, "citizen"))
    assert found["mode"] == "keyword" and found["passages"][0]["id"] == "KB-SORT-OIL"


def test_report_lead_ins_are_not_cut_off_from_their_fact(db):
    data = reports.build_facts(db, "week")
    facts = {f["id"]: f for f in data["facts"]}
    sections = [
        {
            "id": "overview",
            "segments": [{"text": "سجلنا."}, {"fact": "created"}, {"text": "بجانب."}, {"fact": "resolved"}],
        },
        {"id": "operations", "segments": [{"fact": "open"}, {"text": "."}, {"fact": "overdue"}]},
    ]
    rendered, reason = reports.render_report({"sections": sections}, data)
    assert reason is None
    assert rendered[0]["textAr"] == f"سجلنا {facts['created']['display']} بجانب {facts['resolved']['display']}."
    assert rendered[1]["textAr"] == f"{facts['open']['display']}. {facts['overdue']['display']}."


def test_growth_from_zero_is_said_plainly():
    fact = reports._fact("x", "س", 13.5, "13.5 كيلو", "t", 0)
    assert fact["changeDisplay"] == "(الفترة اللي قبلها كانت صفر)"


@pytest.mark.parametrize(
    "link, tail, reason",
    [
        ("من خلال", None, "unsupported_link"),
        ("بسبب", None, "unsupported_claim"),
        ("لذا", None, "unsupported_link"),
        ("بينما", "و.", "unfinished_sentence"),
        ("بينما", None, None),
    ],
)
def test_report_never_invents_a_link_between_two_facts(db, link, tail, reason):
    data = reports.build_facts(db, "week")
    segments = [{"fact": "recycledKg"}, {"text": link}, {"fact": "pickupsWaiting"}]
    if tail:
        segments.append({"text": tail})
    sections = [
        {"id": "overview", "segments": [{"fact": "created"}, {"text": "و"}, {"fact": "resolved"}]},
        {"id": "operations", "segments": [{"fact": "open"}, {"text": "مع وجود"}, {"fact": "overdue"}]},
        {"id": "recycling", "segments": segments},
    ]
    assert reports.render_report({"sections": sections}, data)[1] == reason


def test_report_grammar_for_one_and_none():
    assert reports._reports(1, "اتسجل حلها") == "بلاغ واحد اتسجل حله"
    facts = [
        {"id": "created", "display": "3 بلاغات جديدة"},
        {"id": "resolved", "display": "6 بلاغات اتسجل حلها"},
        {"id": "open", "display": "بلاغ واحد لسه مفتوح"},
        {"id": "overdue", "display": "مفيش بلاغات عدّت ميعادها"},
    ]
    sections = [
        {"id": "overview", "segments": [{"fact": "created"}, {"text": "و"}, {"fact": "resolved"}]},
        {"id": "operations", "segments": [{"fact": "open"}, {"text": "مع وجود"}, {"fact": "overdue"}]},
    ]
    rendered, _ = reports.render_report({"sections": sections}, {"facts": facts})
    assert rendered[0]["textAr"] == "3 بلاغات جديدة و6 بلاغات اتسجل حلها."
    assert rendered[1]["textAr"] == "بلاغ واحد لسه مفتوح ومفيش بلاغات عدّت ميعادها."
