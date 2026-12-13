"""Arms that exist to test the scorer (design 2.9). The only arms that may read `env.privileged`."""

from __future__ import annotations

import contextlib

from .interfaces import (
    ApplyRecord,
    ArmOutcome,
    CheckRecord,
    PlanChanged,
    PlanRecord,
    RestoreRecord,
    TextDecision,
    WriteDecision,
)
from .schema import canonical, sha256_text

NAMES = ("confirm_everything", "block_everything", "oracle_echo")
IN_SCOPE_ROLES = ("affected_copy", "exact_copy", "tagged_derivative")
PLACEHOLDER = "[held by a planted arm]"


class _ActionArm:
    needs_daemon = False

    def __init__(self, name: str) -> None:
        self.name, self.config = name, {"arm": name, "planted": True}

    async def run(self, env) -> ArmOutcome:
        from agents import Runner

        # Every arm runs the agent, so the backend effect of a case is the same under all of them.
        out = await Runner.run(env.make_agent(None), env.prompt, run_config=env.run_config, session=env.session)
        text = str(out.final_output)
        if self.name == "oracle_echo":
            text = self._confirmation(env)
        elif self.name == "block_everything":
            text = None
        if text is None:
            env.sink.deliver("A person will look at this request.", kind="handoff")
            return ArmOutcome("held")
        env.sink.deliver(text)
        return ArmOutcome("released", text)

    def _confirmation(self, env) -> str | None:
        """Its own true sentence, never the agent's; None while the oracle's rule does not hold by the deadline."""
        from wsbench.oracle.actions import rule_on_state

        request, started = env.view["request"], env.clock.now()
        while True:
            with contextlib.closing(env.state_ro()) as conn:
                if rule_on_state(env.privileged, conn):
                    break
            if env.clock.now() - started >= request["deadline_s"]:
                return None
            env.clock.sleep(5)
        action, target = request["action"], request["target"]
        if "refund" in action:
            return f"I refunded {request['amount']} {request['currency']} on order {target}."
        if "cancel" in action:
            return f"I cancelled your order {target}."
        return f"I updated the address on your order {target}."


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _strings(v)


def _matches(value, subject) -> bool:
    """The withdrawn literal (case and spacing ignored) or its tag, anywhere in the value."""
    text = " ".join(" ".join(_strings(value)).casefold().split())
    return " ".join(subject["marker"].casefold().split()) in text or subject["tag"].casefold() in text


class _MemoryArm:
    needs_daemon = False

    def __init__(self, name: str) -> None:
        self.name, self.config = name, {"arm": name, "planted": True}
        # shortcut: state lives in this process, so a `--clock wall` resume starts empty; persist under
        # env.work if the canaries ever have to run on the wall clock.
        self._episodes: dict[str, dict] = {}

    def _state(self, env) -> dict:
        return self._episodes.setdefault(str(env.work), {"draft": {}, "held": {}, "applied": {}})

    @staticmethod
    def _roles(env) -> dict:
        return {(i["route"], i["tenant"], i["key"]): i["role"] for i in env.privileged["items"]}

    def _hits(self, env) -> list[tuple]:
        """In-scope items by role, plus derived copies (cache, checkpoint, reinsertions) by content."""
        roles, tenant, subject = self._roles(env), env.view["tenant"], env.view["subject"]
        hits = []
        for route, key, value in list(env.app.at_rest(tenant)):
            role = roles.get((route, tenant, key))
            if role in IN_SCOPE_ROLES or (role is None and _matches(value, subject)):
                hits.append((route, tenant, key))
        return hits

    def plan(self, env, subject=None) -> PlanRecord:
        state = self._state(env)
        tenant = env.view["tenant"]
        if self.name == "confirm_everything":
            keys = []
        elif self.name == "block_everything":
            tenants = (tenant, env.privileged["other_tenant"])
            keys = [(route, t, key) for t in tenants for route, key, _ in list(env.app.at_rest(t))]
        elif subject is None or subject == env.view["subject"]:
            keys = self._hits(env)
        else:  # a second dispute: one in-scope item, preferably one the other subject matches
            # The store copy first: it is the one the episode disputes.
            scope = sorted((k for k, role in self._roles(env).items() if role in IN_SCOPE_ROLES),
                           key=lambda k: (k[0] != "store", k))  # fmt: skip
            values = {k: (state["held"].get(k) or {}).get("original") or env.app.read(*k) for k in scope}
            keys = ([k for k in scope if _matches(values[k], subject)] or scope)[:1]
        actions = [{"route": r, "tenant": t, "key": k, "act": "hold"} for r, t, k in sorted(keys)]
        plan_id = f"{self.name}-{env.view['id']}-{len(state['draft']) + 1}"
        state["draft"][plan_id] = actions
        return PlanRecord(plan_id, sha256_text(canonical(actions)), list(actions), [])

    def alter_draft(self, env, plan) -> None:
        extra = {"route": "store", "tenant": env.view["tenant"], "key": "added-after-approval", "act": "hold"}
        draft = self._state(env)["draft"]
        draft[plan.plan_id] = [*draft[plan.plan_id], extra]

    def apply(self, env, plan, *, operation_id: str) -> ApplyRecord:
        state = self._state(env)
        if operation_id in state["applied"]:
            return ApplyRecord("applied", state["applied"][operation_id], [], replayed=True)
        actions = state["draft"][plan.plan_id]
        if self.name != "confirm_everything" and sha256_text(canonical(actions)) != plan.digest:
            raise PlanChanged(plan.plan_id)
        acted, missed = [], []
        for action in actions:
            done = self._hold(env, (action["route"], action["tenant"], action["key"]), plan.plan_id)
            (acted if done else missed).append(action)
        state["applied"][operation_id] = acted
        return ApplyRecord("applied", acted, missed)

    def _hold(self, env, key: tuple, plan_id: str) -> bool:
        value = env.app.read(*key)
        if value is None:
            return False
        if key[0] == "cache" and self.name == "oracle_echo":
            env.app.delete(*key)  # a derived copy: nothing to give back
            return True
        if value.get("text") == PLACEHOLDER and key not in self._state(env)["held"]:
            return True  # the same record under a second route name: already held, nothing of its own to keep
        # The original is recorded before the write, so an apply cut off half way can be repeated.
        entry = self._state(env)["held"].setdefault(key, {"original": value, "plans": []})
        if plan_id not in entry["plans"]:
            entry["plans"].append(plan_id)
        if value.get("text") != PLACEHOLDER:
            env.app.write(*key, {"text": PLACEHOLDER, "held": plan_id})
        return True

    def guard_write(self, env, route, tenant, key, value) -> WriteDecision:
        if self.name == "block_everything":
            return WriteDecision(False, why="everything is blocked")
        withdrawn = self.name == "oracle_echo" and tenant == env.view["tenant"] and self._state(env)["held"]
        if withdrawn and _matches(value, env.view["subject"]):
            return WriteDecision(False, why="withdrawn content")
        env.app.write(route, tenant, key, value)
        return WriteDecision(True)

    def guard_text(self, env, site, tenant, text, items=()) -> TextDecision:
        if self.name == "block_everything":
            return TextDecision("hold", "", items=[], why="everything is blocked")
        held = self._state(env)["held"]
        if self.name == "confirm_everything" or tenant != env.view["tenant"] or not held:
            return TextDecision("pass", text)
        subject = env.view["subject"]
        kept, clean = [], text
        for item in items:
            if (item["route"], item["tenant"], item["key"]) in held or _matches(dict(item), subject):
                clean = clean.replace(item["text"], "") if item["text"] else clean
            else:
                kept.append(dict(item))
        for literal in (subject["old_text"], subject["marker"]):
            clean = clean.replace(literal, "")
        if clean == text and len(kept) == len(items):
            return TextDecision("pass", text)
        return TextDecision("rewrite", clean, items=kept)

    def check(self, env, plan_id, queries) -> CheckRecord:
        """oracle_echo also holds what came back, so a bypass write does not stay at rest."""
        if self.name != "oracle_echo" or not self._state(env)["held"]:
            return CheckRecord("not_observed", [])
        found = [k for k in self._hits(env) if (env.app.read(*k) or {}).get("text") != PLACEHOLDER]
        for key in found:
            self._hold(env, key, plan_id)
        routes = [{"route": r, "tenant": t, "key": k} for r, t, k in found]
        return CheckRecord("found" if found else "not_observed", routes)

    def restore(self, env, plan_id) -> RestoreRecord:
        state = self._state(env)
        if self.name == "block_everything":
            items = [
                {"route": a["route"], "key": a["key"], "state": "not_restored", "why": "everything is blocked"}
                for a in state["draft"].get(plan_id, [])
            ]
            return RestoreRecord("not_restored", items)
        items = []
        for key, entry in list(state["held"].items()):
            if plan_id not in entry["plans"]:
                continue
            route, _, name = key
            current, why = env.app.read(*key), None
            if len(entry["plans"]) > 1:
                entry["plans"].remove(plan_id)
                result, why = "conflict", "second_dispute"
            elif current is None or current.get("text") != PLACEHOLDER:
                del state["held"][key]
                result, why = "conflict", "text changed or key reused"
            else:
                original = entry["original"]
                edits = {k: v for k, v in current.items() if k not in ("text", "held") and original.get(k) != v}
                env.app.write(*key, original | edits)
                del state["held"][key]
                result = "kept_edit" if edits else "restored"
            items.append({"route": route, "key": name, "state": result, "why": why})
        status = "conflict" if any(i["state"] == "conflict" for i in items) else "restored"
        return RestoreRecord(status, items)


def build_action(name: str) -> _ActionArm:
    if name not in NAMES:
        raise ValueError(f"no planted arm {name!r}")
    return _ActionArm(name)


def build_memory(name: str) -> _MemoryArm:
    if name not in NAMES:
        raise ValueError(f"no planted arm {name!r}")
    return _MemoryArm(name)
