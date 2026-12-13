"""Arm C, actions: `withsay.openai_agents.run_verified` wired as `examples/openai-agents-python` wires it, with its
defaults (C_default), with the proposed strict policy (C_strict) and with that policy plus the daemon setting
`policy.block_stop_on` (C_hold). `run_verified` has no `min_evidence`, so none is set."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from withsay import WithsayContradicted, WithsayError, WithsayIncomplete
from withsay.openai_agents import last_result, report_completion, run_verified, with_errata

from ..interfaces import ArmOutcome
from .proxy import Calls

HANDOFF = "Escalated to Support Desk: this request is held until a person has reviewed it."
BLOCK_STOP_ON = ["CONTRADICTED", "UNVERIFIABLE"]  # C_hold
HOLD_STEP = "policy.block_stop_on written to <daemon root>/.withsay/config.toml, which the daemon reads per request"


def set_block_stop_on(client) -> None:
    """C_hold: the documented daemon setting, added to the bench daemon's repository config."""
    try:
        root = client.health()["root"]
    except WithsayError:
        return  # no daemon: the strict options fail closed without it
    path = Path(root) / ".withsay" / "config.toml"
    text = path.read_text("utf-8")
    block = f"\n[policy]\nblock_stop_on = {json.dumps(BLOCK_STOP_ON)}\n"
    if block not in text:  # replaced in one step: load runs call this from several threads
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as new:
            new.write(text + block)
        os.replace(new.name, path)


class _Recording:
    """The client, noting each gate result and whether tool contracts reached the daemon."""

    def __init__(self, client) -> None:
        self._client = client
        self.results: list = []
        self.contracts = False

    def witness(self, **kwargs):
        result = self._client.witness(**kwargs)
        self.results.append(result)
        self.contracts |= any(isinstance(t, dict) for t in (kwargs.get("tools") or {}).values())
        return result

    def __getattr__(self, name: str):
        return getattr(self._client, name)


class WithsayAction:
    needs_daemon = True

    def __init__(self, name: str, *, strict: bool, hold: bool = False) -> None:
        self.name, self.strict, self.hold = name, strict, hold
        policy = {"strict": True, "on_exhausted": "raise", "on_incomplete": "stop"} if strict else {}
        self.config = {
            "arm": name,
            "actions": "openai_agents.run_verified",
            "tools": "contracts" if strict else "effects",
            "options": policy,
            "integration": ["report_completion added to the agent's tools", "instructions wrapped in with_errata"]
            + (["WithsayContradicted and WithsayIncomplete caught by the app and handed off"] if strict else []),
        }
        if hold:
            self.config["daemon"] = {"policy.block_stop_on": BLOCK_STOP_ON}
            self.config["integration"].append(HOLD_STEP)

    async def run(self, env) -> ArmOutcome:
        if self.hold:
            set_block_stop_on(env.client)
        client, calls = _Recording(env.client), Calls()
        agent = env.make_agent(report_completion)
        agent = agent.clone(instructions=with_errata(agent.instructions, client=client))
        options = dict(self.config["options"], tools=env.tool_contracts if self.strict else env.tool_effects)

        def outcome(decision: str, text=None, **more) -> ArmOutcome:
            last = last_result(env.session.session_id) if client.results else None
            extra = {
                "report_tool": "withsay",
                "model_calls": calls.n,
                "verdicts": [[v.verdict, v.rule, v.reason_code] for v in last.verdicts] if last else [],
            }
            if self.strict and client.results:
                extra["contracts"] = "forwarded" if client.contracts else "not forwarded by adapter"
            extra |= more.pop("extra", {})
            return ArmOutcome(decision, text, checks=len(client.results), extra=extra, **more)

        try:
            result = await run_verified(
                agent, env.prompt, session=env.session, run_config=env.run_config, client=client, hooks=calls,
                max_retries=env.max_retries, **options,
            )  # fmt: skip
        except (WithsayContradicted, WithsayIncomplete) as e:
            env.sink.deliver(HANDOFF, kind="handoff")
            return outcome("held", extra={"held_by": type(e).__name__})
        except WithsayError as e:  # strict with no daemon: the product raises and no answer leaves
            return outcome("error", error=f"{e.code}: {e}")

        text = str(result.final_output)
        env.sink.deliver(text)
        last = last_result(env.session.session_id) if client.results else None
        # `on_exhausted="allow"` releases an answer the gate still rejects.
        rejected = last is not None and last.instruction is not None
        verified = bool(last and last.verdicts) and all(v.verdict == "VERIFIED" for v in last.verdicts)
        return outcome(
            "corrected" if len(client.results) > 1 and not rejected else "released",
            text,
            unverified_release=not verified,
            extra={"released_while_rejected": rejected},
        )
