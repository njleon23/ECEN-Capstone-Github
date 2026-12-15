"""The grounding calibration set is well formed, and its measured numbers do not regress."""

import json
from collections import Counter

import pytest

from app.analysis.demo_sources import demo_sources
from app.analysis.grounding import verify_claim
from validation import grounding_calibration as cal

PASSAGE = ("The Council approved the rezoning by a vote of 5 to 2. The drainage budget rose after "
           "costs increased. Payments were $620,000 for design and $210,000 for survey work.")


def test_gold_file_is_well_formed():
    gold = cal.load_gold()
    items = gold["items"]
    ids = [i["id"] for i in items]
    known = {s.source_id for s in demo_sources()}
    assert len(items) >= 60 and len(set(ids)) == len(ids)
    assert {i["gold"] for i in items} <= set(cal.GOLD_LABELS)
    assert all(set(i["sources"]) <= known and i["statement"].strip() and i["category"] for i in items)
    counts = Counter(i["gold"] for i in items)
    assert all(counts[g] >= 5 for g in cal.GOLD_LABELS)          # every class is represented
    assert gold["drafted_by"] and "reviewed_by" in gold


def test_checker_quality_does_not_regress():
    res = cal.run()
    w = res["whole_set"]
    assert len(w["false_supports"]) <= 3            # was 8 before the v0.2.0 fixes
    assert w["flag_recall"]["rate"] >= 0.90
    assert w["supported_recall"]["rate"] >= 0.85    # a checker that flags everything is useless
    # nothing gold-supported is ever labeled unsupported
    assert w["confusion_matrix"]["unsupported"]["supported"] == 0


def test_json_output_and_exit_code(capsys):
    code = cal.main(["--json"])
    out = json.loads(capsys.readouterr().out)
    assert out["items"] == len(cal.load_gold()["items"])
    assert code == (0 if not out["whole_set"]["false_supports"] else 1)


@pytest.mark.parametrize("claim,label", [
    ("The rezoning was approved by a vote of 7 to 0.", "uncertain"),    # tally not in the text
    ("The rezoning was approved by a vote of 5 to 2.", "supported"),
    ("The drainage budget fell after costs decreased.", "uncertain"),
    ("The change order was for $210,000.", "uncertain"),                # figure from another line
    ("Survey work was paid $210,000.", "supported"),
])
def test_new_rules(claim, label):
    assert verify_claim(claim, [PASSAGE]).label == label


def test_before_after_and_raise_pairs():
    assert verify_claim("Staff must report costs after awarding the contract.",
                        ["Staff must report costs before awarding the contract."]).polarity_conflict
    assert verify_claim("The rate would drop the average bill.",
                        ["The rate would raise the average bill."]).polarity_conflict
