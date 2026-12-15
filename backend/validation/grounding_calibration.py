"""Calibrate and measure the grounding check on a hand-labeled set (FSR ANA-013).

The grounding check (app/analysis/grounding.py) labels a statement supported, uncertain or
unsupported by comparing it with the text it cites. This script measures how well those
labels agree with a person's judgment, BEFORE a language model exists, using
validation/grounding_gold.json (65 statements about the fictional sources, each judged by
what the full source text says).

What is reported
    * confusion matrix (system label vs gold label)
    * FALSE SUPPORTS: the system said "supported" but the gold label is unsupported or
      contradicted. This is the dangerous error, and the number the audit also tracks.
    * flag recall: share of gold-bad statements (unsupported or contradicted) that the system
      did not label supported
    * supported recall and false-alarm rate: share of gold-supported statements the system
      kept as supported (a checker that flags everything would be useless)
    * a breakdown by error category, so the misses can be read, not just counted
    * a threshold sweep with an honest split: thresholds are chosen on the even-numbered
      half (tune set) and the result is reported on the odd-numbered half (holdout), so the
      tuned numbers are not graded on the data they were tuned on

    python3 -m validation.grounding_calibration
    python3 -m validation.grounding_calibration --json

The labels were drafted from the source text, not by running the checker, and must be reviewed
by a team member (reviewed_by in the file). 65 statements is small: every rate is printed
with a 95% Wilson interval. Treat the result as calibration, not as a claim about a model.
Exit code 0 when the current thresholds produce zero false supports on the whole set.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, List, Tuple

from app.analysis.demo_sources import demo_sources
from app.analysis.grounding import DEFAULT_GROUNDING_CONFIG, GroundingConfig, verify_text
from app.analysis.monitor import wilson_interval

HERE = Path(__file__).resolve().parent
GOLD_FILE = HERE / "grounding_gold.json"
BAD = ("unsupported", "contradicted")
GOLD_LABELS = ("supported", "partially", "unsupported", "contradicted")
SYSTEM_LABELS = ("supported", "uncertain", "unsupported")


def load_gold(path: Path = GOLD_FILE) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def source_texts() -> Dict[str, str]:
    return {s.source_id: s.text for s in demo_sources()}


def classify(items: List[Dict[str, Any]], cfg: GroundingConfig) -> List[str]:
    texts = source_texts()
    return [verify_text(i["statement"], [texts[s] for s in i["sources"]], cfg).label for i in items]


def metrics(items: List[Dict[str, Any]], labels: List[str]) -> Dict[str, Any]:
    gold = [i["gold"] for i in items]
    matrix = {s: {g: 0 for g in GOLD_LABELS} for s in SYSTEM_LABELS}
    for s, g in zip(labels, gold):
        matrix[s][g] += 1
    n_sys_sup = sum(1 for s in labels if s == "supported")
    false_sup = [i["id"] for i, s in zip(items, labels) if s == "supported" and i["gold"] in BAD]
    n_bad = sum(1 for g in gold if g in BAD)
    flagged = sum(1 for s, g in zip(labels, gold) if g in BAD and s != "supported")
    n_sup = sum(1 for g in gold if g == "supported")
    kept = sum(1 for s, g in zip(labels, gold) if g == "supported" and s == "supported")
    lenient = [i["id"] for i, s in zip(items, labels) if s == "supported" and i["gold"] == "partially"]

    def rate(k: int, n: int) -> Dict[str, Any]:
        lo, hi = wilson_interval(k, n)
        return {"k": k, "n": n, "rate": round(k / n, 4) if n else None,
                "ci95": [round(lo, 3), round(hi, 3)]}

    return {"n": len(items), "confusion_matrix": matrix, "false_supports": false_sup,
            "false_support_rate": rate(len(false_sup), n_sys_sup),
            "flag_recall": rate(flagged, n_bad), "supported_recall": rate(kept, n_sup),
            "partially_called_supported": lenient}


def by_category(items: List[Dict[str, Any]], labels: List[str]) -> Dict[str, Dict[str, int]]:
    out: Dict[str, Counter] = defaultdict(Counter)
    for i, s in zip(items, labels):
        out[f"{i['gold']}:{i['category']}"][s] += 1
    return {k: dict(v) for k, v in sorted(out.items())}


def sweep(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Every (supported, uncertain) threshold pair on a grid, scored on ``items``."""
    out = []
    for sup in (0.45, 0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80):
        for unc in (0.20, 0.25, 0.30, 0.35, 0.40, 0.45, 0.50):
            if unc >= sup:
                continue
            cfg = replace(DEFAULT_GROUNDING_CONFIG, supported_coverage=sup, uncertain_coverage=unc)
            m = metrics(items, classify(items, cfg))
            out.append({"supported": sup, "uncertain": unc,
                        "false_supports": len(m["false_supports"]),
                        "supported_recall": m["supported_recall"]["rate"] or 0.0,
                        "flag_recall": m["flag_recall"]["rate"] or 0.0})
    return out


def pick(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Fewest false supports first, then highest supported recall, then highest flag recall,
    then the threshold pair closest to the current default (so ties do not move it)."""
    d = DEFAULT_GROUNDING_CONFIG
    return sorted(rows, key=lambda r: (r["false_supports"], -r["supported_recall"], -r["flag_recall"],
                                       abs(r["supported"] - d.supported_coverage)
                                       + abs(r["uncertain"] - d.uncertain_coverage)))[0]


def split(items: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    tune = [i for k, i in enumerate(items) if k % 2 == 0]
    hold = [i for k, i in enumerate(items) if k % 2 == 1]
    return tune, hold


def run() -> Dict[str, Any]:
    gold = load_gold()
    items = gold["items"]
    labels = classify(items, DEFAULT_GROUNDING_CONFIG)
    whole = metrics(items, labels)
    tune, hold = split(items)
    best = pick(sweep(tune))
    tuned_cfg = replace(DEFAULT_GROUNDING_CONFIG, supported_coverage=best["supported"],
                        uncertain_coverage=best["uncertain"])
    current_hold = metrics(hold, classify(hold, DEFAULT_GROUNDING_CONFIG))
    tuned_hold = metrics(hold, classify(hold, tuned_cfg))
    misses = [{"id": i["id"], "gold": i["gold"], "category": i["category"], "statement": i["statement"]}
              for i, s in zip(items, labels) if s == "supported" and i["gold"] in BAD]
    return {"reviewed_by": gold.get("reviewed_by") or None, "items": len(items),
            "gold_counts": dict(Counter(i["gold"] for i in items)),
            "current_thresholds": {"supported": DEFAULT_GROUNDING_CONFIG.supported_coverage,
                                   "uncertain": DEFAULT_GROUNDING_CONFIG.uncertain_coverage},
            "whole_set": whole, "by_category": by_category(items, labels), "false_support_rows": misses,
            "tuning": {"tuned_on": len(tune), "holdout": len(hold), "best_on_tune_set": best,
                       "holdout_with_current": current_hold, "holdout_with_tuned": tuned_hold}}


def _pct(r: Dict[str, Any]) -> str:
    if r["rate"] is None:
        return "n/a"
    return f"{r['k']}/{r['n']} = {r['rate']:.0%} (95% CI {r['ci95'][0]:.0%} to {r['ci95'][1]:.0%})"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    res = run()
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        w = res["whole_set"]
        print(f"Gold set: {res['items']} statements {res['gold_counts']}; reviewed_by: {res['reviewed_by'] or 'NOT YET REVIEWED'}")
        ct = res["current_thresholds"]
        print(f"Thresholds: supported >= {ct['supported']:.2f} coverage, uncertain >= {ct['uncertain']:.2f}\n")
        print("Confusion matrix (rows = system label, columns = gold label)")
        print("  " + " " * 12 + "".join(f"{g:>14}" for g in GOLD_LABELS))
        for s, row in w["confusion_matrix"].items():
            print(f"  {s:<12}" + "".join(f"{row[g]:>14}" for g in GOLD_LABELS))
        print(f"\nFalse supports (system supported, gold unsupported or contradicted): {_pct(w['false_support_rate'])}")
        print(f"Flag recall (bad statements not labeled supported): {_pct(w['flag_recall'])}")
        print(f"Supported recall (good statements kept supported):  {_pct(w['supported_recall'])}")
        print(f"'Partially' statements called supported: {len(w['partially_called_supported'])} of {res['gold_counts'].get('partially', 0)}")
        if res["false_support_rows"]:
            print("\nFalse supports, by statement:")
            for r in res["false_support_rows"]:
                print(f"  {r['id']} [{r['gold']}: {r['category']}] {r['statement']}")
        print("\nBy gold label and error category (system labels)")
        for k, v in res["by_category"].items():
            print(f"  {k:<40} {v}")
        t = res["tuning"]
        b = t["best_on_tune_set"]
        print(f"\nThreshold tuning: chosen on {t['tuned_on']} statements, scored on {t['holdout']} held-out statements")
        print(f"  best on tune set: supported >= {b['supported']:.2f}, uncertain >= {b['uncertain']:.2f} "
              f"({b['false_supports']} false supports, supported recall {b['supported_recall']:.0%})")
        for label, m in (("current thresholds", t["holdout_with_current"]), ("tuned thresholds", t["holdout_with_tuned"])):
            print(f"  holdout, {label}: false supports {len(m['false_supports'])}; "
                  f"flag recall {_pct(m['flag_recall'])}; supported recall {_pct(m['supported_recall'])}")
        print("\nThe checker is lexical. Misses listed above are statements whose words match the source "
              "but whose meaning differs; the human audit is the control for those.")
    return 0 if not res["whole_set"]["false_supports"] else 1


if __name__ == "__main__":
    sys.exit(main())
