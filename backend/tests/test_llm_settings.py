"""Settings: explicit mode, validation, no secrets (FSR ANA-011, ANA-014, SEC-001)."""

import pytest

from app.analysis.llm.settings import LLMConfigError, LLMSettings, load_settings_safely

LIVE = {"LLM_MODE": "live", "LLM_MODEL": "test-model", "LLM_PRICE_INPUT_PER_MTOK": "0.15",
        "LLM_PRICE_OUTPUT_PER_MTOK": "0.60", "LLM_API_KEY": "sk-secret-value-123"}


def test_default_is_offline_even_when_a_key_is_present():
    s = LLMSettings.from_env({"LLM_API_KEY": "sk-secret-value-123"})
    assert s.mode == "offline" and not s.live


@pytest.mark.parametrize("change,fragment", [
    ({"LLM_MODE": "turbo"}, "LLM_MODE"),
    ({"LLM_MODEL": ""}, "LLM_MODEL"),
    ({"LLM_PRICE_INPUT_PER_MTOK": ""}, "PRICE"),
    ({"LLM_PRICE_OUTPUT_PER_MTOK": "-1"}, "negative"),
    ({"LLM_DAILY_CAP_USD": "0"}, "above 0"),
    ({"LLM_DAILY_CAP_USD": "99", "LLM_MONTHLY_CAP_USD": "10"}, "exceed"),
    ({"LLM_BASE_URL": "http://api.example.com/v1"}, "https"),
    ({"LLM_BASE_URL": "ftp://x"}, "http(s)"),
    ({"LLM_TOKEN_PARAM": "tokens"}, "LLM_TOKEN_PARAM"),
    ({"LLM_TIMEOUT_SECONDS": "abc"}, "number"),
])
def test_invalid_live_settings_are_rejected(change, fragment):
    with pytest.raises(LLMConfigError) as e:
        LLMSettings.from_env({**LIVE, **change})
    assert fragment in str(e.value)
    assert "sk-secret" not in str(e.value)


def test_http_allowed_only_for_loopback():
    s = LLMSettings.from_env({**LIVE, "LLM_BASE_URL": "http://127.0.0.1:9999/v1"})
    assert s.live


def test_valid_live_settings_and_public_summary_hide_the_key():
    s = LLMSettings.from_env({**LIVE, "LLM_MODE": "live_with_fallback"})
    assert s.fallback_enabled
    summary = s.public_summary(LIVE)
    assert summary["key_configured"] is True
    assert "sk-secret" not in repr(summary) and "sk-secret" not in repr(s)


def test_safe_loader_falls_back_to_offline_and_reports():
    s, err = load_settings_safely({"LLM_MODE": "live"})
    assert s.mode == "offline" and "LLM_MODEL" in err
    s, err = load_settings_safely({})
    assert err is None
