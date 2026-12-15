"""PostgreSQL ledger for language model calls (FSR ANA-014).

Reads raise on database errors so the cost cap fails closed. Writes are best effort in
GuardedProvider, which logs and continues so a ledger outage cannot break a briefing that
the model already produced.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List

from sqlalchemy import func, select

from app.analysis.llm.ledger import LLMCall
from app.database import SessionLocal
from app.db_models import LLMCallRecord


class SqlLedger:
    def record(self, call: LLMCall) -> None:
        with SessionLocal() as db:
            db.add(LLMCallRecord(
                call_id=call.call_id, created_at=call.created_at, task=call.task,
                model_id=call.model_id[:120], request_id=(call.request_id or None),
                status=call.status, error_code=call.error_code,
                prompt_tokens=call.prompt_tokens, completion_tokens=call.completion_tokens,
                cost_usd=call.cost_usd, elapsed_seconds=call.elapsed_seconds,
                estimated=call.estimated))
            db.commit()

    def spend_since(self, since: datetime) -> float:
        with SessionLocal() as db:
            total = db.scalar(select(func.coalesce(func.sum(LLMCallRecord.cost_usd), 0.0))
                              .where(LLMCallRecord.created_at >= since))
        return round(float(total or 0.0), 6)

    def calls_since(self, since: datetime) -> int:
        with SessionLocal() as db:
            return int(db.scalar(select(func.count()).select_from(LLMCallRecord)
                                 .where(LLMCallRecord.created_at >= since)) or 0)

    def usage_summary(self, since: datetime) -> Dict[str, Any]:
        with SessionLocal() as db:
            rows = db.execute(
                select(LLMCallRecord.status, func.count(), func.coalesce(func.sum(LLMCallRecord.cost_usd), 0.0),
                       func.coalesce(func.sum(LLMCallRecord.prompt_tokens), 0),
                       func.coalesce(func.sum(LLMCallRecord.completion_tokens), 0),
                       func.coalesce(func.avg(LLMCallRecord.elapsed_seconds), 0.0))
                .where(LLMCallRecord.created_at >= since).group_by(LLMCallRecord.status)).all()
            errors = db.execute(
                select(LLMCallRecord.error_code, func.count())
                .where(LLMCallRecord.created_at >= since, LLMCallRecord.status == "error")
                .group_by(LLMCallRecord.error_code)).all()
        by_status = {r[0]: r for r in rows}
        ok = by_status.get("ok")
        n_ok = int(ok[1]) if ok else 0
        n_err = int(by_status["error"][1]) if "error" in by_status else 0
        return {
            "calls_ok": n_ok, "calls_error": n_err,
            "prompt_tokens": int(ok[3]) if ok else 0,
            "completion_tokens": int(ok[4]) if ok else 0,
            "cost_usd": round(sum(float(r[2]) for r in rows), 4),
            "mean_latency_seconds": round(float(ok[5]), 3) if ok else None,
            "errors_by_code": {code or "UNKNOWN": int(n) for code, n in errors},
        }

    def recent(self, limit: int = 20) -> List[Dict[str, Any]]:
        with SessionLocal() as db:
            rows = db.scalars(select(LLMCallRecord).order_by(LLMCallRecord.created_at.desc())
                              .limit(limit)).all()
        return [{"created_at": r.created_at.isoformat(), "task": r.task, "model_id": r.model_id,
                 "status": r.status, "error_code": r.error_code, "cost_usd": r.cost_usd,
                 "prompt_tokens": r.prompt_tokens, "completion_tokens": r.completion_tokens,
                 "elapsed_seconds": r.elapsed_seconds} for r in rows]
