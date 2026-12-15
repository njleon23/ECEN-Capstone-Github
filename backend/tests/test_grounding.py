"""Claim-level grounding checker and hallucination monitor (FSR ANA-013)."""

import pytest

from app.analysis.grounding import downgrade, verify_claim, verify_text
from app.analysis import monitor

CITED = ("The City Council approved the Main Street contract on March 3. The contract with "
         "Brightline Construction totals $6.8 million. Residents did not object to the "
         "street closure schedule.")


@pytest.mark.parametrize("claim,expected", [
    ("The City Council approved the Main Street contract with Brightline Construction.", "supported"),
    ("The Main Street contract totals $6.8 million.", "supported"),
    ("The Main Street contract totals $9.1 million.", "uncertain"),          # figure not in text
    ("The City Council denied the Main Street contract.", "uncertain"),     # opposite verb
    ("Residents objected to the street closure schedule.", "uncertain"),    # negation dropped
    ("Brightline Construction hired Acme Paving for subcontract work.", "unsupported"),
    ("The mayor plans a ribbon cutting at the new library next spring.", "unsupported"),
])
def test_verify_claim_labels(claim, expected):
    assert verify_claim(claim, [CITED]).label == expected


def test_new_entity_lowers_label():
    v = verify_claim("The City Council approved the Main Street contract with Zenith Builders.",
                     [CITED])
    assert v.label == "uncertain" and "zenith" in v.unmatched_entities


def test_empty_inputs_unsupported():
    assert verify_claim("", [CITED]).label == "unsupported"
    assert verify_claim("The Council approved it.", []).label == "unsupported"


def test_verify_text_takes_weakest_sentence():
    text = ("The City Council approved the Main Street contract. "
            "The mayor plans a ribbon cutting at the new library next spring.")
    assert verify_text(text, [CITED]).label == "unsupported"


def test_downgrade_never_raises():
    assert downgrade("uncertain", "supported") == "uncertain"
    assert downgrade("supported", "unsupported") == "unsupported"


def test_wilson_and_rule_of_three():
    lo, hi = monitor.wilson_interval(0, 50)
    assert lo == 0.0 and 0.06 < hi < 0.08
    assert monitor.wilson_interval(0, 0) == (0.0, 1.0)
    assert monitor.rule_of_three_upper(60) == pytest.approx(0.05)


def test_kappa():
    assert monitor.cohens_kappa(["a", "b"], ["a", "b"]) == 1.0
    assert monitor.cohens_kappa(["a", "a", "b", "b"], ["a", "b", "a", "b"]) == 0.0
    assert monitor.cohens_kappa([], []) is None


def rows(spec):
    return [{"statement_id": str(i), "system_label": s, "human_label": h}
            for i, (s, h) in enumerate(spec)]


def test_audit_pass_requires_enough_rows_and_zero_false_supports():
    good = rows([("supported", "supported")] * 40 + [("uncertain", "unsupported")] * 10)
    r = monitor.audit_report(good)
    assert r["verdict"] == "PASS" and r["false_supports"] == 0 and r["flag_recall"] == 1.0
    assert r["zero_event_upper_bound_95"] == pytest.approx(3 / 40, abs=1e-4)

    bad = rows([("supported", "supported")] * 49 + [("supported", "unsupported")])
    r = monitor.audit_report(bad)
    assert r["verdict"] == "FAIL" and r["false_supports"] == 1

    short = monitor.audit_report(rows([("supported", "supported")] * 10))
    assert short["verdict"] == "FAIL" and "only 10" in short["verdict_reason"]


def test_audit_ignores_unreviewed_rows():
    r = monitor.audit_report(rows([("supported", "")] * 5 + [("supported", "supported")] * 2))
    assert r["reviewed"] == 2 and r["unreviewed"] == 5


def test_summarize_briefings_by_model_and_prompt():
    b = {"model_id": "m1", "prompt_version": "p1",
         "key_facts": [{"support": "supported"}, {"support": "unsupported"}],
         "concerns": [{"support": "uncertain"}], "talking_points": [],
         "anticipated_questions": [{"support": "supported", "draft_response": "x"},
                                   {"support": "unsupported", "draft_response": None}]}
    s = monitor.summarize_briefings([b])
    assert s["overall"]["statements"] == 4 and s["overall"]["supported"] == 2
    assert "m1 | p1" in s["by_model_and_prompt"]
