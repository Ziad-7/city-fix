"""Live-provider adapter: malformed replies, backup model, schemas and configuration (no network)."""

import asyncio
import json

import httpx
import pytest

from app.agent.provider import GeminiAgentProvider, ProviderFailure
from app.agent.response_schemas import RESPONSE_SCHEMAS
from app.agent.tools import ROLE_TOOLS
from app.config import Settings, settings


def _reply(payload) -> httpx.Response:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": text}]}}]})


def _provider(handler, backup="backup-model"):
    return GeminiAgentProvider("k", "main-model", httpx.MockTransport(handler), backup)


def _call(provider, role="cityops", timeout=5.0):
    return asyncio.run(provider.complete_json(role, "task", {"a": 1}, timeout))


def test_list_replies_use_only_the_first_step():
    steps = [{"action": "call_tool", "tool": "a"}, {"action": "finish"}]
    assert _call(_provider(lambda r: _reply(steps))) == steps[0]


@pytest.mark.parametrize("payload", ["[]", "3", '"x"', '{"a": "\\u06"}', "not json"])
def test_unusable_replies_fail_closed(payload):
    with pytest.raises(ProviderFailure) as exc:
        _call(_provider(lambda r: _reply(payload)))
    assert exc.value.code == "provider_invalid_response"


@pytest.mark.parametrize("status", [429, 503])
def test_backup_model_answers_when_the_main_one_is_limited(status):
    seen = []

    def handler(request):
        seen.append(request.url.path)
        return httpx.Response(status) if "main-model" in request.url.path else _reply({"action": "finish"})

    provider = _provider(handler)
    assert _call(provider) == {"action": "finish"}
    assert len(seen) == 2 and provider.models_used == ["backup-model"]


def test_both_models_limited_or_no_backup_is_a_labelled_failure():
    for backup in ("backup-model", None):
        with pytest.raises(ProviderFailure) as exc:
            _call(_provider(lambda r: httpx.Response(429), backup))
        assert exc.value.code == "provider_rate_limited"


def test_key_travels_in_a_header_only():
    def handler(request):
        assert request.headers["x-goog-api-key"] == "k"
        assert "key=" not in str(request.url) and b'"k"' not in request.content
        return _reply({"action": "finish"})

    _call(_provider(handler))


def test_schemas_expose_exactly_the_tools_each_role_may_use():
    for role in ("cityops", "citycycle", "fixfirst"):
        schema = RESPONSE_SCHEMAS[role]
        shapes = [x["properties"] for x in schema.get("anyOf", [schema])]
        assert {t for shape in shapes for t in shape.get("tool", {}).get("enum", [])} == ROLE_TOOLS[role]


def test_agent_settings_are_read_from_dotenv(tmp_path, monkeypatch):
    for name in ("CITYBRAIN_AGENT_ENABLED", "GEMINI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    env = tmp_path / ".env"
    env.write_text("CITYBRAIN_AGENT_ENABLED=true\nGEMINI_API_KEY=k\nCITYBRAIN_AGENT_MODEL=m\n", encoding="utf-8")
    loaded = Settings(_env_file=str(env))
    for name in ("citybrain_agent_enabled", "gemini_api_key", "citybrain_agent_model"):
        monkeypatch.setattr(settings, name, getattr(loaded, name))
    provider = GeminiAgentProvider.from_env()
    assert provider is not None and provider.model == "m"
    monkeypatch.setattr(settings, "citybrain_agent_enabled", False)
    assert GeminiAgentProvider.from_env() is None


def test_live_evaluation_keeps_its_provider_after_the_offline_baseline(monkeypatch):
    """Regression: baseline B disabled the provider before D asked for it, so D was never live."""
    from ai_eval.agent import run_comparison
    from app.agent import provider as provider_module
    from app.agent.provider import ScriptedProvider

    def brain(task, context):
        return {"action": "delegate_task", "recipient": "cityops", "args": {"intent": "collection_plan"}}

    live = ScriptedProvider({"citybrain": brain})
    monkeypatch.setattr(run_comparison, "_scenarios", lambda: run_comparison_scenarios[:1])
    monkeypatch.setattr(run_comparison, "_pace", lambda *a: None)
    run_comparison_scenarios = [
        {"id": "T1", "pickups": [(10, 5, 30.05, 31.33)], "vehicles": 1, "capacity": 100},
    ]
    provider_module.set_provider(live)
    try:
        out = run_comparison.eval_operational(True, live_scenarios=1)
    finally:
        provider_module.set_provider("unset")
    assert live.calls and out["live"]["bySource"]["fallback"] == 0
    assert out["rows"][0]["D_three_agent"]["agents"]["citybrain"] == "model"
