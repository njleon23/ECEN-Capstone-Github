"""Builds the providers the analysis service uses, from settings (ICD IF-05)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ..config import DEFAULT_GENERATION_CONFIG, GenerationConfig
from ..llm_client import LLMProvider, OfflineExtractiveProvider, OpenAICompatibleProvider
from .breaker import CircuitBreaker
from .budget import BudgetGuard
from .guarded import GuardedProvider
from .ledger import InMemoryLedger, Ledger
from .prompts import LIVE_GENERATION_CONFIG
from .settings import LLMSettings


@dataclass
class ProviderBundle:
    settings: LLMSettings
    primary: LLMProvider
    fallback: Optional[LLMProvider]
    gen_config: GenerationConfig
    ledger: Ledger
    budget: Optional[BudgetGuard] = None
    breaker: Optional[CircuitBreaker] = None


def build_providers(settings: LLMSettings, ledger: Optional[Ledger] = None) -> ProviderBundle:
    ledger = ledger or InMemoryLedger()
    if not settings.live:
        return ProviderBundle(settings, OfflineExtractiveProvider(), None,
                              DEFAULT_GENERATION_CONFIG, ledger)
    inner = OpenAICompatibleProvider(
        base_url=settings.base_url, model=settings.model, api_key_env=settings.api_key_env,
        timeout=settings.timeout_seconds, max_output_tokens=settings.max_output_tokens,
        token_param=settings.token_param, send_temperature=settings.send_temperature,
        json_mode=settings.json_mode)
    budget = BudgetGuard(ledger, daily_cap_usd=settings.daily_cap_usd,
                         monthly_cap_usd=settings.monthly_cap_usd)
    breaker = CircuitBreaker(failure_threshold=settings.breaker_failures,
                             cooldown_seconds=settings.breaker_cooldown_seconds)
    guarded = GuardedProvider(
        inner, ledger=ledger, budget=budget, breaker=breaker,
        price_input_per_mtok=settings.price_input_per_mtok or 0.0,
        price_output_per_mtok=settings.price_output_per_mtok or 0.0)
    gen = LIVE_GENERATION_CONFIG if settings.strict_grounding else _lenient(LIVE_GENERATION_CONFIG)
    return ProviderBundle(settings, guarded,
                          OfflineExtractiveProvider() if settings.fallback_enabled else None,
                          gen, ledger, budget, breaker)


def _lenient(cfg: GenerationConfig) -> GenerationConfig:
    from dataclasses import replace
    return replace(cfg, grounding_mode="figures")
