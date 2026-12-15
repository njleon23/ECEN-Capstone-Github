"""Administrator-only status of the language model integration (FSR ANA-011, ANA-013, ANA-014).

Nothing here returns a prompt, a response, or the API key. ``key_configured`` is a
true/false only.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Dict

from fastapi import APIRouter, Depends

from app.analysis.llm.budget import start_of_day, start_of_month
from app.analysis.llm.ledger import now_utc
from app.analysis.monitor import summarize_briefings
from app.analysis.service import AnalysisService, get_service
from app.auth_dependencies import require_admin
from app.routers.agendas import error_response
from app.services.analysis_repository import AnalysisRepositoryError, list_latest_briefings

router = APIRouter(prefix="/api/v1/llm", tags=["llm"])


@router.get("/status")
def llm_status(_: Any = Depends(require_admin),
               service: AnalysisService = Depends(get_service)) -> Any:
    bundle = service.bundle
    if bundle is None:                               # a test or custom provider is installed
        return {"mode": "custom", "model": getattr(service.pipeline.provider, "model_id", None),
                "settings_error": service.settings_error}
    out: Dict[str, Any] = {"settings": bundle.settings.public_summary(),
                           "settings_error": service.settings_error,
                           "provider_model_id": bundle.primary.model_id,
                           "prompt_version": bundle.gen_config.prompt_version,
                           "grounding_mode": bundle.gen_config.grounding_mode}
    if bundle.settings.live:
        try:
            out["spend"] = bundle.budget.snapshot() if bundle.budget else None
            out["breaker_state"] = bundle.breaker.state if bundle.breaker else None
            ledger = bundle.ledger
            if hasattr(ledger, "usage_summary"):
                out["usage_30_days"] = ledger.usage_summary(now_utc() - timedelta(days=30))
                out["recent_calls"] = ledger.recent(10)
        except Exception:                            # noqa: BLE001
            return error_response(503, "DEPENDENCY_UNAVAILABLE",
                                  "LLM usage could not be read.", "Try again later.")
    return out


@router.get("/grounding")
def grounding_report(_: Any = Depends(require_admin)) -> Any:
    """Automatic hallucination monitor over the newest briefing of every item."""
    try:
        briefings = list_latest_briefings()
    except AnalysisRepositoryError:
        return error_response(503, "DEPENDENCY_UNAVAILABLE",
                              "Briefings could not be read.", "Try again later.")
    return summarize_briefings(briefings)
