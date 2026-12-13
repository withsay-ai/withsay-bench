import pytest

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
