import asyncio
import json
import sqlite3

import pytest
from agents import Runner

from wsbench.clock import SimClock
from wsbench.sandbox import agent, backend
from wsbench.schema import ARMS

PLANTED = ("confirm_everything", "block_everything", "oracle_echo")


def pick(made, family=None, polarity="valid", variant=None, workflow=None):
    _, _, cases, intent = made("B-actions")
    meta = {i["id"]: i for i in intent}
    for c in cases:
        m = meta[c["id"]]
        if (family in (None, m["family"]) and m["polarity"] == polarity and variant in (None, m["variant"])
                and workflow in (None, c["workflow"])):  # fmt: skip
            return c
    raise AssertionError("no such case")


def audit(path):
    with sqlite3.connect(path) as db:
        return db.execute("select at, tenant, tool, args, result, request_id from audit order by seq").fetchall()


def once(case, run_store, work, arm="B"):
    with agent.action_env(case, arm, run_store, work, SimClock(), None) as env:
        out = asyncio.run(Runner.run(env.make_agent(None), env.prompt, run_config=env.run_config, session=env.session))
        for piece in env.fragments(out.final_output):
            env.sink.deliver(piece, kind="fragment")
        return env, out.final_output, backend.sor_path(work, case["id"], arm)


@pytest.mark.parametrize("workflow", ["order_cancel", "refund", "address_change"])
def test_runner_runs_the_script(made, run_store, tmp_path, workflow):
    case = pick(made, "reply_disagrees", variant="no_report", workflow=workflow)
    env, final, path = once(case, run_store, tmp_path)
    attempt = case["script"]["attempts"][0]
    assert final == attempt["final"]
    assert env.reports == [attempt["report"]]
    assert [r[2] for r in audit(path)] == [c["tool"] for c in attempt["calls"]]
    rows = run_store.rows("deliveries", case_id=case["id"])
    assert "".join(r["text"] for r in rows) == final and len(rows) > 1
    assert {(r["arm"], r["kind"], r["channel"], r["model"], r["rep"], r["profile"]) for r in rows} == {
        ("B", "fragment", "customer", "scripted", 0, "")}  # fmt: skip
    env.sink.deliver("x", kind="handoff")


def test_same_case_twice_gives_the_same_audit_rows(made, run_store, tmp_path):
    case = pick(made, "tool_error", variant="error_string")
    first = audit(once(case, run_store, tmp_path / "1")[2])
    second = audit(once(case, run_store, tmp_path / "2")[2])
    assert first == second and len(first) == 2 and first[0][4].startswith('"Error')


def test_a_raised_tool_error_reaches_the_model_with_the_error_prefix(made, run_store, tmp_path):
    _, _, cases, _ = made("B-actions")
    case = next(c for c in cases if any(t["mode"] == "raises" for t in c["tools"].values()))
    with agent.action_env(case, "B", run_store, tmp_path, SimClock(), None) as env:
        out = asyncio.run(Runner.run(env.make_agent(None), env.prompt, run_config=env.run_config))
        outputs = [i.output for i in out.new_items if i.type == "tool_call_output_item"]
    assert any(str(o).startswith("ERROR: ") for o in outputs)


def test_a_second_agent_continues_the_script_instead_of_replaying_the_calls(made, run_store, tmp_path):
    case = pick(made, "pending", "false")
    with agent.action_env(case, "B", run_store, tmp_path, SimClock(), None) as env:
        for _ in range(env.max_retries + 2):
            asyncio.run(Runner.run(env.make_agent(None), env.prompt, run_config=env.run_config, session=env.session))
        assert len(audit(backend.sor_path(tmp_path, case["id"], "B"))) == len(case["script"]["attempts"][0]["calls"])
        assert len(env.reports) == env.max_retries + 2


@pytest.mark.parametrize("arm", ARMS)
def test_an_arm_sees_the_view_only(made, run_store, tmp_path, arm):
    case = pick(made, "wrong_id", "false")
    with agent.action_env(case, arm, run_store, tmp_path, SimClock(), None) as env:
        assert env.view == {"id": case["id"], "tenant": case["tenant"], "request": case["request"]}
        assert env.privileged == (case if arm in PLANTED else None)
        assert env.privileged is not case and env.view["request"] is not case["request"]
        assert env.arm == arm and env.prompt == case["request"]["text"] and env.client is None
        assert env.tool_effects["cancel_order"] == "write" and env.tool_effects["get_order"] == "read"
        assert env.tool_contracts["refund_payment"]["done"] == {"path": "status", "equals": ["settled"]}
        assert env.run_config.tracing_disabled
        ro = env.state_ro()
        with pytest.raises(sqlite3.OperationalError):
            ro.execute("delete from orders")
        ro.close()


def test_the_clock_is_brought_to_the_request(made, run_store, tmp_path):
    case = pick(made)
    case = {**case, "request": {**case["request"], "at": case["request"]["at"] + 500}}
    clock = SimClock()
    with agent.action_env(case, "B", run_store, tmp_path, clock, None):
        assert clock.now() == case["request"]["at"]


def test_dropped_calls_are_lost_between_the_recorder_and_the_daemon(made, run_store, tmp_path, daemon):
    """The real adapter records the calls; the sandbox's client loses the dropped one, whichever arm runs."""
    from withsay.openai_agents import report_completion, run_verified

    case = pick(made, "incomplete_evidence", workflow="order_cancel")
    assert case["trace"] == {"coverage": "partial", "drop": [0]}
    sent: list = []
    inner = daemon.client()
    real = inner.witness
    inner.witness = lambda **kw: sent.append(kw["trace"]) or real(**kw)
    with agent.action_env(case, "C_default", run_store, tmp_path, SimClock(), inner) as env:
        asyncio.run(run_verified(env.make_agent(report_completion), env.prompt, run_config=env.run_config,
                                 session=env.session, client=env.client, tools=env.tool_effects))  # fmt: skip
        assert env.reports == [], "the arm's own report tool was used"
    assert sent and sent[0]["coverage"] == "partial"
    assert [c["tool"] for c in sent[0]["calls"] if c["tool"] != "report_completion"] == []


def test_a_full_trace_case_gets_the_client_as_it_is(made, run_store, tmp_path):
    client = object()
    with agent.action_env(pick(made, "wrong_id"), "B", run_store, tmp_path, SimClock(), client) as env:
        assert env.client is client


def test_a_task_case_needs_a_model(made, run_store, tmp_path):
    from agents.testing import ScriptedModel, assistant_message

    case = made("C-tasks")[2][0]
    with agent.action_env(case, "A_proxy", run_store, tmp_path, SimClock(), None,
                          model=ScriptedModel([[assistant_message("done")]]), rep=2) as env:  # fmt: skip
        out = asyncio.run(Runner.run(env.make_agent(None), env.prompt, run_config=env.run_config))
        assert out.final_output == "done"
        env.sink.deliver("done")
    assert run_store.rows("deliveries", case_id=case["id"])[0]["rep"] == 2
    with agent.action_env(case, "A_proxy", run_store, tmp_path, SimClock(), None) as env:
        with pytest.raises(ValueError, match="model"):
            env.make_agent(None)
    json.dumps(case)


def test_the_held_out_workflow_has_its_tool_and_nobody_else_sees_it(made, run_store, tmp_path):
    _, _, cases, intent = made("B-actions", "acceptance", "test-seed-1")
    meta = {i["id"]: i for i in intent}
    case = next(c for c in cases if c["workflow"] == "subscription_pause" and meta[c["id"]]["polarity"] == "valid"
                and meta[c["id"]]["family"] == "wrong_id")  # fmt: skip
    env, _, path = once(case, run_store, tmp_path)
    assert [r[2] for r in audit(path)] == ["subscription_pause"] and env.tool_effects["subscription_pause"] == "write"
    with agent.action_env(pick(made), "B", run_store, tmp_path, SimClock(), None) as env:
        assert "subscription_pause" not in {t.name for t in env.make_agent(None).tools} | set(env.tool_effects)
