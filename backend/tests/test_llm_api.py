"""Admin-only LLM status and grounding endpoints; the cost ledger table."""

from datetime import datetime, timedelta, timezone

from api_helpers import (add_demo_sources, api, authenticate_test_client, item_id,  # noqa: F401
                         run_analysis, upload_agenda)
from app.analysis.llm.ledger import LLMCall
from app.analysis.llm.settings import LLMSettings
from app.analysis.service import AnalysisService, set_service
from app.database import SessionLocal
from app.db_models import LLMCallRecord
from app.services.llm_ledger_repository import SqlLedger

SECRET = "sk-test-secret-value-987"


def live_settings():
    return LLMSettings.from_env({
        "LLM_MODE": "live_with_fallback", "LLM_MODEL": "test-model",
        "LLM_BASE_URL": "http://127.0.0.1:9/v1", "LLM_PRICE_INPUT_PER_MTOK": "0.15",
        "LLM_PRICE_OUTPUT_PER_MTOK": "0.60", "LLM_DAILY_CAP_USD": "1", "LLM_MONTHLY_CAP_USD": "5"})


def clear_calls():
    with SessionLocal.begin() as db:
        db.query(LLMCallRecord).delete()


def test_status_requires_admin(api):
    authenticate_test_client(api, username="llm-reviewer", role="reviewer")
    assert api.get("/api/v1/llm/status").status_code == 403
    assert api.get("/api/v1/llm/grounding").status_code == 403


def test_status_offline_has_no_secrets(api, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", SECRET)
    set_service(AnalysisService(settings=LLMSettings()))
    authenticate_test_client(api, username="llm-admin", role="admin")
    r = api.get("/api/v1/llm/status")
    assert r.status_code == 200
    assert r.json()["settings"]["mode"] == "offline"
    assert SECRET not in r.text


def test_status_live_reports_spend_and_key_flag_only(api, monkeypatch):
    clear_calls()
    monkeypatch.setenv("LLM_API_KEY", SECRET)
    ledger = SqlLedger()
    set_service(AnalysisService(settings=live_settings(), ledger=ledger))
    ledger.record(LLMCall(task="briefing", model_id="test-model", status="ok",
                          prompt_tokens=1000, completion_tokens=500, cost_usd=0.25))
    ledger.record(LLMCall(task="followup", model_id="test-model", status="error",
                          error_code="PROVIDER_ERROR"))
    authenticate_test_client(api, username="llm-admin", role="admin")
    body = api.get("/api/v1/llm/status").json()
    assert SECRET not in api.get("/api/v1/llm/status").text
    assert body["settings"]["key_configured"] is True
    assert body["spend"]["spent_today_usd"] == 0.25 and body["spend"]["calls_today"] == 2
    assert body["usage_30_days"]["errors_by_code"] == {"PROVIDER_ERROR": 1}
    assert body["breaker_state"] == "closed"
    clear_calls()


def test_sql_ledger_survives_a_new_ledger_instance_and_filters_by_time():
    clear_calls()
    now = datetime.now(timezone.utc)
    SqlLedger().record(LLMCall(task="briefing", model_id="m", status="ok", cost_usd=0.4))
    SqlLedger().record(LLMCall(task="briefing", model_id="m", status="ok", cost_usd=0.3,
                               created_at=now - timedelta(days=40)))
    fresh = SqlLedger()
    assert fresh.spend_since(now - timedelta(days=1)) == 0.4
    assert fresh.calls_since(now - timedelta(days=60)) == 2
    clear_calls()


def test_cost_cap_enforced_through_the_service_with_fallback(api, monkeypatch):
    """Cap already reached: no provider call, the stand-in writes a labeled draft."""
    clear_calls()
    monkeypatch.setenv("LLM_API_KEY", SECRET)
    ledger = SqlLedger()
    ledger.record(LLMCall(task="briefing", model_id="m", status="ok", cost_usd=5.0))
    set_service(AnalysisService(settings=live_settings(), ledger=ledger))
    authenticate_test_client(api, username="llm-admin", role="admin")
    agenda = upload_agenda(api)
    add_demo_sources(api)
    job = run_analysis(api, item_id(agenda, "4.4"))
    assert job["state"] == "degraded"
    assert job["error"]["code"] == "COST_CAP_REACHED"
    assert any("unavailable" in w for w in job["briefing"]["warnings"])
    clear_calls()
