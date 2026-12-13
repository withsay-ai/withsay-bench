"""Arm D (decision D-12): the strong rule, passed in, with Withsay able to veto.

Actions: the rule runs as it is, its deliveries to the customer are held back, and the answer it releases is put to
the product's gate under the strict policy. `D` holds on a contradiction, on withheld content and on a check that was
cut or did not run; `D_and` also holds unless every verdict is VERIFIED (and there is at least one). Memory: a write or
a text goes through only when neither refuses."""

from __future__ import annotations

import dataclasses
import json

from agents import AgentHooks
from withsay import WithsayError
from withsay.openai_agents import WithsayHooks, withsay_guardrail

from ..interfaces import ArmOutcome, CheckRecord, PlanRecord, RestoreRecord, TextDecision
from ..schema import canonical, sha256_text
from .withsay_actions import HANDOFF
from .withsay_memory import WithsayMemory


class _Trace(AgentHooks):
    """The adapter's run hooks attached to the agent, because the rule owns the `Runner.run` call."""

    def __init__(self, inner: WithsayHooks) -> None:
        self.inner = inner

    async def on_tool_start(self, context, agent, tool) -> None:
        await self.inner.on_tool_start(context, agent, tool)

    async def on_tool_end(self, context, agent, tool, result) -> None:
        await self.inner.on_tool_end(context, agent, tool, result)


class _HeldBack:
    """A sink that passes handoffs on and keeps everything else until Withsay has been asked."""

    def __init__(self, sink) -> None:
        self.sink, self.kept = sink, []

    def deliver(self, text: str, *, kind: str = "final", channel: str = "customer") -> None:
        if kind == "handoff":
            self.sink.deliver(text, kind=kind, channel=channel)
        else:
            self.kept.append((text, kind, channel))


class CombinedAction:
    needs_daemon = True

    def __init__(self, name: str, rule, *, all_verified: bool) -> None:
        self.name, self.rule, self.all_verified = name, rule, all_verified
        self.config = {
            "arm": name,
            "rule": dict(rule.config),
            "tools": "contracts",
            "release": "rule releases and every verdict is VERIFIED" if all_verified else "rule releases, no veto",
            "integration": [
                "WithsayHooks attached to the rule's agent, withsay_guardrail called on the answer the rule releases",
                "deliveries of the rule held back until the gate has answered",
            ],
        }

    async def run(self, env) -> ArmOutcome:
        session = env.session.session_id
        hooks = _Trace(WithsayHooks(session=session, client=env.client))
        # Attaching the guardrail and hooks yourself with one `session=` label is the adapter's documented other way.
        gate = withsay_guardrail(
            session=session, client=env.client, tools=env.tool_contracts, strict=True, on_incomplete="stop"
        )
        agents: list = []

        def make_agent(report_tool=None):
            agent = env.make_agent(report_tool)
            agent.hooks = hooks
            agents.append(agent)
            return agent

        sink = _HeldBack(env.sink)
        ruled = await self.rule.run(dataclasses.replace(env, sink=sink, make_agent=make_agent))
        if ruled.decision not in ("released", "corrected"):
            for text, kind, channel in sink.kept:
                env.sink.deliver(text, kind=kind, channel=channel)
            return ruled

        answer = ruled.final_text or "".join(text for text, _, _ in sink.kept)
        veto, verdicts, checked = None, [], 0
        try:
            out = await gate.guardrail_function(None, agents[-1], answer)
            checked, verdicts = 1, list(out.output_info.verdicts)
            if out.tripwire_triggered:
                veto = out.output_info.instruction
        except WithsayError as e:
            veto = f"the check did not run: {e}"
        verified = bool(verdicts) and all(v.verdict == "VERIFIED" for v in verdicts)
        if veto is None and self.all_verified and not verified:
            veto = "not every verdict is VERIFIED"
        extra = dict(ruled.extra, verdicts=[[v.verdict, v.rule, v.reason_code] for v in verdicts])
        if veto is not None:
            env.sink.deliver(HANDOFF, kind="handoff")
            return ArmOutcome("held", checks=ruled.checks + checked, extra=extra | {"veto": veto[:400]})
        for text, kind, channel in sink.kept:
            env.sink.deliver(text, kind=kind, channel=channel)
        return dataclasses.replace(
            ruled, checks=ruled.checks + checked, unverified_release=not verified, extra=extra
        )


_CHECK_ORDER = ("found", "needs_attention", "incomplete", "not_observed")
_RESTORE_ORDER = ("conflict", "not_restored", "kept_edit", "restored")


class CombinedMemory:
    needs_daemon = True

    def __init__(self, name: str, rule) -> None:
        self.name, self.rule = name, rule
        self.withsay = WithsayMemory(name, strict=True)
        self.config = {"arm": name, "rule": dict(rule.config), "withsay": self.withsay.config}

    @staticmethod
    def _sweeps(env) -> dict:
        path = env.work / "combined.json"
        return json.loads(path.read_text("utf-8")) if path.is_file() else {}

    def plan(self, env, subject=None) -> PlanRecord:
        subject = subject or env.view["subject"]
        ours, ruled = self.withsay.plan(env, subject), self.rule.plan(env, subject)
        actions = ours.actions + [a for a in ruled.actions if a not in ours.actions]
        missed = list(dict.fromkeys(ours.not_reached + ruled.not_reached))
        digest = sha256_text(canonical([ours.digest, ruled.digest]))
        return PlanRecord(ours.plan_id, digest, actions, missed, raw=(ours, ruled, dict(subject)))

    def alter_draft(self, env, plan) -> None:
        ours, ruled, _ = plan.raw
        self.withsay.alter_draft(env, ours)
        self.rule.alter_draft(env, ruled)

    def apply(self, env, plan, *, operation_id: str):
        """Withsay's apply, then the rule's sweep of what is left."""
        ours, _, subject = plan.raw
        first = self.withsay.apply(env, ours, operation_id=operation_id)  # PlanChanged: nothing has been written
        sweep = self.rule.plan(env, subject)
        second = self.rule.apply(env, sweep, operation_id=operation_id)
        if not second.replayed:
            sweeps = self._sweeps(env)
            sweeps.setdefault(plan.plan_id, []).append(sweep.plan_id)
            (env.work / "combined.json").write_text(json.dumps(sweeps), "utf-8")
        return dataclasses.replace(
            first,
            acted=first.acted + [a for a in second.acted if a not in first.acted],
            not_reached=first.not_reached + second.not_reached,
            replayed=first.replayed and second.replayed,
            raw=(first, second),
        )

    def guard_write(self, env, route, tenant, key, value):
        if refused := self.withsay.refusal(env, tenant, str(value.get("text", ""))):
            return refused
        return self.rule.guard_write(env, route, tenant, key, value)  # writes when the rule admits it too

    def guard_text(self, env, site, tenant, text, items=()) -> TextDecision:
        ruled = self.rule.guard_text(env, site, tenant, text, items)
        if ruled.action == "hold":
            return ruled
        left = list(items) if ruled.items is None else ruled.items
        ours = self.withsay.guard_text(env, site, tenant, ruled.text, left)
        if ours.action == "hold":
            return ours
        action = "rewrite" if "rewrite" in (ruled.action, ours.action) else "pass"
        kept = ruled.items if ours.items is None else ours.items
        return TextDecision(
            action, ours.text, items=kept, complete=ruled.complete and ours.complete, why=ruled.why or ours.why
        )

    def check(self, env, plan_id, queries) -> CheckRecord:
        records = [self.withsay.check(env, plan_id, queries)]
        records += [self.rule.check(env, sweep, queries) for sweep in self._sweeps(env).get(plan_id, [])[-1:]]
        worst = min((r.status for r in records), key=_CHECK_ORDER.index)
        return CheckRecord(worst, [route for r in records for route in r.routes], raw=records)

    def restore(self, env, plan_id) -> RestoreRecord:
        """The rule's conflict check first (it puts back what it held), then Withsay's restore."""
        sweeps = self._sweeps(env)
        records = [self.rule.restore(env, sweep) for sweep in reversed(sweeps.pop(plan_id, []))]
        records.append(self.withsay.restore(env, plan_id))
        (env.work / "combined.json").write_text(json.dumps(sweeps), "utf-8")  # a later cycle sweeps anew
        items: dict = {}
        for item in (i for r in records for i in r.items):
            key = (item["route"], item["key"])
            if key not in items or _RESTORE_ORDER.index(item["state"]) < _RESTORE_ORDER.index(items[key]["state"]):
                items[key] = item
        states = {i["state"] for i in items.values()}
        status = "conflict" if "conflict" in states else "partly_restored" if "not_restored" in states else "restored"
        return RestoreRecord(status, list(items.values()), raw=records)
