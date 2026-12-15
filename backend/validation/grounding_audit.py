"""Spring test 22: grounding and hallucination audit (FSR ANA-013).

Two steps, with a person in the middle.

1. ``sample``  Generate briefings with the configured provider, pick at least 50 statements
   (stratified so every briefing section is represented), and write a CSV that shows each
   statement next to the FULL text of the passage(s) it cites. The reviewer columns are
   blank and the system's own label is placed in a column the reviewer is asked NOT to look at
   (sort or hide it) so the judgment is made from the evidence alone.

2. ``score``   Read the reviewed CSV and report the human hallucination rate with a 95%
   Wilson interval, agreement with the system's labels (Cohen's kappa), the confusion
   matrix, and the verdict. PASS needs at least 50 reviewed statements and ZERO false
   supports (statements the system called supported that the reviewer judged unsupported
   or contradicted).

Reviewer labels, in the ``human_label`` column:
    supported     the cited text states this
    partially     part is stated, part is added or generalized
    unsupported   the cited text does not state this
    contradicted  the cited text says something different

    python3 -m validation.grounding_audit sample --simulate --out audit.csv
    python3 -m validation.grounding_audit sample --out audit.csv --n 50
    python3 -m validation.grounding_audit score audit.csv

Reviewing is done by a person who did not write the prompts. Record who in ``reviewer``.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from pathlib import Path
from typing import Any, Dict, List

from app.analysis import monitor
from validation._llm_common import make_pipeline, provider_env, real_items

COLUMNS = ["statement_id", "item_id", "section", "statement", "cited_source", "cited_text",
           "reviewer", "human_label", "notes", "system_label", "model_id", "prompt_version"]


def _passages(pipeline) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for src in pipeline.retriever.sources():
        for p in pipeline.retriever.passages_for(src.source_id):
            out[f"{p.source_id}|{p.location}"] = p.text
    return out


def collect(pipeline, items) -> List[Dict[str, Any]]:
    texts = _passages(pipeline)
    rows: List[Dict[str, Any]] = []
    for item in items:
        job = pipeline.start(item, idempotency_key=f"audit-{item.item_id}")
        b = job.briefing
        if b is None:
            continue
        by_id = {c.citation_id: c for c in b.citations}

        def cited(ids):
            cs = [by_id[i] for i in ids if i in by_id]
            full = []
            for c in cs:
                t = texts.get(f"{c.source_id}|{c.source_location}") or c.excerpt
                full.append(f"[{c.source_title}, {c.source_location}] {t}")
            return " || ".join(c.source_title for c in cs), "\n".join(full)

        def add(section, text, ids, support):
            src, full = cited(ids)
            rows.append({"item_id": item.item_id, "section": section, "statement": text,
                         "cited_source": src, "cited_text": full or "(no citation)",
                         "system_label": support, "model_id": b.model_id,
                         "prompt_version": b.prompt_version})

        for sec in ("key_facts", "concerns", "talking_points"):
            for c in getattr(b, sec):
                add(sec, c.text, c.citation_ids, c.support)
        for q in b.anticipated_questions:
            if q.draft_response:
                add("anticipated_questions", q.draft_response, q.citation_ids, "supported"
                    if q.citation_ids else "unsupported")
    return rows


def stratified(rows: List[Dict[str, Any]], n: int, seed: int) -> List[Dict[str, Any]]:
    """Round-robin over sections (shuffled within each) so no section is skipped."""
    rng = random.Random(seed)
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault(r["section"], []).append(r)
    for g in groups.values():
        rng.shuffle(g)
    picked: List[Dict[str, Any]] = []
    while len(picked) < n and any(groups.values()):
        for g in groups.values():
            if g and len(picked) < n:
                picked.append(g.pop())
    rng.shuffle(picked)
    return picked


def cmd_sample(args) -> int:
    with provider_env(args.simulate) as (env, _srv):
        bundle, pipeline, _audit = make_pipeline(env)
        rows = collect(pipeline, real_items())
    if not rows:
        print("No statements were generated.")
        return 1
    sample = stratified(rows, args.n, args.seed)
    for i, r in enumerate(sample, 1):
        r["statement_id"] = f"S{i:03d}"
        r.setdefault("reviewer", ""), r.setdefault("human_label", ""), r.setdefault("notes", "")
    with open(args.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows({k: r.get(k, "") for k in COLUMNS} for r in sample)
    print(f"Wrote {len(sample)} statements to {args.out} (from {len(rows)} generated).")
    if len(sample) < args.n:
        print(f"WARNING: only {len(sample)} statements exist; the audit needs {args.n}. Add "
              "agenda items or sources and re-run, or sample across more than one run.")
    if args.simulate:
        print("NOTE: simulated data. Do not report these results as a model measurement.")
    return 0


def cmd_score(args) -> int:
    with open(args.csv, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    rep = monitor.audit_report(rows, min_statements=args.min)
    if args.json:
        print(json.dumps(rep, indent=2))
    else:
        lo, hi = rep["human_hallucination_ci95"]
        print(f"Reviewed statements: {rep['reviewed']} (unreviewed: {rep['unreviewed']})")
        if rep["reviewed"]:
            print(f"Human-judged hallucination rate: {rep['human_hallucination_rate']:.1%} "
                  f"(95% CI {lo:.1%} to {hi:.1%})")
            print(f"False supports: {rep['false_supports']}  "
                  f"(system said 'supported', reviewer said unsupported or contradicted)")
            if rep["zero_event_upper_bound_95"] is not None:
                print(f"  zero found: the true false-support rate is below "
                      f"{rep['zero_event_upper_bound_95']:.1%} with 95% confidence")
            fl = rep["flag_recall"]
            print("Bad statements flagged by the system (labeled uncertain or unsupported): "
                  f"{rep['bad_statements_flagged']} of {rep['bad_statements_total']}"
                  + (f" ({fl:.0%})" if fl is not None else ""))
            print(f"Agreement with system labels, Cohen's kappa: {rep['kappa_exact']}")
            print("Confusion matrix (rows = system, columns = reviewer):")
            cols = monitor.HUMAN_LABELS
            print("  " + " " * 12 + "".join(f"{c:>13}" for c in cols))
            for s, row in rep["confusion_matrix"].items():
                print(f"  {s:<12}" + "".join(f"{row[c]:>13}" for c in cols))
        for fs in rep["false_support_rows"]:
            print(f"  FALSE SUPPORT {fs['statement_id']}: {fs['statement'][:100]}")
    print(f"\nRESULT: {rep['verdict']}" + (f" ({rep['verdict_reason']})" if rep["verdict_reason"] else ""))
    return 0 if rep["verdict"] == "PASS" else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sample")
    s.add_argument("--out", default="grounding_audit.csv")
    s.add_argument("--n", type=int, default=50)
    s.add_argument("--seed", type=int, default=403)
    s.add_argument("--simulate", action="store_true")
    s.set_defaults(fn=cmd_sample)
    c = sub.add_parser("score")
    c.add_argument("csv")
    c.add_argument("--min", type=int, default=50)
    c.add_argument("--json", action="store_true")
    c.set_defaults(fn=cmd_score)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
