"""Cost cap, circuit breaker, ledger and guarded provider (FSR ANA-014)."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from analysis_helpers import ScriptedProvider
from app.analysis.errors import (BudgetExceeded, DependencyUnavailable, ProviderError,
                                 RateLimited)
from app.analysis.llm import (BudgetGuard, CircuitBreaker, GuardedProvider, InMemoryLedger,
                              LLMCall)
from app.analysis.llm import pricing


def make(script, *, daily=1.0, monthly=10.0, threshold=3, clock=None, ledger=None):
    ledger = ledger or InMemoryLedger()
    now = clock or (lambda: datetime.now(timezone.utc))
    inner = ScriptedProvider(script)
    g = GuardedProvider(inner, ledger=ledger,
                        budget=BudgetGuard(ledger, daily_cap_usd=daily, monthly_cap_usd=monthly,
                                           clock=now),
                        breaker=CircuitBreaker(failure_threshold=threshold, cooldown_seconds=30,
                                               clock=lambda: tick[0]),
                        price_input_per_mtok=1000.0, price_output_per_mtok=2000.0)
    return g, inner, ledger


tick = [0.0]
OK = {"summary": "x"}
REQ = json.dumps({"task": "briefing"})


def call(g):
    return g.complete_json(system="s", user=REQ)


def test_cost_from_usage_and_task_recorded():
    g, _, ledger = make([OK])
    call(g)
    (c,) = ledger.all_calls()
    # 100 prompt tokens * $1000/M + 50 completion * $2000/M = 0.1 + 0.1
    assert c.cost_usd == pytest.approx(0.2) and c.task == "briefing" and not c.estimated


def test_missing_usage_is_estimated_not_free():
    class NoUsage(ScriptedProvider):
        def complete_json(self, **kw):
            r = super().complete_json(**kw)
            r.usage = None
            return r
    ledger = InMemoryLedger()
    g = GuardedProvider(NoUsage([OK]), ledger=ledger,
                        budget=BudgetGuard(ledger, daily_cap_usd=1, monthly_cap_usd=2),
                        breaker=CircuitBreaker(), price_input_per_mtok=1000.0,
                        price_output_per_mtok=1000.0)
    call(g)
    (c,) = ledger.all_calls()
    assert c.estimated and c.cost_usd > 0


def test_daily_cap_blocks_the_next_call_without_calling_the_model():
    g, inner, _ = make([OK], daily=0.25)
    call(g); call(g)                       # 0.2 then 0.4 total: cap checked before each call
    with pytest.raises(BudgetExceeded) as e:
        call(g)
    assert e.value.code == "COST_CAP_REACHED" and inner.calls == 2


def test_cap_is_not_retried_by_the_retry_wrapper():
    from app.analysis.retry import call_with_retries
    g, inner, _ = make([OK], daily=0.01)
    call(g)
    with pytest.raises(BudgetExceeded):
        call_with_retries(g, system="s", build_user=lambda _e: REQ, validate=lambda r: r,
                          temperature=0.1, max_retries=3, sleep=lambda s: None)
    assert inner.calls == 1


def test_monthly_cap_and_day_rollover():
    ledger = InMemoryLedger()
    now = datetime(2027, 2, 10, 12, tzinfo=timezone.utc)
    ledger.record(LLMCall(task="briefing", model_id="m", status="ok", cost_usd=0.9,
                          created_at=now - timedelta(days=1)))
    guard = BudgetGuard(ledger, daily_cap_usd=1.0, monthly_cap_usd=1.0, clock=lambda: now)
    guard.check()                          # $0.90 yesterday: under both caps today
    ledger.record(LLMCall(task="briefing", model_id="m", status="ok", cost_usd=0.2, created_at=now))
    with pytest.raises(BudgetExceeded) as e:    # month total $1.10 reaches the monthly cap
        guard.check()
    assert "monthly" in str(e.value)
    guard2 = BudgetGuard(ledger, daily_cap_usd=0.5, monthly_cap_usd=5.0, clock=lambda: now)
    guard2.check()                         # only $0.2 spent today, under the daily cap
    next_month = BudgetGuard(ledger, daily_cap_usd=0.5, monthly_cap_usd=1.0,
                             clock=lambda: now.replace(month=3, day=1))
    next_month.check()


def test_budget_fails_closed_when_ledger_unreadable():
    class Broken(InMemoryLedger):
        def spend_since(self, since):
            raise RuntimeError("db down")
    g, inner, _ = make([OK], ledger=Broken())
    with pytest.raises(BudgetExceeded):
        call(g)
    assert inner.calls == 0


def test_ledger_write_failure_does_not_lose_the_response():
    class WriteFails(InMemoryLedger):
        def record(self, call):
            raise RuntimeError("db down")
    g, _, _ = make([OK], ledger=WriteFails())
    assert call(g).text


def test_breaker_opens_then_half_open_then_closes():
    tick[0] = 0.0
    boom = ProviderError("bad")
    g, inner, ledger = make([boom, boom, boom, OK], threshold=3)
    for _ in range(3):
        with pytest.raises(ProviderError):
            call(g)
    with pytest.raises(DependencyUnavailable):        # open: refused without calling
        call(g)
    assert inner.calls == 3
    tick[0] = 31.0                                    # cooldown over: one trial allowed
    assert call(g).text
    assert g.breaker.state == "closed"
    assert [c.status for c in ledger.all_calls()] == ["error"] * 3 + ["ok"]


def test_rate_limit_does_not_open_breaker():
    tick[0] = 0.0
    g, _, _ = make([RateLimited("slow")] * 5 + [OK], threshold=2)
    for _ in range(5):
        with pytest.raises(RateLimited):
            call(g)
    assert g.breaker.state == "closed"


def test_pricing_helpers():
    assert pricing.usage_tokens({"input_tokens": 3, "output_tokens": 4}) == (3, 4)
    assert pricing.usage_tokens({"prompt_tokens": "x"}) is None
    assert pricing.cost_usd(1_000_000, 0, 0.15, 0.6) == 0.15
