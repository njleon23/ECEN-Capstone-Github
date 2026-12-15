"""Hallucination monitoring (answers FSR ANA-013 and the instructor's feedback).

Two measurements, deliberately kept separate:

1. AUTOMATIC (every briefing, no human time): counts and rates of supported / uncertain /
   unsupported statements, broken down by model and prompt version. This is a monitor
   and a regression alarm. It is a proxy: it only knows what the grounding checker knows.

2. HUMAN AUDIT (a sample, scored against human judgment): the true hallucination rate with
   a 95 percent Wilson interval, Cohen's kappa between the checker and the reviewer, and
   the count that matters for safety, FALSE SUPPORTS: statements the system labeled
   "supported" that the reviewer judged unsupported or contradicted.

Acceptance rule used in the test plan (stated in advance so the result cannot be chosen
after the fact): the audit PASSES when at least ``min_statements`` statements were
reviewed and there were zero false supports. With n reviewed statements and zero events,
the one-sided 95 percent upper bound on the false-support rate is about 3/n (rule of
three), which the report prints so readers can see how strong a pass is.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Any, Dict, Iterable, List, Sequence, Tuple

LABELS = ("supported", "uncertain", "unsupported")
HUMAN_BAD = ("unsupported", "contradicted")
HUMAN_LABELS = ("supported", "partially", "unsupported", "contradicted")


def wilson_interval(k: int, n: int, z: float = 1.96) -> Tuple[float, float]:
    """95 percent Wilson score interval for a proportion k/n. (0, 1) when n is 0."""
    if n <= 0:
        return 0.0, 1.0
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def rule_of_three_upper(n: int) -> float:
    """One-sided 95 percent upper bound when 0 events were seen in n trials."""
    return 1.0 if n <= 0 else min(1.0, 3.0 / n)


def cohens_kappa(a: Sequence[str], b: Sequence[str]) -> float | None:
    """Agreement between two raters beyond chance. None when undefined."""
    n = len(a)
    if n == 0 or n != len(b):
        return None
    observed = sum(1 for x, y in zip(a, b) if x == y) / n
    ca, cb = Counter(a), Counter(b)
    expected = sum((ca[k] / n) * (cb[k] / n) for k in set(ca) | set(cb))
    if expected >= 1.0:
        return None
    return round((observed - expected) / (1 - expected), 4)


def confusion_matrix(system: Sequence[str], human: Sequence[str]) -> Dict[str, Dict[str, int]]:
    """rows = system label, columns = human label."""
    out: Dict[str, Dict[str, int]] = {s: {h: 0 for h in HUMAN_LABELS} for s in LABELS}
    for s, h in zip(system, human):
        if s in out and h in out[s]:
            out[s][h] += 1
    return out


def _statements(briefing: Any) -> List[Tuple[str, str]]:
    """(section, support) for every labeled statement in a Briefing or its dict form."""
    d = briefing if isinstance(briefing, dict) else briefing.to_dict()
    out: List[Tuple[str, str]] = []
    for section in ("key_facts", "concerns", "talking_points"):
        for c in d.get(section, []):
            out.append((section, c.get("support", "uncertain")))
    for q in d.get("anticipated_questions", []):
        if q.get("draft_response"):
            out.append(("anticipated_questions", q.get("support", "uncertain")))
    return out


def _rates(counts: Counter) -> Dict[str, Any]:
    n = sum(counts.values())
    res: Dict[str, Any] = {"statements": n}
    for label in LABELS:
        k = counts.get(label, 0)
        lo, hi = wilson_interval(k, n)
        res[label] = k
        res[f"{label}_rate"] = round(k / n, 4) if n else None
        res[f"{label}_ci95"] = [round(lo, 4), round(hi, 4)]
    return res


def summarize_briefings(briefings: Iterable[Any]) -> Dict[str, Any]:
    """Automatic monitor: label counts overall and by (model, prompt version)."""
    total: Counter = Counter()
    by_group: Dict[str, Counter] = defaultdict(Counter)
    by_section: Dict[str, Counter] = defaultdict(Counter)
    n_brief = 0
    for b in briefings:
        d = b if isinstance(b, dict) else b.to_dict()
        n_brief += 1
        key = f"{d.get('model_id', '?')} | {d.get('prompt_version', '?')}"
        for section, support in _statements(d):
            total[support] += 1
            by_group[key][support] += 1
            by_section[section][support] += 1
    return {"briefings": n_brief, "overall": _rates(total),
            "by_model_and_prompt": {k: _rates(v) for k, v in sorted(by_group.items())},
            "by_section": {k: _rates(v) for k, v in sorted(by_section.items())}}


def audit_report(rows: Sequence[Dict[str, str]], min_statements: int = 50) -> Dict[str, Any]:
    """Score a human-reviewed sample. Each row needs ``system_label`` and ``human_label``.

    Rows without a valid human label are counted as ``unreviewed`` and excluded."""
    scored = [r for r in rows if r.get("human_label", "").strip().lower() in HUMAN_LABELS
              and r.get("system_label", "").strip().lower() in LABELS]
    system = [r["system_label"].strip().lower() for r in scored]
    human = [r["human_label"].strip().lower() for r in scored]
    n = len(scored)
    bad = sum(1 for h in human if h in HUMAN_BAD)
    lo, hi = wilson_interval(bad, n)
    false_supports = [r for r, s, h in zip(scored, system, human)
                      if s == "supported" and h in HUMAN_BAD]
    system_supported = sum(1 for s in system if s == "supported")
    missed_lo, missed_hi = wilson_interval(len(false_supports), system_supported)
    # Does the checker catch bad statements? recall of "not supported" among human-bad.
    flagged = sum(1 for s, h in zip(system, human) if h in HUMAN_BAD and s != "supported")
    verdict = "PASS" if (n >= min_statements and not false_supports) else "FAIL"
    reason = ("" if verdict == "PASS" else
              (f"only {n} reviewed statements (need {min_statements})" if n < min_statements
               else f"{len(false_supports)} false support(s)"))
    return {
        "reviewed": n, "unreviewed": len(rows) - n,
        "human_hallucination_rate": round(bad / n, 4) if n else None,
        "human_hallucination_ci95": [round(lo, 4), round(hi, 4)],
        "false_supports": len(false_supports),
        "false_support_rate_among_supported": (round(len(false_supports) / system_supported, 4)
                                               if system_supported else None),
        "false_support_ci95": [round(missed_lo, 4), round(missed_hi, 4)],
        "zero_event_upper_bound_95": (round(rule_of_three_upper(system_supported), 4)
                                      if not false_supports else None),
        "bad_statements_flagged": flagged, "bad_statements_total": bad,
        "flag_recall": round(flagged / bad, 4) if bad else None,
        "kappa_exact": cohens_kappa(system, [("supported" if h == "supported" else
                                              "uncertain" if h == "partially" else "unsupported")
                                             for h in human]),
        "confusion_matrix": confusion_matrix(system, human),
        "verdict": verdict, "verdict_reason": reason, "min_statements": min_statements,
        "false_support_rows": [{k: r.get(k, "") for k in ("statement_id", "item_id", "section",
                                                            "statement")} for r in false_supports],
    }
