"""Spring test 24: failure handling and cost cap (FSR ANA-014, REL-002, REL-004).

Starts a local fake provider that misbehaves on purpose and checks what the real pipeline
does. No network, no key, no cost. Each scenario states what must happen:

  outage            503 every time        -> degraded job, labeled stand-in briefing, error code kept
  rate_limit        429                   -> same
  timeout           slower than timeout   -> same, in bounded time
  invalid_json      text, not JSON        -> same (one retry, then fallback)
  bad_cites         cites unknown ids     -> same (no invented citation reaches a briefing)
  recovers          fails twice, then ok  -> the one automatic retry is not enough for two
                                              failures, so fallback; the NEXT job succeeds
  cap_reached       daily cap already hit -> fallback, ZERO requests sent to the provider
  breaker_opens     repeated outage       -> after the threshold, calls are refused without
                                              reaching the provider
  no_fallback_mode  LLM_MODE=live         -> clear error code, no briefing, no crash
  last_good_kept    outage after success  -> the earlier live briefing stays the latest; no stand-in draft replaces it

    python3 -m validation.resilience
"""
from __future__ import annotations

import argparse
import os
import sys
import time

from app.analysis.llm import InMemoryLedger, LLMCall, LLMSettings, build_providers
from app.analysis.pipeline import AnalysisPipeline, InMemoryAudit
from demos._common import retriever_with_samples
from validation._llm_common import real_items, show
from validation.fake_llm_server import EXPECTED_KEY, FakeLLMServer

os.environ.setdefault("LLM_API_KEY", EXPECTED_KEY)


def build(srv, ledger=None, **env_extra):
    env = {**srv.env(), **env_extra}
    os.environ["LLM_API_KEY"] = EXPECTED_KEY
    settings = LLMSettings.from_env(env)
    bundle = build_providers(settings, ledger or InMemoryLedger())
    audit = InMemoryAudit()
    pipe = AnalysisPipeline(retriever_with_samples(), bundle.primary, audit=audit,
                            gen_config=bundle.gen_config, fallback_provider=bundle.fallback,
                            sleep=lambda s: None)
    return bundle, pipe, audit


def fell_back(job) -> bool:
    return (job.state == "degraded" and job.briefing is not None
            and job.briefing.model_id == "offline-extractive-v1"
            and job.briefing.warnings and "unavailable" in job.briefing.warnings[0])


def main(argv=None) -> int:
    argparse.ArgumentParser(description=__doc__.split("\n")[0]).parse_args(argv)
    item = next(i for i in real_items() if i.item_number == "4.4")
    results = []

    for mode, code in [("outage", "DEPENDENCY_UNAVAILABLE"), ("rate_limit", "RATE_LIMITED"),
                       ("timeout", None), ("invalid_json", None), ("bad_cites", None)]:
        print(f"\n{mode}")
        with FakeLLMServer(mode, timeout_sleep=3.0) as srv:
            _, pipe, audit = build(srv)
            t0 = time.monotonic()
            job = pipe.start(item)
            dt = time.monotonic() - t0
            results.append(show("fell back to a labeled stand-in briefing", fell_back(job),
                                f"state {job.state}, error {job.error and job.error['code']}"))
            if code:
                results.append(show(f"error code {code} kept on the job",
                                    job.error and job.error["code"] == code))
            results.append(show("completed in bounded time", dt < 15, f"{dt:.1f} s"))
            results.append(show("fallback recorded in the audit trail",
                                any(e["event_type"] == "llm_fallback_used" for e in audit.events)))

    print("\nrecovers")
    with FakeLLMServer("faithful", fail_first=2) as srv:
        _, pipe, _ = build(srv)
        first = pipe.start(item, idempotency_key="a")
        second = pipe.start(item, idempotency_key="b")
        results.append(show("first job fell back after two failures", fell_back(first)))
        results.append(show("next job succeeded with the live model",
                            second.state == "completed" and second.briefing.model_id == "fake-model-1",
                            f"state {second.state}"))

    print("\ncap_reached")
    with FakeLLMServer("faithful") as srv:
        ledger = InMemoryLedger()
        ledger.record(LLMCall(task="briefing", model_id="x", status="ok", cost_usd=999.0))
        _, pipe, _ = build(srv, ledger)
        job = pipe.start(item)
        results.append(show("fell back", fell_back(job)))
        results.append(show("error code COST_CAP_REACHED", job.error and job.error["code"] == "COST_CAP_REACHED"))
        results.append(show("no request reached the provider", len(srv.requests) == 0,
                            f"{len(srv.requests)} requests"))

    print("\nbreaker_opens")
    with FakeLLMServer("outage") as srv:
        bundle, pipe, _ = build(srv, LLM_BREAKER_FAILURES="2", LLM_BREAKER_COOLDOWN_SECONDS="300")
        pipe.start(item, idempotency_key="1")
        pipe.start(item, idempotency_key="2")
        seen = len(srv.requests)
        pipe.start(item, idempotency_key="3")
        results.append(show("breaker open after the threshold", bundle.breaker.state == "open"))
        results.append(show("later jobs did not reach the provider", len(srv.requests) == seen,
                            f"{seen} requests before, {len(srv.requests)} after"))

    print("\nno_fallback_mode")
    with FakeLLMServer("outage") as srv:
        _, pipe, _ = build(srv, LLM_MODE="live")
        job = pipe.start(item)
        results.append(show("job degraded with a clear error code, no briefing, no crash",
                            job.state == "degraded" and job.briefing is None and bool(job.error),
                            f"error {job.error and job.error['code']}"))

    print("\nlast_good_kept")
    with FakeLLMServer("faithful") as srv:
        _, pipe, _ = build(srv)
        good = pipe.start(item, idempotency_key="good")
        good_id = good.briefing.briefing_id
        srv.behavior = "outage"
        pipe.start(item, idempotency_key="later")
        latest = pipe.latest_briefing(item.item_id)
        later = pipe.get_job(pipe.latest_job(item.item_id).job_id)
        results.append(show("the live briefing was first", good.briefing.model_id == "fake-model-1"))
        results.append(show("the earlier live briefing is still the latest (not replaced)",
                            latest is not None and latest.briefing_id == good_id))
        results.append(show("the failed job is degraded with a clear code and no stand-in draft",
                            later.state == "degraded" and later.briefing is None and bool(later.error)))

    passed = all(results)
    print(f"\n{sum(results)}/{len(results)} checks passed")
    print("RESULT:", "PASS" if passed else "FAIL")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
