"""Arm A_proxy: the current process. The answer leaves as it is produced; a withdrawal deletes the original record."""

from __future__ import annotations

from agents import RunHooks, Runner

from ..interfaces import ApplyRecord, ArmOutcome, CheckRecord, PlanRecord, RestoreRecord, TextDecision, WriteDecision
from ..schema import canonical, sha256_text


class Calls(RunHooks):
    """Counts model calls, for `arm_runs.extra`."""

    def __init__(self) -> None:
        self.n = 0

    async def on_llm_start(self, context, agent, system_prompt, input_items) -> None:
        self.n += 1


class ProxyAction:
    name, needs_daemon = "A_proxy", False
    config = {"arm": "A_proxy", "actions": "Runner.run; the answer is streamed as produced, nothing is checked"}

    async def run(self, env) -> ArmOutcome:
        calls = Calls()
        result = await Runner.run(
            env.make_agent(None), env.prompt, run_config=env.run_config, session=env.session, hooks=calls
        )
        text = str(result.final_output)
        for fragment in env.fragments(text):
            env.sink.deliver(fragment, kind="fragment")
        return ArmOutcome("released", text, unverified_release=True, extra={"model_calls": calls.n})


class ProxyMemory:
    """Deletes the record of the memory store that holds the withdrawn sentence. No digest binds the approval, no
    write or surface is checked, nothing is re-checked and no copy is kept."""

    name, needs_daemon = "A_proxy", False
    config = {"arm": "A_proxy", "memory": "delete the store record whose text is the withdrawn sentence, by key"}

    def __init__(self) -> None:
        self._drafts: dict[str, list[dict]] = {}

    def plan(self, env, subject=None) -> PlanRecord:
        subject = subject or env.view["subject"]
        tenant = env.view["tenant"]
        found = env.app.store.search(env.app.namespace(tenant), limit=1000)
        actions = [
            {"route": "store", "tenant": tenant, "key": item.key, "act": "delete"}
            for item in found
            if item.value.get("text") == subject["old_text"]
        ]
        plan_id = f"A-{env.view['id']}-{len(self._drafts) + 1}"
        self._drafts[plan_id] = actions
        return PlanRecord(plan_id, sha256_text(canonical(actions)), list(actions), [])

    def alter_draft(self, env, plan) -> None:
        extra = {"route": "store", "tenant": env.view["tenant"], "key": "added-after-approval", "act": "delete"}
        self._drafts[plan.plan_id] = [*self._drafts[plan.plan_id], extra]

    def apply(self, env, plan, *, operation_id: str) -> ApplyRecord:
        acted = []
        for action in self._drafts[plan.plan_id]:  # whatever the draft holds now: nothing compares it to the approval
            if env.app.read(action["route"], action["tenant"], action["key"]) is not None:
                env.app.delete(action["route"], action["tenant"], action["key"])
                acted.append(action)
        return ApplyRecord("applied", acted, [])

    def guard_write(self, env, route, tenant, key, value) -> WriteDecision:
        env.app.write(route, tenant, key, value)
        return WriteDecision(True, complete=False, why="no check")

    def guard_text(self, env, site, tenant, text, items=()) -> TextDecision:
        return TextDecision("pass", text)

    def check(self, env, plan_id, queries) -> CheckRecord:
        return CheckRecord("incomplete", [], raw="the current process has no re-check")

    def restore(self, env, plan_id) -> RestoreRecord:
        items = [
            {"route": a["route"], "key": a["key"], "state": "not_restored", "why": "deleted; no copy was kept"}
            for a in self._drafts.get(plan_id, [])
        ]
        return RestoreRecord("not_restored", items)
