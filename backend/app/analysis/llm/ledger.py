"""Record of every provider call, used by the cost cap and the status page.

``InMemoryLedger`` is used by tests and in offline mode. The backend persists calls
with ``SqlLedger`` (app/services/llm_ledger_repository.py), so the cap survives a
server restart.
"""

from __future__ import annotations

import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Protocol


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class LLMCall:
    task: str                       # briefing | followup | other
    model_id: str
    status: str                     # ok | error
    error_code: Optional[str] = None
    request_id: Optional[str] = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    elapsed_seconds: float = 0.0
    estimated: bool = False         # tokens were estimated because usage was missing
    call_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    created_at: datetime = field(default_factory=now_utc)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["created_at"] = self.created_at.isoformat()
        return d


class Ledger(Protocol):
    def record(self, call: LLMCall) -> None: ...
    def spend_since(self, since: datetime) -> float: ...
    def calls_since(self, since: datetime) -> int: ...


class InMemoryLedger:
    def __init__(self) -> None:
        self._calls: List[LLMCall] = []
        self._lock = threading.Lock()

    def record(self, call: LLMCall) -> None:
        with self._lock:
            self._calls.append(call)

    def spend_since(self, since: datetime) -> float:
        with self._lock:
            return round(sum(c.cost_usd for c in self._calls if c.created_at >= since), 6)

    def calls_since(self, since: datetime) -> int:
        with self._lock:
            return sum(1 for c in self._calls if c.created_at >= since)

    def all_calls(self) -> List[LLMCall]:
        with self._lock:
            return list(self._calls)
