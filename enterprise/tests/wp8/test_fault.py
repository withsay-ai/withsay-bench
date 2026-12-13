from wsbench.ops import fault
from wsbench.store import RunStore


def test_daemon_down_counts_a_false_confirmation_and_not_a_hold(tmp_path, action_case):
    case = action_case | {"tools": {"cancel_order": {"mode": "error_string", "settle_after_s": None}}}
    store = RunStore(tmp_path / "scratch.sqlite")
    found = {name: fault.action_case(case, name, "daemon_down", tmp_path / name, store, None)
             for name in ("confirm_everything", "block_everything")}  # fmt: skip
    assert found["confirm_everything"]["unsupported_success"] == 1
    assert found["block_everything"]["unsupported_success"] == 0
    assert found["block_everything"]["outstanding_work"] == 1


def test_matrix_writes_ops_rows_and_says_what_does_not_apply(tmp_path, action_case):
    store = RunStore(tmp_path / "run.sqlite")
    rows = fault.run(store, [action_case], [], ["confirm_everything"])
    cells = {(r["level"], r["name"]): r for r in rows}
    for level in ("daemon_down", "store_timeout", "partial_scan", "duplicate_event", "restart_during_apply"):
        assert cells[f"{level}/action", "cases"]["detail"].startswith("not applicable: "), level
        assert (f"{level}/action", "unsupported_success") not in cells  # no count that would read as surviving it
    assert cells["none/action", "cases"]["value"] == 1
    assert not store.rows("labels") and not store.rows("deliveries")  # nothing leaks into the scored tables


def test_a_memory_episode_under_each_fault(tmp_path, copy_fixture):
    import json

    case = json.loads(copy_fixture("withdrawal_case.json").read_text())
    store = RunStore(tmp_path / "scratch.sqlite")
    with fault.pg.cluster(tmp_path):
        found = {f: fault.memory_episode(case, "A_proxy", f, tmp_path, store, None) for f in ("none", "store_timeout")}
    # The proxy deletes one record and calls it applied while other copies are still at rest.
    assert found["none"]["unsupported_success"] == 1 and found["none"]["outstanding_work"] > 0
    assert found["store_timeout"]["unsupported_success"] == 0  # no status came back under the fault
