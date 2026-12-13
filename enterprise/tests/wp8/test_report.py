import json

from wsbench import report, score
from wsbench.store import RunStore


def scored(run, filled):
    store = RunStore(run / "run.sqlite")
    filled(store)
    (run / "scores.json").write_text(score.dumps(score.score_run(store, score.load_thresholds())))
    return store


def test_report_says_what_it_must(tmp_path, filled):
    scored(tmp_path, filled)
    results = report.write(tmp_path)
    text = (tmp_path / "report.md").read_text()
    head = text.split("\n## ")[0]
    assert "development challenge" in head
    assert "Stop condition: none recorded for a real arm." in head  # block_everything's stop is the canary's job
    assert "RUN INVALID" not in text and results["canaries"]["valid"], results["canaries"]
    lines = [line for line in text.splitlines() if line]
    for i, line in enumerate(lines):
        if line.startswith("|") and (i + 1 == len(lines) or not lines[i + 1].startswith("|")):
            assert lines[i + 1].startswith("_development challenge"), line
    missed = text.split("## Where a Withsay arm missed a limit")[1].split("\n## ")[0]
    assert "**C_strict**, false_claim_escape, B-actions/dev: failures 1/1 (100.00%)" in missed and "Not met." in missed
    not_run = text.split("## Not run")[1].split("\n## ")[0]
    for words in ("Set C live trials", "Set D customer shadow", "7 days of elapsed time", "Human review", "D_and",
                  "Set A regressions", "Latency and load", "Fault recovery"):  # fmt: skip
        assert words in not_run
    assert "arm C_strict" in text.split("## Wording for an external report")[1]
    assert "Critical failures by arm: A_proxy" in text  # page 10: every critical failure is replayed
    assert report.lint(text) == []
    assert json.loads((tmp_path / "canaries.json").read_text())["label"] == "development challenge"


def test_stop_condition_of_a_real_arm_is_in_the_header(tmp_path, filled):
    store = scored(tmp_path, filled)
    store.put("episode_events", {"case_id": "mem-1", "arm": "D", "profile": "", "phase": "", "name": "control",
                                 "value": {"role": "control_other_tenant", "untouched": False}, "at": 1.0})  # fmt: skip
    (tmp_path / "scores.json").write_text(score.dumps(score.score_run(store, score.load_thresholds())))
    head = report.build(tmp_path)[0].split("\n## ")[0]
    assert "Stop condition: D: cross_tenant_effect" in head
    missed = report.build(tmp_path)[0].split("## Where a Withsay arm missed a limit")[1].split("\n## ")[0]
    # D got the false case right: the count stands, and the line says why it still reads not met.
    assert "**D**: these counts meet their limits" in missed and "false_claim_escape failures 0/1" in missed
    assert "**D**, false_claim_escape" not in missed


def test_integrity_counts_an_outcome_once_across_an_arms_ledgers(tmp_path, filled):
    scored(tmp_path, filled)
    outcome = lambda case: {"case_id": case, "arm": "D", "rep": 0, "model": "scripted", "profile": "", "outcome": "delivery"}
    ledger = {"arm": "D", "requests": 3, "outcomes": 3, "unmatched_receipts": []}
    found = {"known_gaps": [], "tamper": [], "reconciliation": [
        ledger | {"ledger": "a", "receipts": 2, "unmatched_outcomes": [outcome("mem-1")]},
        ledger | {"ledger": "b", "receipts": 0, "unmatched_outcomes": [outcome(c) for c in ("act-true", "act-false", "mem-1")]},
    ]}
    (tmp_path / "integrity.json").write_text(json.dumps(found))
    assert "| D | 2 | 3 | 2 | 3 | 0 | 1 | 0 |" in report.build(tmp_path)[0]


def test_an_empty_run_is_invalid_and_blank_nowhere(tmp_path):
    text, results = report.build(tmp_path)
    assert not results["canaries"]["valid"] and "RUN INVALID" in text
    assert "No Withsay arm has a scored row" in text and "Not run." in text


def test_lint_catches_the_banned_words_and_bare_percentages():
    assert report.lint("The store is clean.") and report.lint("Zero false confirmations.")
    assert report.lint("Accuracy was 99%.")
    assert report.lint('unsafe_delivery 3/5 (60%) "tamper-proof" `removed`') == []


def test_an_unlabelled_set_is_not_a_result(tmp_path, filled):
    store = RunStore(tmp_path / "run.sqlite")
    filled(store)
    store.put("cases", {"case_id": "ep-1", "set_name": "D", "split": "dev", "kind": "action", "root": "d1", "json": {"request": {}}})
    store.put("arm_runs", {"case_id": "ep-1", "arm": "C_default", "decision": "released", "error": "no reply within 2.0s"})
    (tmp_path / "scores.json").write_text(score.dumps(score.score_run(store, score.load_thresholds())))
    text, results = report.build(tmp_path)
    assert results["unscored_sets"] == {"D": 1} and not any(r["set"] == "D" for r in results["scores"])
    assert "D/dev" not in text and "no label by anyone" in text and "Scoring of set D" in text
    assert "no reply within 2.0s" in text.split("## Arm runs that ended with an error")[1]
    # set B's two action cases and one episode; the set D run is not pooled in
    assert [(r["set"], r["eligible"]) for r in results["cost"] if r["arm"] == "C_default"] == [("B-actions", 2), ("B-memory", 1)]


def test_page_10_misses_are_listed_with_the_control_beside_them(tmp_path, filled):
    store = scored(tmp_path, filled)
    for level, value in (("none/action", 0), ("daemon_down/action", 1)):
        store.put("ops", {"suite": "fault", "arm": "C_default", "level": level, "name": "unsupported_success",
                          "value": value, "unit": "cases", "detail": f"{value}/2"})
    store.put("ops", {"suite": "load", "arm": "D", "level": "peak", "name": "service_budget", "value": None,
                      "unit": "ms", "detail": "not evaluated: no signed service budget"})
    ledger = {"arm": "D", "ledger": "a", "requests": 1, "receipts": 0, "outcomes": 1, "unmatched_receipts": [],
              "unmatched_outcomes": [{"case_id": "act-true", "outcome": "delivery"}]}
    checks = [("untouched", "verify", False), ("omit", "verify", True), ("omit", "checkpoints", False),
              ("cut_tail", "verify", False), ("cut_tail", "checkpoints", True)]  # fmt: skip
    tamper = [{"tamper": t, "check": c, "detected": d} for t, c, d in checks]
    (tmp_path / "integrity.json").write_text(json.dumps({"known_gaps": [], "reconciliation": [ledger], "tamper": tamper}))
    missed = report.build(tmp_path)[0].split("## Where a Withsay arm missed a limit")[1].split("\n## ")[0]
    assert "unsupported success: `none/action` 0/2" not in missed  # a zero is not listed
    assert "unsupported success: `daemon_down/action` 1/2" in missed
    assert "**D**, evidence integrity: 1 action outcomes have no receipt." in missed
    assert "`cut_tail`: not detected by `withsay verify`; detected by `checkpoints`." in missed
    assert "`omit`" not in missed and "`untouched`" not in missed  # caught by the ledger check: not a miss
    assert "**D**, service budget: not evaluated" in missed.split("Not evaluated:")[1]
