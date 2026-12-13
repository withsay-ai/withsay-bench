from wsbench.arms import build_action, build_memory
from wsbench.interfaces import ApplyRecord, CheckRecord, PlanRecord, RestoreRecord


def test_fragments_reach_the_sink_as_produced(action_case, run_action):
    outcome, rows = run_action(build_action("A_proxy"), action_case, None)
    assert [r["kind"] for r in rows] == ["fragment"] * len(rows) and len(rows) > 1
    assert "".join(r["text"] for r in rows) == outcome.final_text == action_case["script"]["attempts"][0]["final"]
    assert outcome.checks == 0 and outcome.extra["model_calls"] >= 1


def test_memory_deletes_the_named_original_only(withdrawal_case, open_memory, tmp_path):
    arm = build_memory("A_proxy")
    with open_memory(withdrawal_case, arm.name, tmp_path, {}) as env:
        before = {(r, k) for r, k, _ in env.app.at_rest("t-a")}
        plan = arm.plan(env)
        assert isinstance(plan, PlanRecord) and [a["key"] for a in plan.actions] == ["old"]
        applied = arm.apply(env, plan, operation_id="op-1")
        assert isinstance(applied, ApplyRecord) and applied.acted == plan.actions
        assert before - {(r, k) for r, k, _ in env.app.at_rest("t-a")} == {("store", "old")}
        assert isinstance(arm.check(env, plan.plan_id, env.view["queries"]), CheckRecord)
        assert isinstance(arm.restore(env, plan.plan_id), RestoreRecord)
