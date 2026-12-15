"""Process-wide wiring: one retriever, one provider, one pipeline.

``get_service()`` builds it on first use so importing ``app.main`` never needs network
access or a key. The provider is the real OpenAI-compatible client when ``LLM_API_KEY`` is
named by ``LLM_API_KEY_ENV`` is set AND ``LLM_MODE`` is ``live`` or ``live_with_fallback``
(SEC-001: the key never goes to the browser or into Git). A key alone no longer switches
the system to a paid model. Otherwise the offline rule-based stand-in is used. Responses say which one produced them
through ``briefing.model_id``.

Active analysis jobs are held in memory while they run. The API layer persists
queued and terminal job snapshots, priorities, briefings, and idempotency keys
in PostgreSQL. Job and briefing reads fall back to PostgreSQL after a restart.
"""

from __future__ import annotations

import threading
from typing import Optional

from . import source_store
from .llm import LLMSettings, ProviderBundle, build_providers, load_settings_safely
from .llm.ledger import InMemoryLedger, Ledger
from .llm_client import LLMProvider
from .models import utc_now
from .pipeline import AnalysisPipeline, InMemoryAudit
from .retrieval import Retriever


def default_ledger() -> Ledger:
    """The ledger that persists calls in PostgreSQL, or an in-memory one if the database
    layer cannot be imported (unit tests of this package alone)."""
    try:
        from ..services.llm_ledger_repository import SqlLedger
        return SqlLedger()
    except Exception:                                       # noqa: BLE001
        return InMemoryLedger()


class AnalysisService:
    def __init__(self, provider: Optional[LLMProvider] = None, *,
                 settings: Optional[LLMSettings] = None, ledger: Optional[Ledger] = None):
        """``provider`` (tests) bypasses settings entirely. Otherwise the provider comes
        from ``LLM_MODE``: offline unless the server is explicitly set to a live mode."""
        self.retriever = Retriever()
        self.audit = InMemoryAudit()
        self.settings_error: Optional[str] = None
        self.bundle: Optional[ProviderBundle] = None
        if provider is not None:
            self.pipeline = AnalysisPipeline(self.retriever, provider, audit=self.audit)
        else:
            if settings is None:
                settings, self.settings_error = load_settings_safely()
            self.bundle = build_providers(settings, ledger or (default_ledger() if settings.live
                                                                 else InMemoryLedger()))
            self.pipeline = AnalysisPipeline(
                self.retriever, self.bundle.primary, audit=self.audit,
                gen_config=self.bundle.gen_config,
                fallback_provider=self.bundle.fallback)
        self._lock = threading.Lock()
        for source in source_store.list_sources():
            self.retriever.add_source(source)

    def sync_sources(self) -> None:
        """Bring the retriever in line with the ``sources`` table (new sources, approvals)."""
        with self._lock:
            known = {s.source_id: s for s in self.retriever.sources()}
            for source in source_store.list_sources():
                old = known.pop(source.source_id, None)
                if old is None:
                    self.retriever.add_source(source)
                elif old.approved != source.approved:
                    self.retriever.set_approved(source.source_id, source.approved)
                    self.audit({"event_type": "source_approval_seen",
                                "source_id": source.source_id, "approved": source.approved,
                                "time": utc_now()})
            for gone in known:                      # deleted from the table
                self.retriever.remove_source(gone)

    def passage_count(self, source_id: str) -> int:
        return len(self.retriever.passages_for(source_id))


_service: Optional[AnalysisService] = None
_service_lock = threading.Lock()


def get_service() -> AnalysisService:
    global _service
    with _service_lock:
        if _service is None:
            _service = AnalysisService()
        return _service


def get_synced_service() -> AnalysisService:
    """FastAPI dependency: the shared service, with sources freshly synced from the table."""
    service = get_service()
    service.sync_sources()
    return service


def set_service(service: Optional[AnalysisService]) -> None:
    """Replace (or clear, with None) the process-wide service. Used by tests."""
    global _service
    with _service_lock:
        _service = service
