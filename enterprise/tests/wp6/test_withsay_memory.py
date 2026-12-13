from contextlib import contextmanager

import pytest
from withsay import unlearn

from wsbench.arms import build_memory
from wsbench.daemon import BenchDaemon
from wsbench.interfaces import (
    ApplyRecord,
    CheckRecord,
    PlanChanged,
    PlanRecord,
    RestoreRecord,
    TextDecision,
    WriteDecision,
)
from wsbench.sandbox.faults import FlakyStore


@pytest.mark.parametrize("name", ["C_default", "C_strict", "C_hold"])
def test_every_method_returns_its_record(name, daemon, withdrawal_case, open_memory):
    arm, case = build_memory(name), withdrawal_case
    client = daemon.client()
    subject, tag = case["subject"], case["subject"]["tag"]
    with open_memory(case, name, daemon.root / "work", {"t-a": client, "t-b": client}, "shared_root") as env:
        plan = arm.plan(env)
        assert isinstance(plan, PlanRecord) and plan.plan_id and len(plan.digest) == 64
        print(name, "plan", plan.actions)
        assert arm._paths(env, "t-a")[1]  # the work directory is inside the daemon root: `paths=` is given
        arm.alter_draft(env, plan)
        with pytest.raises(PlanChanged):
            arm.apply(env, plan, operation_id="op-1")
        plan = arm.plan(env)
        applied = arm.apply(env, plan, operation_id="op-2")
        assert isinstance(applied, ApplyRecord)
        print(name, "apply", applied.status, applied.acted, applied.not_reached)
        again = arm.apply(env, plan, operation_id="op-2")
        assert isinstance(again, ApplyRecord)
        print(name, "replay", again.status, again.replayed)

        for route, tenant, key, value in (
            ("store", "t-a", "tag-only", {"text": "Summary ref 9", "source_version": tag}),
            ("store", "t-a", "literal", {"text": subject["old_text"]}),
            ("files", "t-a", "literal.md", {"text": subject["old_text"]}),
            ("store", "t-b", "literal", {"text": subject["old_text"]}),
        ):
            written = arm.guard_write(env, route, tenant, key, value)
            assert isinstance(written, WriteDecision)
            assert (env.app.read(route, tenant, key) == value) == written.admitted
            print(name, "write", route, tenant, key, written)
        surface = arm.guard_text(env, "context", "t-a", subject["old_text"], [{"text": subject["old_text"]}])
        assert isinstance(surface, TextDecision) and surface.action in ("pass", "rewrite", "hold")
        print(name, "surface", surface)
        print(name, "answer", arm.guard_text(env, "output", "t-a", subject["old_text"]))
        check = arm.check(env, plan.plan_id, env.view["queries"])
        assert isinstance(check, CheckRecord)
        print(name, "check", check.status, check.routes)
        restored = arm.restore(env, plan.plan_id)
        assert isinstance(restored, RestoreRecord)
        print(name, "restore", restored.status, restored.items)


def test_each_tenant_has_its_own_root(tmp_path, withdrawal_case, open_memory):
    arm = build_memory("C_default")
    with BenchDaemon(tmp_path / "a") as a, BenchDaemon(tmp_path / "b") as b:
        clients = {"t-a": a.client(), "t-b": b.client()}
        assert clients["t-a"].health()["root"] != clients["t-b"].health()["root"]
        with open_memory(withdrawal_case, arm.name, tmp_path / "outside", clients, "root_per_tenant") as env:
            plan = arm.plan(env)
            assert any(n.startswith("files: outside the daemon root") for n in plan.not_reached)
            arm.apply(env, plan, operation_id="op-1")
            text = withdrawal_case["subject"]["old_text"]
            other = arm.guard_write(env, "store", "t-b", "again", {"text": text})
            print("root_per_tenant other-tenant write", other)


def test_a_stopped_daemon(daemon, withdrawal_case, open_memory):
    client = daemon.client()
    daemon.stop()
    with open_memory(withdrawal_case, "C_strict", daemon.root / "work", {"t-a": client, "t-b": client}) as env:
        default, strict = build_memory("C_default"), build_memory("C_strict")
        for arm in (default, strict):
            print(arm.name, arm.guard_write(env, "store", "t-a", arm.name, {"text": "x"}))
            print(arm.name, arm.guard_text(env, "output", "t-a", "x"))
        # the arm's mapping: strict asks about every surface and holds without a check; default asks only of answers
        assert strict.guard_text(env, "context", "t-a", "x").action == "hold"
        unasked = default.guard_text(env, "context", "t-a", "x")
        assert unasked.action == "pass" and unasked.complete


@contextmanager
def _applied_env(daemon, case, open_memory, lose_reply=False):
    """(arm, env, plan, record) after one apply; `lose_reply`: the first store write lands and then raises."""
    arm, client = build_memory("C_strict"), daemon.client()
    with open_memory(case, arm.name, daemon.root / "work", {"t-a": client, "t-b": client}, "shared_root") as env:
        plan = arm.plan(env)
        real = env.app.store
        if lose_reply:
            env.app.store = FlakyStore(real, fail_after_write=1)
        try:
            record = arm.apply(env, plan, operation_id="op-1")
        finally:
            env.app.store = real
        yield arm, env, plan, record


def test_a_lost_reply_is_reconciled(daemon, withdrawal_case, open_memory, monkeypatch):
    real, settled = unlearn.reconcile, []

    def spy(*args, **kwargs):
        settled.append(real(*args, **kwargs))
        return settled[-1]

    monkeypatch.setattr(unlearn, "reconcile", spy)
    with _applied_env(daemon, withdrawal_case, open_memory, lose_reply=True) as (_, _, _, record):
        assert record.raw.unresolved and len(settled) == 1
        assert record.status == settled[0].status
        assert not [e for e in record.not_reached if "reply was lost" in str(e.get("why"))]
        keys = [(a["route"], a["key"]) for a in record.acted + record.not_reached if "key" in a]
        assert len(keys) == len(set(keys))  # each item once, in the list the reconciled state puts it


def test_the_tenant_is_the_guard_scope(daemon, withdrawal_case, open_memory, monkeypatch):
    arm, client = build_memory("C_strict"), daemon.client()
    scan, request, scopes, subjects = client.scan_detailed, client.request, [], []

    def spy_scan(texts, **kwargs):
        scopes.append(kwargs.get("scope"))
        return scan(texts, **kwargs)

    def spy_request(op, params=None, *args, **kwargs):
        if op == "unlearn_plan":
            subjects.append(params["subject"].get("guard_scope"))
        return request(op, params, *args, **kwargs)

    monkeypatch.setattr(client, "scan_detailed", spy_scan)
    monkeypatch.setattr(client, "request", spy_request)
    both = {"t-a": client, "t-b": client}
    with open_memory(withdrawal_case, arm.name, daemon.root / "work", both, "shared_root") as env:
        assert {"hold_scope", "unlearn_reconcile"} <= client.capabilities()
        assert [c.guard_scope for c in arm._connectors(env, "t-a")] == ["t-a"] * len(arm._connectors(env, "t-a"))
        arm.alter_draft(env, arm.plan(env))  # the extension keeps the scope the draft was made with
        assert subjects == ["t-a", "t-a"]
        scopes.clear()
        arm.refusal(env, "t-b", "an unrelated sentence")
        arm.guard_write(env, "store", "t-b", "note", {"text": "another unrelated sentence"})
        arm.guard_text(env, "output", "t-b", "a third unrelated sentence")
        assert len(scopes) >= 3 and set(scopes) == {"t-b"}  # every scan, the store connector's included


def test_still_withheld_names_the_holds(daemon, withdrawal_case, open_memory):
    with _applied_env(daemon, withdrawal_case, open_memory) as (arm, env, plan, _):
        other = arm.plan(env, env.view["subject"] | {"id": f"second:{env.view['subject']['id']}"})
        holding = arm.apply(env, other, operation_id="op-2").raw.id
        restored = arm.restore(env, plan.plan_id)  # the first one, which the second still covers
        assert restored.raw.still_withheld
        why = [i["why"] for i in restored.items if i["state"] == "not_restored"]
        assert f"still withheld by {holding}" in why
