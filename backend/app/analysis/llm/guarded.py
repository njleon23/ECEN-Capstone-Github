"""Wraps a provider with the cost cap, circuit breaker and call ledger (FSR ANA-014)."""

from __future__ import annotations

import json
import logging
import time
from typing import Callable, Optional

from ..errors import AnalyticsError, BudgetExceeded, RateLimited
from ..llm_client import LLMProvider, ProviderResponse
from . import pricing
from .breaker import CircuitBreaker
from .budget import BudgetGuard
from .ledger import Ledger, LLMCall

log = logging.getLogger(__name__)


def _task_of(user: str) -> str:
    try:
        task = json.loads(user).get("task")
        return task if isinstance(task, str) else "other"
    except (ValueError, AttributeError):
        return "other"


class GuardedProvider:
    """Same interface as any provider, so the pipeline does not know it is guarded.

    Order of checks: cost cap, then breaker, then the call. Budget refusals are not
    recorded as calls and do not count as provider failures."""

    def __init__(self, inner: LLMProvider, *, ledger: Ledger, budget: BudgetGuard,
                 breaker: CircuitBreaker, price_input_per_mtok: float,
                 price_output_per_mtok: float):
        self.inner = inner
        self.ledger = ledger
        self.budget = budget
        self.breaker = breaker
        self.price_in = price_input_per_mtok
        self.price_out = price_output_per_mtok

    @property
    def model_id(self) -> str:
        return self.inner.model_id

    def complete_json(self, *, system: str, user: str, temperature: float = 0.2,
                      ) -> ProviderResponse:
        self.budget.check()
        self.breaker.before_call()
        task = _task_of(user)
        started = time.monotonic()
        try:
            response = self.inner.complete_json(system=system, user=user,
                                                temperature=temperature)
        except BudgetExceeded:
            raise
        except AnalyticsError as e:
            # A 429 means "slow down", not "broken": do not open the breaker for it.
            if isinstance(e, RateLimited):
                self.breaker.record_success()
            else:
                self.breaker.record_failure()
            self._record(LLMCall(task=task, model_id=self.model_id, status="error",
                                 error_code=e.code,
                                 elapsed_seconds=round(time.monotonic() - started, 3)))
            raise
        self.breaker.record_success()
        tokens = pricing.usage_tokens(response.usage)
        estimated = tokens is None
        if tokens is None:
            tokens = (pricing.estimate_tokens(system + user), pricing.estimate_tokens(response.text))
        cost = pricing.cost_usd(tokens[0], tokens[1], self.price_in, self.price_out)
        self._record(LLMCall(task=task, model_id=response.model_id or self.model_id,
                             status="ok", request_id=response.request_id,
                             prompt_tokens=tokens[0], completion_tokens=tokens[1],
                             cost_usd=cost, estimated=estimated,
                             elapsed_seconds=response.elapsed_seconds
                             or round(time.monotonic() - started, 3)))
        return response

    def _record(self, call: LLMCall) -> None:
        try:
            self.ledger.record(call)
        except Exception:                                   # noqa: BLE001
            # The next BudgetGuard.check() reads the ledger and fails closed if it is down.
            log.warning("Could not record an LLM call in the ledger.")
