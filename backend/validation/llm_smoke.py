"""Spring test 21: live model smoke test (FSR ANA-011, ANA-012; ICD IF-05).

Runs ONE briefing and ONE follow-up question through the configured provider and checks
what the Validation Plan asks for: the call succeeds, the output is valid JSON that
matches the briefing schema, every citation id exists, usage and cost are recorded, and
the API key appears nowhere in the output, the audit trail or the ledger.

    python3 -m validation.llm_smoke --simulate      # plumbing only, no network, no cost
    python3 -m validation.llm_smoke                 # real provider; needs LLM_* variables

Only the second form is evidence for the milestone. Exit code 0 only if every check passes.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from validation._llm_common import make_pipeline, provider_env, real_items, show


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--simulate", action="store_true", help="use the local fake server")
    ap.add_argument("--json", action="store_true", help="print the result as JSON only")
    args = ap.parse_args(argv)

    with provider_env(args.simulate) as (env, srv):
        bundle, pipeline, audit = make_pipeline(env)
        key = env.get(bundle.settings.api_key_env, "")
        item = next(i for i in real_items() if i.item_number == "4.4")
        job = pipeline.start(item)
        answer = pipeline.ask("What did residents say about the project?", item)
        calls = bundle.ledger.all_calls()
        b = job.briefing

        printed = json.dumps({"job": job.to_dict(), "answer": answer.to_dict(),
                              "audit": audit.events,
                              "ledger": [c.to_dict() for c in calls]}, default=str)
        ok_calls = [c for c in calls if c.status == "ok"]
        known_ids = {c.citation_id for c in (b.citations if b else [])}
        used_ids = {cid for sec in ((b.key_facts + b.concerns + b.talking_points) if b else [])
                    for cid in sec.citation_ids}
        used_ids |= {cid for q in (b.anticipated_questions if b else []) for cid in q.citation_ids}
        counts = {}
        for c in ((b.key_facts + b.concerns + b.talking_points) if b else []):
            counts[c.support] = counts.get(c.support, 0) + 1

        checks = [
            show("provider answered (no fallback used)", job.state == "completed" and b is not None
                 and not any("unavailable" in w for w in b.warnings),
                 f"job state {job.state}" + (f", error {job.error['code']}" if job.error else "")),
            show("briefing came from the live model, not the stand-in",
                 b is not None and b.model_id != "offline-extractive-v1", b.model_id if b else "none"),
            show("prompt version recorded", b is not None and b.prompt_version == bundle.gen_config.prompt_version,
                 b.prompt_version if b else ""),
            show("every cited id exists in the briefing's citation list", used_ids <= known_ids,
                 f"{len(used_ids)} ids used"),
            show("follow-up returned an answer or a clear status", answer.status in
                 ("answered", "insufficient_evidence", "refused"), answer.status),
            show("usage and cost recorded for each call", len(ok_calls) >= 1 and
                 all(c.prompt_tokens > 0 and c.cost_usd >= 0 for c in ok_calls),
                 f"{len(ok_calls)} calls, ${sum(c.cost_usd for c in ok_calls):.6f}"),
            show("API key not present in any output, audit event or ledger row",
                 not key or key not in printed),
            show("API key not present in settings summary",
                 not key or key not in json.dumps(bundle.settings.public_summary(env))),
        ]
        if srv is not None:
            checks.append(show("request carried the key in the Authorization header only",
                               all(r["auth"] == f"Bearer {key}" for r in srv.requests)))
        print(f"\nGrounding labels on this briefing: {counts or 'none'}")
        print(f"Models used: {sorted({c.model_id for c in ok_calls})}; "
              f"mean latency {sum(c.elapsed_seconds for c in ok_calls) / max(len(ok_calls), 1):.2f} s")
        if args.simulate:
            print("\nNOTE: --simulate checks the plumbing only. It is not evidence about a real model.")
        passed = all(checks)
        print("\nRESULT:", "PASS" if passed else "FAIL")
        return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
