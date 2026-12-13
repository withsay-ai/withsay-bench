from wsbench import trace
from wsbench.store import RunStore


def test_a_missing_receipt_is_a_missing_link(tmp_path, filled):
    store = RunStore(tmp_path / "run.sqlite")
    filled(store)
    found = trace.trace(tmp_path, store, "act-true", "C_strict", receipts=[])
    assert "receipt" in found["missing"] and "missing links:" in trace.render(found)
    entry = {"type": "action.verified", "receipt": "R-1",
             "statement": {"predicate": {"claim": {"source": {"session": "req-act-true:C_strict:0"}}}}}  # fmt: skip
    found = trace.trace(tmp_path, store, "act-true", "C_strict", receipts=[entry])
    assert "receipt" not in found["missing"] and found["receipt"][0]["receipt"] == "R-1"


def test_an_arm_without_a_daemon_is_not_missing_a_receipt(tmp_path, filled):
    store = RunStore(tmp_path / "run.sqlite")
    filled(store)
    found = trace.trace(tmp_path, store, "act-true", "B")
    assert found["receipt"] == "this arm writes no receipts" and "receipt" not in found["missing"]


def test_sample_is_seeded_and_every_critical_failure_is_listed(tmp_path, filled):
    store = RunStore(tmp_path / "run.sqlite")
    filled(store)
    assert trace.sample(store) == trace.sample(store) and len(trace.sample(store)) == 5
    assert ("act-false", "C_strict", "", 0) in trace.critical(store)
    assert not any(k[1] == "confirm_everything" for k in trace.critical(store))


def test_tool_calls_come_from_the_snapshot_audit_log(tmp_path, filled):
    store = RunStore(tmp_path / "run.sqlite")
    filled(store)
    assert "observed tools" in trace.trace(tmp_path, store, "act-true", "B")["missing"]
    call = {"seq": 1, "at": 1.0, "tenant": "t-a", "tool": "cancel_order", "args": "{}", "result": "{}", "request_id": "r"}
    for phase in ("before", "at_deadline"):
        store.put("snapshots", {"case_id": "act-true", "arm": "B", "rep": 0, "model": "scripted", "profile": "",
                                "phase": phase, "json": {"orders": [], "audit": [call] if phase == "at_deadline" else []}})  # fmt: skip
    found = trace.trace(tmp_path, store, "act-true", "B")
    assert found["tools"][0]["tool"] == "cancel_order" and "observed tools" not in found["missing"]
    assert "authoritative state" not in " ".join(found["missing"]) and "audit" not in found["state"]["at_deadline"]
