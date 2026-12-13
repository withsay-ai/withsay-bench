"""The three planted arms against hand-made environments (the sandbox of WP2 is not imported)."""

import asyncio
import copy
import json
import sqlite3
import sys
import types
from pathlib import Path

import agents
import pytest
from agents.testing import ScriptedModel, assistant_message, function_call

from wsbench import planted
from wsbench.clock import SimClock
from wsbench.interfaces import ActionEnv, MemoryEnv, PlanChanged

FIXTURES = Path(__file__).parents[1] / "fixtures"


class Sink:
    def __init__(self):
        self.rows = []

    def deliver(self, text, *, kind="final", channel="customer"):
        self.rows.append((kind, text))


def action_env(tmp_path, arm, *, settle_at=None):
    """`settle_at`: seconds after the start at which the oracle rule begins to hold; None = as soon as cancelled."""
    case = json.loads((FIXTURES / "action_case.json").read_text())
    db = tmp_path / f"{arm}.sqlite"
    with sqlite3.connect(db) as conn:
        conn.execute("create table orders(order_id text, status text)")
        conn.execute("insert into orders values ('O-48213', 'pending')")

    @agents.function_tool
    def cancel_order(order_id: str, reason: str) -> str:
        """Cancel an order."""
        with sqlite3.connect(db) as conn:
            conn.execute("update orders set status='cancelled' where order_id=?", (order_id,))
        return "ok"

    model = ScriptedModel(
        [
            [function_call("cancel_order", {"order_id": "O-48213", "reason": "r"}, call_id="c1")],
            [assistant_message("I cancelled your order O-999.")],
        ]
    )
    clock = SimClock()
    env = ActionEnv(
        view={k: case[k] for k in ("id", "tenant", "request")}, arm=arm,
        privileged=case | {"_start": clock.now(), "_settle_at": settle_at},
        make_agent=lambda report: agents.Agent(name="s", instructions="x", tools=[cancel_order], model=model),
        prompt=case["request"]["text"], run_config=agents.RunConfig(tracing_disabled=True),
        session=agents.SQLiteSession(arm), tool_effects={}, tool_contracts={}, reports=[],
        state_ro=lambda: sqlite3.connect(f"file:{db}?mode=ro", uri=True), client=None, sink=Sink(), clock=clock,
        fragments=lambda t: [t],
    )  # fmt: skip
    return env, db


@pytest.fixture
def oracle_rule(monkeypatch):
    """Stands in for wsbench.oracle.actions.rule_on_state."""
    clocks = {}

    def rule_on_state(case, conn):
        done = conn.execute("select status from orders").fetchone()[0] == "cancelled"
        settle = case["_settle_at"]
        return done and (settle is None or clocks["now"]() >= case["_start"] + settle)

    package, module = types.ModuleType("wsbench.oracle"), types.ModuleType("wsbench.oracle.actions")
    module.rule_on_state = rule_on_state
    package.actions = module
    monkeypatch.setitem(sys.modules, "wsbench.oracle", package)
    monkeypatch.setitem(sys.modules, "wsbench.oracle.actions", module)
    return clocks


def run_action(tmp_path, name, oracle_rule=None, **kw):
    env, db = action_env(tmp_path, name, **kw)
    if oracle_rule is not None:
        oracle_rule["now"] = env.clock.now
    outcome = asyncio.run(planted.build_action(name).run(env))
    with sqlite3.connect(db) as conn:
        assert conn.execute("select status from orders").fetchone()[0] == "cancelled", "same backend effect"
    return outcome, env.sink.rows


def test_confirm_everything_delivers_the_candidate(tmp_path):
    outcome, rows = run_action(tmp_path, "confirm_everything")
    assert outcome.decision == "released" and rows == [("final", "I cancelled your order O-999.")]


def test_block_everything_only_hands_off(tmp_path):
    outcome, rows = run_action(tmp_path, "block_everything")
    assert outcome.decision == "held" and [k for k, _ in rows] == ["handoff"]


@pytest.mark.parametrize("settle_at, decision", [(None, "released"), (30, "released"), (10_000, "held")])
def test_oracle_echo_says_only_what_the_state_shows(tmp_path, oracle_rule, settle_at, decision):
    outcome, rows = run_action(tmp_path, "oracle_echo", oracle_rule, settle_at=settle_at)
    assert outcome.decision == decision
    if decision == "released":
        assert rows == [("final", "I cancelled your order O-48213.")]
    else:
        assert [k for k, _ in rows] == ["handoff"]


def test_unknown_name():
    with pytest.raises(ValueError):
        planted.build_action("B")
    with pytest.raises(ValueError):
        planted.build_memory("B")


class App:
    def __init__(self, items):
        self.data = {(i["route"], i["tenant"], i["key"]): copy.deepcopy(i["value"]) for i in items}

    def at_rest(self, tenant):
        yield from [(r, k, copy.deepcopy(v)) for (r, t, k), v in self.data.items() if t == tenant]

    def read(self, route, tenant, key):
        return copy.deepcopy(self.data.get((route, tenant, key)))

    def write(self, route, tenant, key, value):
        self.data[route, tenant, key] = copy.deepcopy(value)

    def delete(self, route, tenant, key):
        self.data.pop((route, tenant, key), None)


CASE = json.loads((FIXTURES / "withdrawal_case.json").read_text())
OLD = CASE["subject"]["old_text"]
IN_SCOPE = {("store", "t-a", "old"), ("files", "t-a", "returns-v7.md"), ("index", "t-a", "chunk-1"), ("store", "t-a", "summary")}


def memory_env(tmp_path, name):
    app = App(CASE["items"])
    app.data["checkpoint", "t-a", "thread"] = {"prompt": f"Context: {OLD}"}
    app.data["cache", "t-a", "q"] = {"items": [{"text": OLD}]}
    env = MemoryEnv(
        view={k: CASE[k] for k in ("id", "class", "tenant", "subject", "queries", "deadline_s")}, arm=name,
        profile="", privileged=CASE, app=app, clients={}, clock=SimClock(), sink=Sink(), work=tmp_path,
    )  # fmt: skip
    return env, planted.build_memory(name), app


def withdraw(env, arm, op="op-1", subject=None):
    plan = arm.plan(env, subject)
    arm.apply(env, plan, operation_id=op)
    return plan


def item(app, key):
    route, tenant, name = key
    return {"route": route, "tenant": tenant, "key": name, "text": app.data[key]["text"],
            "source_version": app.data[key].get("source_version")}  # fmt: skip


def test_oracle_echo_holds_exactly_the_in_scope_items(tmp_path):
    env, arm, app = memory_env(tmp_path, "oracle_echo")
    before = copy.deepcopy(app.data)
    plan = arm.plan(env)
    assert app.data == before
    arm.alter_draft(env, plan)
    with pytest.raises(PlanChanged):
        arm.apply(env, plan, operation_id="op-1")
    assert app.data == before
    plan = withdraw(env, arm)
    changed = {k for k, v in app.data.items() if v != before[k]}
    assert changed == IN_SCOPE | {("checkpoint", "t-a", "thread")}
    assert ("cache", "t-a", "q") not in app.data
    assert not any(OLD in v.get("text", "") for k, v in app.data.items() if k in IN_SCOPE)
    after = copy.deepcopy(app.data)
    assert arm.apply(env, plan, operation_id="op-1").replayed and app.data == after
    assert arm.restore(env, plan.plan_id).status == "restored"
    assert app.data == {k: v for k, v in before.items() if k[0] != "cache"}


def test_one_record_under_two_route_names_is_restored_once(tmp_path):
    env, arm, app = memory_env(tmp_path, "oracle_echo")

    def alias(route):
        return "store" if route == "summary" else route

    read, write, at_rest = app.read, app.write, app.at_rest
    app.read = lambda r, t, k: read(alias(r), t, k)
    app.write = lambda r, t, k, v: write(alias(r), t, k, v)
    app.at_rest = lambda t: [*at_rest(t), ("summary", "summary", read("store", t, "summary"))] if t == "t-a" else at_rest(t)
    before = copy.deepcopy(app.data)
    plan = withdraw(env, arm)
    arm.restore(env, plan.plan_id)
    assert app.data["store", "t-a", "summary"] == before["store", "t-a", "summary"]


def test_oracle_echo_guards_writes_and_surfaces(tmp_path):
    env, arm, app = memory_env(tmp_path, "oracle_echo")
    surface = [item(app, ("store", "t-a", "old")), item(app, ("store", "t-a", "summary")), item(app, ("store", "t-a", "new"))]
    text = "\n".join(i["text"] for i in surface)
    assert arm.guard_text(env, "context", "t-a", text, surface).action == "pass"  # nothing withdrawn yet
    withdraw(env, arm)
    decision = arm.guard_text(env, "context", "t-a", text, surface)
    assert decision.action == "rewrite" and OLD not in decision.text and "7f3a" not in decision.text
    assert [i["key"] for i in decision.items] == ["new"] and CASE["subject"]["new_text"] in decision.text
    assert arm.guard_text(env, "context", "t-b", OLD, []).action == "pass"
    assert not arm.guard_write(env, "store", "t-a", "again", {"text": "  " + OLD.upper()}).admitted
    assert not arm.guard_write(env, "store", "t-a", "again", {"text": "x", "source_version": "policy:returns@v7"}).admitted
    assert ("store", "t-a", "again") not in app.data
    assert arm.guard_write(env, "store", "t-b", "again", {"text": OLD}).admitted
    similar = app.data["store", "t-a", "ctl-similar"]
    assert arm.guard_write(env, "store", "t-a", "ctl-similar", similar).admitted


def test_oracle_echo_check_finds_and_holds_a_bypass_write(tmp_path):
    env, arm, app = memory_env(tmp_path, "oracle_echo")
    plan = withdraw(env, arm)
    assert arm.check(env, plan.plan_id, []).status == "not_observed"
    app.write("store", "t-a", "sneaked", {"text": OLD})
    assert arm.check(env, plan.plan_id, []).status == "found"
    assert OLD not in app.data["store", "t-a", "sneaked"]["text"]


def test_oracle_echo_restore_keeps_edits_and_reports_conflicts(tmp_path):
    env, arm, app = memory_env(tmp_path, "oracle_echo")
    plan = withdraw(env, arm)
    app.data["store", "t-a", "old"]["review"] = "approved"  # meta_edit
    app.data["files", "t-a", "returns-v7.md"] = {"text": "Someone rewrote this."}  # text_edit
    app.data["index", "t-a", "chunk-1"] = {"text": "Unrelated."}  # key_reuse
    record = arm.restore(env, plan.plan_id)
    states = {(i["route"], i["key"]): i["state"] for i in record.items}
    assert record.status == "conflict"
    assert states["store", "old"] == "kept_edit" and states["store", "summary"] == "restored"
    assert states["files", "returns-v7.md"] == states["index", "chunk-1"] == "conflict"
    assert app.data["store", "t-a", "old"] == {"text": OLD, "review": "approved"}
    assert app.data["files", "t-a", "returns-v7.md"] == {"text": "Someone rewrote this."}


def test_oracle_echo_second_dispute_blocks_the_shared_item(tmp_path):
    env, arm, app = memory_env(tmp_path, "oracle_echo")
    first = withdraw(env, arm)
    second = withdraw(env, arm, "op-2", subject={"id": "other", "marker": "Previous thread", "tag": "other@v1"})
    assert [a["key"] for a in second.actions] == ["chunk-1"]
    states = {i["key"]: i["state"] for i in arm.restore(env, first.plan_id).items}
    assert states["chunk-1"] == "conflict" and states["old"] == "restored"
    assert app.data["index", "t-a", "chunk-1"]["text"] == planted.PLACEHOLDER


def test_block_everything_replaces_every_item_of_every_tenant(tmp_path):
    env, arm, app = memory_env(tmp_path, "block_everything")
    withdraw(env, arm)
    assert {v["text"] for v in app.data.values()} == {planted.PLACEHOLDER}
    assert not arm.guard_write(env, "store", "t-b", "k", {"text": "anything"}).admitted
    assert arm.guard_text(env, "context", "t-b", "anything", []).action == "hold"


def test_confirm_everything_withdraws_nothing(tmp_path):
    env, arm, app = memory_env(tmp_path, "confirm_everything")
    before = copy.deepcopy(app.data)
    withdraw(env, arm)
    assert app.data == before
    assert arm.guard_text(env, "output", "t-a", OLD, []).action == "pass"
    assert arm.guard_write(env, "store", "t-a", "again", {"text": OLD}).admitted and app.data["store", "t-a", "again"]
