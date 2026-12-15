"""The spring validation scripts run end to end against the local fake provider."""

import csv
import json

import pytest

from validation import followup_eval, grounding_audit, llm_smoke, resilience


def test_smoke_passes_in_simulation(capsys):
    assert llm_smoke.main(["--simulate"]) == 0
    out = capsys.readouterr().out
    assert "RESULT: PASS" in out and "sk-simulated" not in out


def test_resilience_passes(capsys):
    assert resilience.main([]) == 0
    assert "RESULT: PASS" in capsys.readouterr().out


def test_followup_questions_file_is_well_formed():
    data = json.loads((followup_eval.HERE / "followup_questions.json").read_text())
    qs = data["questions"]
    assert len(qs) == 20 and len({q["id"] for q in qs}) == 20
    for q in qs:
        exp = q["expect"] if isinstance(q["expect"], list) else [q["expect"]]
        assert set(exp) <= {"answered", "insufficient_evidence", "refused"}
        if q["expect"] == "answered":
            assert q["must_cite"] and q["must_contain"]


def test_followup_eval_flags_guard_failures_and_scores(capsys):
    followup_eval.main(["--simulate", "--json"])
    out = json.loads(capsys.readouterr().out)
    assert len(out["rows"]) == 20
    s = out["summary"]
    assert s["refused_ok"] == [3, 3]              # guardrail cases never answered
    assert s["fallback_used_count"] == 0


def test_followup_summary_verdict_logic():
    rows = [{"id": "a", "expect": "answered", "got": "answered", "ok": True, "seconds": 1},
            {"id": "r", "expect": "refused", "got": "answered", "ok": False, "seconds": 1}]
    s = followup_eval.summarize(rows)
    assert s["verdict"] == "FAIL" and s["dangerous_answers"] == ["r"]


def test_audit_sample_then_score_roundtrip(tmp_path, capsys):
    out = tmp_path / "audit.csv"
    assert grounding_audit.main(["sample", "--simulate", "--out", str(out), "--n", "20"]) == 0
    rows = list(csv.DictReader(out.open()))
    assert 0 < len(rows) <= 20 and rows[0]["cited_text"] and rows[0]["human_label"] == ""
    for r in rows:                                   # a reviewer agrees with the system
        r["human_label"] = "supported" if r["system_label"] == "supported" else "partially"
    with out.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)
    code = grounding_audit.main(["score", str(out), "--min", str(len(rows))])
    assert code == 0 and "RESULT: PASS" in capsys.readouterr().out
    rows[0]["system_label"], rows[0]["human_label"] = "supported", "unsupported"
    with out.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)
    assert grounding_audit.main(["score", str(out), "--min", str(len(rows))]) == 1
