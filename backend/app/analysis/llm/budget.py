"""Daily and monthly cost caps (FSR ANA-014).

The check runs BEFORE every provider call and reads the ledger, so the cap also holds
across restarts and across worker processes that share the database. A single call can
overshoot the cap by at most its own cost, because the cost is only known afterwards.
If spending cannot be read, the guard fails closed: no call is made.

Days and months are UTC calendar periods.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Dict

from ..errors import BudgetExceeded
from .ledger import Ledger, now_utc


def start_of_day(t: datetime) -> datetime:
    return t.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)


def start_of_month(t: datetime) -> datetime:
    return start_of_day(t).replace(day=1)


class BudgetGuard:
    def __init__(self, ledger: Ledger, *, daily_cap_usd: float, monthly_cap_usd: float,
                 clock: Callable[[], datetime] = now_utc):
        self.ledger = ledger
        self.daily_cap_usd = daily_cap_usd
        self.monthly_cap_usd = monthly_cap_usd
        self.clock = clock

    def check(self) -> None:
        now = self.clock()
        try:
            day = self.ledger.spend_since(start_of_day(now))
            month = self.ledger.spend_since(start_of_month(now))
        except Exception:                                   # noqa: BLE001 - fail closed
            raise BudgetExceeded("LLM spending could not be verified, so no model call was made.")
        if day >= self.daily_cap_usd:
            raise BudgetExceeded(
                f"The daily LLM cost cap of ${self.daily_cap_usd:.2f} has been reached.")
        if month >= self.monthly_cap_usd:
            raise BudgetExceeded(
                f"The monthly LLM cost cap of ${self.monthly_cap_usd:.2f} has been reached.")

    def snapshot(self) -> Dict[str, Any]:
        now = self.clock()
        day = self.ledger.spend_since(start_of_day(now))
        month = self.ledger.spend_since(start_of_month(now))
        return {
            "spent_today_usd": round(day, 4), "daily_cap_usd": self.daily_cap_usd,
            "spent_month_usd": round(month, 4), "monthly_cap_usd": self.monthly_cap_usd,
            "calls_today": self.ledger.calls_since(start_of_day(now)),
        }
