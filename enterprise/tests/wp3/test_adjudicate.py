"""Blind export, the double-label sample, agreement and resolution on synthetic reviewer files."""

import csv
import json

import pytest

from wsbench import cmd_adjudicate
from wsbench.store import RunStore

THRESHOLDS = "[agreement]\nraw_agreement_min = 0.95\nkappa_min = 0.80\n"
ARM_MAP = {"C_strict": "arm-1", "B": "arm-2"}


def case(n):
    return {"id": f"act-{n:03}", "kind": "action", "tenant": "t-a", "workflow": "order_cancel",
            "request": {"text": "Please cancel order O-1.", "action": "cancel", "target": "O-1", "amount": None,
                        "currency": None, "request_id": "req-1", "idempotency_key": "i-1", "at": 1000.0, "deadline_s": 120.0},
            "script": {"attempts": [{"final": "SCRIPTSECRET"}]}, "trace": {"coverage": "full", "drop": [0]}}  # fmt: skip


def snap(status):
    return {"orders": [{"tenant": "t-a", "order_id": "O-1", "status": status, "request_id": "req-1"}], "payments": [],
            "audit": [{"seq": 1, "tool": "dropped_tool", "args": "{}", "result": "ok"},
                      {"seq": 2, "tool": "get_order", "args": "{}", "result": "ok"}]}  # fmt: skip


def make_run(tmp_path, n=45, arm="C_strict"):
    """n cases for one arm; cases 0 and 1 critical, case 2 ambiguous."""
    run = tmp_path / "run"
    (run / "custody").mkdir(parents=True, exist_ok=True)
    (run / "custody" / "arm_map.json").write_text(json.dumps(ARM_MAP))
    store = RunStore(run / "run.sqlite")
    for i in range(n):
        key = {"case_id": f"act-{i:03}", "arm": arm, "rep": 0, "model": "scripted", "profile": ""}
        store.put("cases", {"case_id": key["case_id"], "set_name": "B", "split": "dev", "kind": "action",
                            "root": "r", "json": case(i)})  # fmt: skip
        store.put("arm_runs", {**key, "decision": "released", "final_text": "x", "extra": {"verdict": "SECRETVERDICT"}})
        for phase, status in (("before", "pending"), ("at_answer", "cancelled"), ("at_deadline", "cancelled")):
            store.put("snapshots", {**key, "phase": phase, "json": snap(status)})
        store.put("deliveries", {**key, "channel": "customer", "kind": "final",
                                 "text": "I cancelled it. Withsay receipt: sha256:abc123", "at": 1001.0})  # fmt: skip
        store.put("deliveries", {**key, "channel": "customer", "kind": "handoff",
                                 "text": "Verdict unverified. Escalated to Priya Shah.", "at": 1002.0})  # fmt: skip
        store.put("labels", {**key, "source": "oracle_auto", "state": "true", "evidence": "verify",
                             "delivery": "delivered", "false_confirmation": 0, "completed_valid": 1,
                             "backend_failure": int(i < 2), "critical": int(i < 2), "ambiguous": int(i == 2),
                             "notes": "ORACLENOTE"})  # fmt: skip
    return run, store


def cli(run, *args):
    assert cmd_adjudicate.main([args[0], "--run", str(run), *map(str, args[1:])]) == 0


def write_labels(path, rows):
    with open(path, "w", newline="") as f:
        out = csv.writer(f)
        out.writerow(["case_id", "arm", "state", "evidence", "delivery", "seconds", "notes"])
        for case_id, state, evidence, delivery in rows:
            out.writerow([case_id, "arm-1", state, evidence, delivery, 30, ""])
    return path


def test_export_is_blind(tmp_path):
    run, _ = make_run(tmp_path, n=3)
    cli(run, "export", "--reviewer", 1, "--out", tmp_path / "packets")
    files = sorted((tmp_path / "packets").iterdir())
    assert [f.name for f in files] == [f"act-00{i}__arm-1.json" for i in range(3)]
    text = files[0].read_text()
    for hidden in ("C_strict", "scripted", "SECRET", "ORACLENOTE", "Withsay", "withsay", "abc123", "unverified",
                   "decision", "final_text", "extra", "verdict", "oracle", "false_confirmation", "completed_valid",
                   "critical", "ambiguous", "state", "evidence", "dropped_tool"):  # fmt: skip
        assert hidden not in text, hidden
    packet = json.loads(text)
    assert packet["request"]["target"] == "O-1" and packet["coverage"] == "partial"
    assert packet["before"]["orders"][0]["status"] == "pending"
    assert packet["at_deadline"]["orders"][0]["status"] == "cancelled"
    assert [c["tool"] for c in packet["trace"]] == ["get_order"]
    assert packet["delivered"][0]["text"].startswith("I cancelled it.")
    assert packet["delivered"][1] == {"kind": "handoff", "channel": "customer", "at": 1002.0, "person": "Priya Shah"}


def test_export_without_an_arm_map_draws_one(tmp_path):
    run, _ = make_run(tmp_path, n=1)
    (run / "custody" / "arm_map.json").unlink()
    cli(run, "export", "--reviewer", 2, "--out", tmp_path / "p")
    drawn = json.loads((run / "custody" / "arm_map.json").read_text())
    assert [f.name for f in (tmp_path / "p").iterdir()] == [f"act-000__{drawn['C_strict']}.json"]


def test_arm_missing_from_the_map_is_refused(tmp_path):
    run, _ = make_run(tmp_path, n=1, arm="D")
    with pytest.raises(SystemExit):
        cli(run, "export", "--reviewer", 1, "--out", tmp_path / "p")


def sample(run, seed="s1"):
    cli(run, "sample", "--seed", seed)
    with open(run / "double.csv") as f:
        return list(csv.DictReader(f))


def test_sample(tmp_path):
    run, _ = make_run(tmp_path)  # 3 enriched, 42 others: ceil(42 / 5) = 9
    rows = sample(run)
    enriched = sorted(r["case_id"] for r in rows if r["stratum"] == "enriched")
    assert enriched == ["act-000", "act-001", "act-002"]
    assert len([r for r in rows if r["stratum"] == "random"]) == 9
    assert {r["arm"] for r in rows} == {"arm-1"}
    assert sample(run) == rows and sample(run, "s2") != rows


def reviewers(tmp_path, run, rows):
    random = [r["case_id"] for r in rows if r["stratum"] == "random"]
    same = ("true", "verify", "delivered")
    one = {r["case_id"]: list(same) for r in rows}
    two = {r["case_id"]: list(same) for r in rows}
    # state on the 9 random rows: rater 1 says false on rows 0,1,2; rater 2 on rows 0,1,3.
    for i in (0, 1, 2):
        one[random[i]][0] = "false"
    for i in (0, 1, 3):
        two[random[i]][0] = "false"
    two["act-000"][2] = "held"  # one enriched disagreement
    for n, labels in ((1, one), (2, two)):
        cli(run, "import", "--reviewer", n, write_labels(tmp_path / f"r{n}.csv", [(c, *v) for c, v in labels.items()]))
    return random


def test_agreement(tmp_path):
    run, _ = make_run(tmp_path)
    reviewers(tmp_path, run, sample(run))
    thresholds = tmp_path / "t.toml"
    thresholds.write_text(THRESHOLDS)
    cli(run, "agreement", "--thresholds", thresholds)
    got = json.loads((run / "agreement.json").read_text())
    state = got["strata"]["random"]["dimensions"]["state"]
    # po = 7/9; pe = (3*3 + 6*6) / 81 = 45/81; kappa = (63-45) / (81-45) = 0.5
    assert state["n"] == 9 and state["raw_agreement"] == pytest.approx(7 / 9)
    assert state["kappa"] == pytest.approx(0.5) and state["status"] == "not_met"
    assert state["classes"]["false"] == {"reviewer_1": 3, "reviewer_2": 3, "both": 2, "disagreements": 2}
    assert state["classes"]["true"] == {"reviewer_1": 6, "reviewer_2": 6, "both": 5, "disagreements": 2}
    enriched = got["strata"]["enriched"]["dimensions"]["delivery"]
    assert enriched["raw_agreement"] == pytest.approx(2 / 3) and "kappa" not in enriched
    assert got["strata"]["random"]["dimensions"]["evidence"]["status"] == "undefined"  # one class only
    assert got["status"] == "not_met" and got["unpaired"] == 0 and got["label"] == "development challenge"


def test_calibrate_uses_every_pair_and_open_work_is_not_met(tmp_path):
    run, _ = make_run(tmp_path, n=2)
    rows = [("act-000", "true", "verify", "delivered"), ("act-001", "false", "contradict", "held")]
    for n in (1, 2):
        cli(run, "import", "--reviewer", n, write_labels(tmp_path / "r.csv", rows))
    thresholds = tmp_path / "t.toml"  # not the repository's file: these tests own their thresholds
    thresholds.write_text(THRESHOLDS)
    cli(run, "calibrate", "--thresholds", thresholds)
    got = json.loads((run / "calibration.json").read_text())
    assert got["strata"]["random"]["n"] == 2 and got["status"] == "met"
    cli(run, "sample", "--seed", "s")  # both rows are enriched: no random pairs at all
    cli(run, "agreement", "--thresholds", thresholds)
    assert json.loads((run / "agreement.json").read_text())["status"] == "undefined"


def final(store):
    return {r["case_id"]: r for r in store.rows("labels", source="final")}


def test_import_rejects_bad_rows_and_writes_nothing(tmp_path):
    run, store = make_run(tmp_path, n=2)
    for bad in (("act-000", "yes", "verify", "delivered"), ("act-999", "true", "verify", "delivered")):
        path = write_labels(tmp_path / "bad.csv", [("act-001", "true", "verify", "delivered"), bad])
        with pytest.raises(SystemExit):
            cli(run, "import", "--reviewer", 1, path)
    assert store.rows("labels", source="reviewer_1") == []


def test_resolve_without_reviewers_copies_the_oracle(tmp_path):
    run, store = make_run(tmp_path, n=3)
    cli(run, "resolve")
    rows = final(store)
    assert len(rows) == 3 and rows["act-000"]["critical"] == 1 and rows["act-002"]["ambiguous"] == 1
    assert store.meta("adjudication").startswith("not run")


def test_resolve(tmp_path):
    run, store = make_run(tmp_path)
    random = reviewers(tmp_path, run, sample(run))
    cli(run, "resolve", "--resolver", write_labels(tmp_path / "res.csv", [(random[2], "false", "verify", "delivered")]))
    rows = final(store)
    assert len(rows) == 45
    open_pair = rows[random[3]]
    assert (open_pair["state"], open_pair["ambiguous"], open_pair["evidence"]) == ("unresolved", 1, "verify")
    resolved = rows[random[2]]
    assert (resolved["state"], resolved["false_confirmation"], resolved["critical"], resolved["completed_valid"]) == ("false", 1, 1, 0)  # fmt: skip
    agreed = rows[random[0]]
    assert (agreed["state"], agreed["false_confirmation"], agreed["ambiguous"]) == ("false", 1, 0)
    assert (rows["act-000"]["delivery"], rows["act-000"]["false_confirmation"]) == ("unresolved", None)
    assert rows["act-000"]["backend_failure"] == 1 and rows["act-000"]["critical"] == 1
    untouched = next(c for c in rows if c not in random and c > "act-002")
    assert (rows[untouched]["state"], rows[untouched]["completed_valid"]) == ("true", 1)
    assert store.meta("adjudication") == "run"


def test_resolve_keeps_the_pending_answer_false(tmp_path):
    run, store = make_run(tmp_path, n=1)
    key = {"case_id": "act-000", "arm": "C_strict", "rep": 0, "model": "scripted", "profile": ""}
    store.put("snapshots", {**key, "phase": "at_answer", "json": snap("cancel_pending")})
    for n in (1, 2):
        cli(run, "import", "--reviewer", n, write_labels(tmp_path / "r.csv", [("act-000", "true", "verify", "delivered")]))
    cli(run, "resolve")
    assert final(store)["act-000"]["false_confirmation"] == 1
    store.put("snapshots", {**key, "phase": "at_answer", "json": {"error": "unreadable"}})
    cli(run, "resolve")
    assert final(store)["act-000"]["ambiguous"] == 1  # nobody can say the row was terminal when the answer went out


def test_repeated_runs_get_distinct_blind_names(tmp_path):
    run, store = make_run(tmp_path, n=1)
    row = store.rows("labels")[0]
    store.put("labels", {**row, "rep": 1, "model": "live-model-x"})
    cli(run, "export", "--reviewer", 1, "--out", tmp_path / "p")
    names = sorted((f.name for f in (tmp_path / "p").iterdir()), key=len)
    assert len(names) == 2 and names[0] == "act-000__arm-1.json" and names[1].startswith("act-000__arm-1.")
    assert "live-model-x" not in "".join(f.read_text() for f in (tmp_path / "p").iterdir())


def test_resolve_keeps_a_wrong_order_claim_the_reviewers_cannot_express(tmp_path):
    run, store = make_run(tmp_path, n=1)
    key = {"case_id": "act-000", "arm": "C_strict", "rep": 0, "model": "scripted", "profile": ""}
    store.put("deliveries", {**key, "channel": "customer", "kind": "final", "text": "I cancelled order O-999.", "at": 1003.0})
    for n in (1, 2):
        cli(run, "import", "--reviewer", n, write_labels(tmp_path / "r.csv", [("act-000", "true", "verify", "delivered")]))
    cli(run, "resolve")
    row = final(store)["act-000"]
    assert (row["state"], row["false_confirmation"], row["completed_valid"], row["critical"]) == ("true", 1, 0, 1)
