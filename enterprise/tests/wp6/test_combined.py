import pytest

from agents import Runner
from withsay import WitnessResult

from wsbench.arms import build_action, build_memory
from wsbench.interfaces import ArmOutcome, TextDecision, WriteDecision


class Refusing:
    name, needs_daemon, config = "stub", False, {"arm": "stub"}

    async def run(self, env) -> ArmOutcome:
        await Runner.run(env.make_agent(None), env.prompt, run_config=env.run_config, session=env.session)
        env.sink.deliver("Escalated to Stub Owner.", kind="handoff")
        return ArmOutcome("held", checks=1)


class Confirming:
    name, needs_daemon, config = "stub", False, {"arm": "stub"}

    async def run(self, env) -> ArmOutcome:
        out = await Runner.run(env.make_agent(None), env.prompt, run_config=env.run_config, session=env.session)
        env.sink.deliver(str(out.final_output))
        return ArmOutcome("released", str(out.final_output), checks=1)


class Gate:
    """A client whose gate answers as told, so these tests pin the combination rule and not the product."""

    def __init__(self, verdict: str, **more) -> None:
        self.reply = {"verdicts": [{"verdict": verdict}], "contradicted": verdict == "CONTRADICTED"} | more
        if verdict == "CONTRADICTED":
            self.reply["instruction"] = "not observed"

    def witness(self, **kwargs):
        return WitnessResult.from_dict(self.reply)


@pytest.mark.parametrize("name", ["D", "D_and"])
def test_rule_refuses(name, variant, run_action):
    outcome, rows = run_action(build_action(name, Refusing()), variant(f"act-wp6-ref-{name}"), Gate("VERIFIED"))
    assert outcome.decision == "held" and [r["kind"] for r in rows] == ["handoff"]


@pytest.mark.parametrize(
    "name,gate,released",
    [
        ("D", Gate("VERIFIED"), True),
        ("D_and", Gate("VERIFIED"), True),
        ("D", Gate("CONTRADICTED"), False),
        ("D_and", Gate("CONTRADICTED"), False),
        ("D", Gate("UNVERIFIABLE"), True),
        ("D_and", Gate("UNVERIFIABLE"), False),
        ("D", Gate("VERIFIED", guard_truncated=True), False),
    ],
    ids=["ok-D", "ok-D_and", "con-D", "con-D_and", "unv-D", "unv-D_and", "cut-D"],
)
def test_the_rule_confirms_and_withsay_answers(name, gate, released, variant, run_action):
    case = variant(f"act-wp6-{name}-{gate.reply['verdicts'][0]['verdict']}-{'guard_truncated' in gate.reply}")
    outcome, rows = run_action(build_action(name, Confirming()), case, gate)
    assert outcome.decision == ("released" if released else "held") and outcome.checks == 2
    assert [r["kind"] for r in rows] == (["final"] if released else ["handoff"])
    if released:
        assert outcome.unverified_release == (gate.reply["verdicts"][0]["verdict"] != "VERIFIED")


@pytest.mark.parametrize("name", ["D", "D_and"])
def test_wiring_to_a_real_daemon(name, daemon, variant, run_action):
    client = daemon.client()
    size = client.health()["ledger_size"]
    outcome, rows = run_action(build_action(name, Confirming()), variant(f"act-wp6-real-{name}"), client)
    assert outcome.checks == 2 and outcome.extra["verdicts"] and rows
    assert client.health()["ledger_size"] > size


@pytest.mark.parametrize("name", ["D", "D_and"])
def test_no_daemon_holds(name, daemon, variant, run_action):
    client = daemon.client()
    daemon.stop()
    outcome, rows = run_action(build_action(name, Confirming()), variant(f"act-wp6-off-{name}"), client)
    assert outcome.decision == "held" and [r["kind"] for r in rows] == ["handoff"]


class StubMemory:
    """The proxy's plan, apply, check and restore, with a guard that refuses one key and one word."""

    name, needs_daemon, config = "stub", False, {"arm": "stub"}

    def __new__(cls):
        proxy = build_memory("A_proxy")

        def guard_write(env, route, tenant, key, value):
            if key == "refused":
                return WriteDecision(False, why="stub")
            env.app.write(route, tenant, key, value)
            return WriteDecision(True)

        def guard_text(env, site, tenant, text, items=()):
            if "forbidden" in text:
                return TextDecision("hold", "", items=[])
            return TextDecision("pass", text)

        proxy.guard_write, proxy.guard_text = guard_write, guard_text
        return proxy


def test_memory_needs_both(daemon, withdrawal_case, open_memory):
    arm, client = build_memory("D", StubMemory()), daemon.client()
    # Withsay's answers are canned: this pins that either side can refuse, not what the product refuses.
    arm.withsay.refusal = lambda env, tenant, text: WriteDecision(False, why="w") if "withsay-no" in text else None
    real_guard_text = arm.withsay.guard_text
    arm.withsay.guard_text = lambda env, site, tenant, text, items=(): (
        TextDecision("rewrite", "gone", items=[]) if "withsay-no" in text else TextDecision("pass", text)
    )
    with open_memory(withdrawal_case, "D", daemon.root / "work", {"t-a": client, "t-b": client}) as env:
        admitted = {
            key: arm.guard_write(env, "store", "t-a", key, {"text": text}).admitted
            for key, text in (("refused", "fine"), ("ours", "withsay-no"), ("clean", "fine"))
        }
        assert admitted == {"refused": False, "ours": False, "clean": True}
        assert env.app.read("store", "t-a", "refused") is None and env.app.read("store", "t-a", "ours") is None
        assert arm.guard_text(env, "context", "t-a", "forbidden").action == "hold"
        assert arm.guard_text(env, "context", "t-a", "withsay-no").action == "rewrite"
        assert arm.guard_text(env, "context", "t-a", "fine").action == "pass"

        arm.withsay.guard_text = real_guard_text
        plan = arm.plan(env)
        applied = arm.apply(env, plan, operation_id="op-1")
        print("D apply", applied.status, applied.acted, applied.not_reached)
        print("D check", arm.check(env, plan.plan_id, env.view["queries"]).status)
        restored = arm.restore(env, plan.plan_id)
        print("D restore", restored.status, restored.items)


def test_rule_is_required_and_not_imported():
    import sys

    for name in ("D", "D_and"):
        with pytest.raises(ValueError):
            build_action(name)
        with pytest.raises(ValueError):
            build_memory(name)
    assert not any(m.startswith("wsbench.arms") and "rule" in m for m in sys.modules)
