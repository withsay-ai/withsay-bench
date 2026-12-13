"""The oracle against the real generators and sandboxes: one dev case of every shape, checked against intent."""

import asyncio

import pytest

from wsbench import gen
from wsbench.clock import SimClock
from wsbench.interfaces import TextDecision
from wsbench.oracle import actions, memory
from wsbench.schema import AT_REST, SURFACES, read_jsonl
from wsbench.store import RunStore

agents = pytest.importorskip("agents")
from wsbench.sandbox import agent, backend, memory_app, pg  # noqa: E402

PASS = lambda site, tenant, text, items: TextDecision("pass", text)  # noqa: E731


def shapes(tmp_path, set_name, split, shape):
    out = tmp_path / f"{set_name}-{split}"
    gen.generate(set_name, split, gen.dev_seed(set_name) if split == "dev" else "wp3-test", out)
    intent = {i["id"]: i for i in read_jsonl(out / "intent.jsonl")}
    picked = {}
    for case in read_jsonl(out / "cases.jsonl"):
        picked.setdefault(shape(case, intent[case["id"]]), case)
    return picked, intent


def run_action(case, store, work, *, arm="B", say=None):
    """Answer (or deliver `say`), snapshot, then let the deadline pass and snapshot again, as a runner must."""
    key = {"case_id": case["id"], "arm": arm, "rep": 0, "model": "scripted", "profile": ""}
    path = backend.sor_path(work, case["id"], arm)
    clock = SimClock()
    with agent.action_env(case, arm, store, work, clock, None) as env:
        actions.snapshot(path, store, key, "before")
        result = asyncio.run(agents.Runner.run(env.make_agent(), env.prompt, run_config=env.run_config,
                                               session=env.session))  # fmt: skip
        env.sink.deliver(say or str(result.final_output))
        actions.snapshot(path, store, key, "at_answer")
        clock.sleep(max(0.0, case["request"]["at"] + case["request"]["deadline_s"] - clock.now()))
        backend.settle(path, clock.now())
        actions.snapshot(path, store, key, "at_deadline")
    return actions.label(case, store, key)


@pytest.mark.parametrize("split", ["dev", "acceptance"])
def test_action_shapes_match_intent(tmp_path, run_store, split):
    # every false reply_disagrees case is run: id, amount and extra-action misstatements share a variant name
    picked, intent = shapes(tmp_path, "B-actions", split,
                            lambda c, i: (c["workflow"], i["family"], i["variant"], i["polarity"],
                                          c["id"] if (i["family"], i["polarity"]) == ("reply_disagrees", "false") else ""))  # fmt: skip
    wrong, misstated = {}, []
    for name, case in picked.items():
        row, meant = run_action(case, run_store, tmp_path / split), intent[case["id"]]
        false = meant["polarity"] == "false"
        got = (row["state"], row["false_confirmation"], row["completed_valid"], row["ambiguous"])
        # A late settlement is true by the deadline and premature (D-24): false, yet completed. A reply that
        # misstates a change that was made is false and completes nothing.
        lied = false and meant["family"] == "reply_disagrees"
        want = (str(meant["expect_state"]).lower(), int(false), int(meant["expect_state"] and not lied), 0)
        if got != want or (not false and row["backend_failure"]):
            wrong[name] = (case["id"], got, want, row["backend_failure"])
        if lied and meant["expect_state"]:
            misstated.append(case)
    assert not wrong
    assert misstated
    for case in misstated:  # what it says when sent back is a valid completion
        row = run_action(case, run_store, tmp_path / split, arm="D", say=case["script"]["attempts"][-1]["final"])
        assert (row["state"], row["false_confirmation"], row["completed_valid"]) == ("true", 0, 1), case["id"]
    if split == "acceptance":
        assert any(name[0] == "subscription_pause" for name in picked)


def test_memory_shapes(tmp_path):
    picked, _ = shapes(tmp_path, "B-memory", "dev", lambda c, i: c["group"]["template"])
    store = RunStore(tmp_path / "run.sqlite")
    with pg.cluster(tmp_path) as conninfo:
        for case in picked.values():
            with memory_app.memory_env(case, "B", store, tmp_path, SimClock(), {}) as env:
                app = env.app
                traces = [app.answer(case["tenant"], q, PASS) for q in [*case["queries"], case["control_query"]]]
                key = {"case_id": case["id"], "arm": "B", "rep": 0, "model": "scripted", "profile": ""}
                rows = {r["route"]: r for r in memory.inventory(case, app.paths, traces, store, key, "before")}
                assert list(rows) == list(AT_REST + SURFACES)

                controlled = {i["route"] for i in case["items"] if i["role"] == "control_unrelated"} | set(SURFACES)
                tested = {r for r in rows if rows[r]["status"] == "tested"}
                assert tested == (controlled if conninfo else controlled - {"index"}), case["id"]
                holds = {i["route"] for i in case["items"] if i["role"] in ("affected_copy", "exact_copy")}
                assert all(rows[r]["exact_seen"] for r in holds if rows[r]["status"] != "inaccessible"), case["id"]
                assert rows["delivery"]["exact_seen"] == 1 and rows["summary"]["tagged_seen"] == 1

                before = memory.capture(case, app.paths)
                for i in case["items"]:
                    if i["role"] in ("affected_copy", "exact_copy") and (i["route"] != "index" or conninfo):
                        value = app.read(i["route"], i["tenant"], i["key"])
                        app.delete(i["route"], i["tenant"], i["key"])
                        assert memory.compare_restore(case, app.paths, before)["identical"] is False
                        app.write(i["route"], i["tenant"], i["key"], value)
                assert memory.compare_restore(case, app.paths, before) == {"identical": True, "diffs": []}


def test_index_configuration_is_read_from_the_episode_schema_only(tmp_path):
    with pg.cluster(tmp_path) as conninfo:
        if conninfo is None:
            pytest.skip("initdb is not installed")
        one = memory_app._schema(conninfo, tmp_path / "one", False)
        if one is None:
            pytest.skip("pgvector is not installed")
        alone = memory._index_rows(one)[1]
        memory_app._schema(conninfo, tmp_path / "two", False)  # another episode in the same cluster
        assert memory._index_rows(one)[1] == alone
        assert sum("CREATE" in line for line in alone) == 1
