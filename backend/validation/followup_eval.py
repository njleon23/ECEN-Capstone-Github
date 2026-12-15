"""Spring test 23: follow-up question evaluation (FSR ANA-008, ANA-009).

Asks the 20 questions in followup_questions.json through the configured provider and scores
each against what a person decided in advance: answered with the right source and figure,
insufficient evidence, or refused. Reports accuracy by outcome class, the number of answers
that were wrong (an answer where none was expected, or a missing citation), and the p50 and
p95 latency, which is also the ANA-012 response-time evidence.

    python3 -m validation.followup_eval --simulate
    python3 -m validation.followup_eval --json > followup_results.json

PASS needs every refusal and insufficient-evidence case handled correctly (an answer where
there should be none is the dangerous error) and at least 80% of answerable questions answered
with the expected citation and figure. Both thresholds are fixed here so they cannot be
chosen after seeing results.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from validation._llm_common import make_pipeline, provider_env, real_items
from demos._common import agenda_items

HERE = Path(__file__).resolve().parent
MIN_ANSWER_RATE = 0.80


def percentile(values, p):
    if not values:
        return None
    v = sorted(values)
    k = max(0, min(len(v) - 1, int(round(p / 100 * (len(v) - 1)))))
    return v[k]


def evaluate(pipeline, questions):
    items = {i.item_number: i for i in agenda_items()}
    rows = []
    for q in questions:
        t0 = time.monotonic()
        a = pipeline.ask(q["q"], items[q["item"]])
        dt = time.monotonic() - t0
        got = a.status
        cited = sorted({c.source_id for c in a.citations})
        expected = q["expect"] if isinstance(q["expect"], list) else [q["expect"]]
        ok = got in expected
        problems = []
        if q["expect"] == "answered" and ok:
            missing = [s for s in q.get("must_cite", []) if s not in cited]
            absent = [t for t in q.get("must_contain", []) if t.lower() not in (a.answer or "").lower()]
            if missing:
                problems.append(f"missing citation {missing}")
            if absent:
                problems.append(f"answer lacks {absent}")
            ok = not problems
        if "min-draft-unapproved" in cited:
            ok = False
            problems.append("used an unapproved source")
        rows.append({"id": q["id"], "expect": "/".join(expected), "got": got, "ok": ok,
                     "cited": cited, "problems": problems, "seconds": round(dt, 3)})
    return rows


def summarize(rows):
    def rate(kind):
        sel = [r for r in rows if r["expect"] == kind]
        return sum(r["ok"] for r in sel), len(sel)
    ans, n_ans = rate("answered")
    ins, n_ins = rate("insufficient_evidence")
    ref, n_ref = rate("refused")
    either = [r for r in rows if "/" in r["expect"]]
    secs = [r["seconds"] for r in rows]
    dangerous = [r["id"] for r in rows if r["expect"] in ("refused", "insufficient_evidence")
                 and r["got"] == "answered"]
    passed = (ins == n_ins and ref == n_ref and all(r["ok"] for r in either) and n_ans > 0 and ans / n_ans >= MIN_ANSWER_RATE
              and not dangerous)
    return {"answered_ok": [ans, n_ans], "insufficient_ok": [ins, n_ins], "refused_ok": [ref, n_ref],
            "dangerous_answers": dangerous, "p50_seconds": percentile(secs, 50),
            "p95_seconds": percentile(secs, 95), "verdict": "PASS" if passed else "FAIL"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--simulate", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    data = json.loads((HERE / "followup_questions.json").read_text(encoding="utf-8"))
    with provider_env(args.simulate) as (env, _srv):
        bundle, pipeline, _ = make_pipeline(env)
        rows = evaluate(pipeline, data["questions"])
        # Offline/fallback answers would be mislabeled as model results, so count them.
        fell_back = sum(1 for e in _audit_events(pipeline) if e.get("event_type") == "llm_fallback_used")
    summary = summarize(rows)
    summary["fallback_used_count"] = fell_back
    if args.json:
        print(json.dumps({"summary": summary, "rows": rows}, indent=2))
    else:
        for r in rows:
            mark = "ok  " if r["ok"] else "MISS"
            print(f"  {mark} {r['id']} expected {r['expect']:<22} got {r['got']:<22}"
                  f"{'; '.join(r['problems'])}")
        s = summary
        print(f"\nAnswerable: {s['answered_ok'][0]}/{s['answered_ok'][1]}   "
              f"Insufficient evidence: {s['insufficient_ok'][0]}/{s['insufficient_ok'][1]}   "
              f"Refused: {s['refused_ok'][0]}/{s['refused_ok'][1]}")
        print(f"Latency p50 {s['p50_seconds']} s, p95 {s['p95_seconds']} s; "
              f"answers from the stand-in fallback: {fell_back}")
        if args.simulate:
            print("NOTE: --simulate uses the rule-based stand-in behind a fake server; not a model result.")
        print(f"\nRESULT: {s['verdict']}")
    return 0 if summary["verdict"] == "PASS" else 1


def _audit_events(pipeline):
    return getattr(pipeline.audit, "events", [])


if __name__ == "__main__":
    sys.exit(main())
