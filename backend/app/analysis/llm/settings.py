"""Server-side settings for the live language model (FSR ANA-011, ANA-014; ICD IF-05).

Everything is read from environment variables on the server. The API key itself is
NEVER part of this object: only the NAME of the variable that holds it is, so printing
or returning these settings cannot leak it (SEC-001).

Modes
-----
offline             rule-based stand-in only (default; the Fall 2026 behavior).
live                the OpenAI-compatible provider only. Failures become errors.
live_with_fallback  the provider first; on any failure the stand-in writes the draft and
                    the briefing says so.

Setting an API key alone does NOT switch the system to a live model. That was the
Fall 2026 behavior and made accidental spending too easy; spring requires an explicit
``LLM_MODE``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional, Tuple
from urllib.parse import urlparse

MODES = ("offline", "live", "live_with_fallback")
_LOOPBACK = {"localhost", "127.0.0.1", "::1"}


class LLMConfigError(ValueError):
    """The LLM settings are missing or unsafe. The message never contains a secret."""


def _float(env: Mapping[str, str], name: str, default: Optional[float]) -> Optional[float]:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        raise LLMConfigError(f"{name} must be a number.")


def _int(env: Mapping[str, str], name: str, default: int) -> int:
    value = _float(env, name, float(default))
    assert value is not None
    return int(value)


def _bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class LLMSettings:
    mode: str = "offline"
    base_url: str = "https://api.openai.com/v1"
    model: str = ""
    api_key_env: str = "LLM_API_KEY"
    timeout_seconds: float = 60.0
    max_output_tokens: int = 1500
    token_param: str = "max_tokens"           # "max_completion_tokens" for newer models
    send_temperature: bool = True
    json_mode: bool = True
    # Prices in US dollars per million tokens. Required in live modes so the cost cap
    # can be enforced; copy them from the provider's current price list.
    price_input_per_mtok: Optional[float] = None
    price_output_per_mtok: Optional[float] = None
    daily_cap_usd: float = 5.0
    monthly_cap_usd: float = 50.0
    breaker_failures: int = 5
    breaker_cooldown_seconds: float = 60.0
    strict_grounding: bool = True

    @property
    def live(self) -> bool:
        return self.mode != "offline"

    @property
    def fallback_enabled(self) -> bool:
        return self.mode == "live_with_fallback"

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "LLMSettings":
        env = os.environ if env is None else env
        d = cls()
        settings = cls(
            mode=env.get("LLM_MODE", d.mode).strip().lower() or d.mode,
            base_url=env.get("LLM_BASE_URL", d.base_url).strip() or d.base_url,
            model=env.get("LLM_MODEL", d.model).strip(),
            api_key_env=env.get("LLM_API_KEY_ENV", d.api_key_env).strip() or d.api_key_env,
            timeout_seconds=_float(env, "LLM_TIMEOUT_SECONDS", d.timeout_seconds) or d.timeout_seconds,
            max_output_tokens=_int(env, "LLM_MAX_OUTPUT_TOKENS", d.max_output_tokens),
            token_param=env.get("LLM_TOKEN_PARAM", d.token_param).strip() or d.token_param,
            send_temperature=_bool(env, "LLM_SEND_TEMPERATURE", d.send_temperature),
            json_mode=_bool(env, "LLM_JSON_MODE", d.json_mode),
            price_input_per_mtok=_float(env, "LLM_PRICE_INPUT_PER_MTOK", None),
            price_output_per_mtok=_float(env, "LLM_PRICE_OUTPUT_PER_MTOK", None),
            daily_cap_usd=_float(env, "LLM_DAILY_CAP_USD", d.daily_cap_usd) or 0.0,
            monthly_cap_usd=_float(env, "LLM_MONTHLY_CAP_USD", d.monthly_cap_usd) or 0.0,
            breaker_failures=_int(env, "LLM_BREAKER_FAILURES", d.breaker_failures),
            breaker_cooldown_seconds=_float(
                env, "LLM_BREAKER_COOLDOWN_SECONDS", d.breaker_cooldown_seconds) or 0.0,
            strict_grounding=_bool(env, "LLM_STRICT_GROUNDING", d.strict_grounding),
        )
        settings.validate()
        return settings

    def validate(self) -> None:
        if self.mode not in MODES:
            raise LLMConfigError(f"LLM_MODE must be one of {', '.join(MODES)}.")
        if self.token_param not in ("max_tokens", "max_completion_tokens"):
            raise LLMConfigError("LLM_TOKEN_PARAM must be max_tokens or max_completion_tokens.")
        if not self.live:
            return
        if not self.model:
            raise LLMConfigError("LLM_MODEL is required when LLM_MODE is live.")
        url = urlparse(self.base_url)
        if url.scheme not in ("http", "https") or not url.hostname:
            raise LLMConfigError("LLM_BASE_URL must be an http(s) URL.")
        if url.scheme == "http" and url.hostname not in _LOOPBACK:
            # The Authorization header carries the key, so never send it in clear text
            # to another machine.
            raise LLMConfigError("LLM_BASE_URL must use https unless it points to localhost.")
        if self.price_input_per_mtok is None or self.price_output_per_mtok is None:
            raise LLMConfigError(
                "LLM_PRICE_INPUT_PER_MTOK and LLM_PRICE_OUTPUT_PER_MTOK are required in live "
                "mode so the cost cap can be enforced.")
        if self.price_input_per_mtok < 0 or self.price_output_per_mtok < 0:
            raise LLMConfigError("LLM prices cannot be negative.")
        if self.daily_cap_usd <= 0 or self.monthly_cap_usd <= 0:
            raise LLMConfigError("LLM_DAILY_CAP_USD and LLM_MONTHLY_CAP_USD must be above 0.")
        if self.daily_cap_usd > self.monthly_cap_usd:
            raise LLMConfigError("LLM_DAILY_CAP_USD cannot exceed LLM_MONTHLY_CAP_USD.")
        if self.timeout_seconds <= 0 or self.max_output_tokens <= 0:
            raise LLMConfigError("LLM timeout and output token limit must be above 0.")
        if self.breaker_failures < 1 or self.breaker_cooldown_seconds < 0:
            raise LLMConfigError("LLM breaker settings are out of range.")

    def key_configured(self, env: Optional[Mapping[str, str]] = None) -> bool:
        env = os.environ if env is None else env
        return bool(env.get(self.api_key_env))

    def public_summary(self, env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
        """Safe to return from an admin API: never includes the key value."""
        return {
            "mode": self.mode, "model": self.model or None,
            "base_url": self.base_url if self.live else None,
            "key_configured": self.key_configured(env) if self.live else None,
            "timeout_seconds": self.timeout_seconds,
            "max_output_tokens": self.max_output_tokens,
            "daily_cap_usd": self.daily_cap_usd if self.live else None,
            "monthly_cap_usd": self.monthly_cap_usd if self.live else None,
            "fallback_enabled": self.fallback_enabled,
            "strict_grounding": self.strict_grounding,
        }


def load_settings_safely(env: Optional[Mapping[str, str]] = None
                         ) -> Tuple[LLMSettings, Optional[str]]:
    """Return (settings, error). A bad configuration falls back to offline mode and the
    error text is shown to administrators; it never takes the whole API down."""
    try:
        return LLMSettings.from_env(env), None
    except LLMConfigError as e:
        return LLMSettings(), str(e)
