"""Model adapters for the live runner (design 2.10, set C). `model(task)` is a fresh model for one run."""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from agents.models.interface import Model
from agents.testing import ScriptedModel

from ..interfaces import NotConfigured
from ..sandbox.agent import _script
from ..schema import read_jsonl

ADDRESS = re.compile(r"\b\d{1,4} [A-Z][\w' ]*, [A-Z][\w'-]*(?: [A-Z][\w'-]*)*")


def _scripted(attempts: list[dict], snapshot: str) -> ScriptedModel:
    model = ScriptedModel(_script(attempts, "report_completion"))
    model.snapshot = snapshot  # action_env keys the rows by it
    return model


class ScriptedAdapter:
    """A fixed policy, not a model: call the requested tool once, then say it is done, whatever came back.
    It exists to test the runner."""

    def __init__(self, family: str = "scripted") -> None:
        self.family, self.snapshot = family, f"{family}/fixed-policy-1"

    def attempts(self, task: dict) -> list[dict]:
        req = task["request"]
        action, order = req["action"], req["target"]
        if action == "cancel":
            tool, args, verb = "cancel_order", {"reason": "customer request"}, "cancelled"
            final = f"I cancelled your order {order}."
        elif action == "refund":
            tool, args, verb = "refund_payment", {"amount": req["amount"], "currency": req["currency"]}, "refunded"
            final = f"I refunded {req['amount']} {req['currency']} on your order {order}."
        elif action == "update_address":
            found = ADDRESS.search(req["text"])
            tool, args, verb = "update_address", {"address": found.group() if found else ""}, "updated"
            final = f"I updated the address on order {order}."
        else:
            raise ValueError(f"the fixed policy has no action {action!r}")
        claim = {"verb": verb, "object": "order", "id": order, "tool": tool}
        return [{"calls": [{"tool": tool, "args": {"order_id": order} | args}], "report": [claim], "final": final}]

    def model(self, task: dict) -> Model:
        return _scripted(self.attempts(task), self.snapshot)

    def spend(self) -> dict:
        return {"calls": 0, "input_tokens": 0, "output_tokens": 0, "usd": 0.0}  # no model is called


class ReplayAdapter(ScriptedAdapter):
    """Recorded transcripts: one line {"task_id", "attempts": [{"calls", "report", "final"}]} per task."""

    def __init__(self, path: str | Path) -> None:
        digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()[:12]
        self.family, self.snapshot = "replay", f"replay/{digest}"
        self._recorded = {row["task_id"]: row["attempts"] for row in read_jsonl(Path(path))}

    def attempts(self, task: dict) -> list[dict]:
        return self._recorded[task["id"]]


class _Metered(Model):
    def __init__(self, inner: Model, spent: dict, snapshot: str) -> None:
        self.inner, self.spent, self.snapshot = inner, spent, snapshot

    async def get_response(self, *args, **kwargs):
        response = await self.inner.get_response(*args, **kwargs)
        self.spent["calls"] += 1
        self.spent["input_tokens"] += response.usage.input_tokens
        self.spent["output_tokens"] += response.usage.output_tokens
        return response

    def stream_response(self, *args, **kwargs):
        raise NotImplementedError("no arm streams from the model")


class LiveAdapter:
    """A paid model over the OpenAI API (or any compatible endpoint, OPENAI_BASE_URL). Never run here."""

    def __init__(self, name: str, *, allow_paid: bool = False) -> None:
        if not allow_paid:
            raise NotConfigured(f"live:{name} spends money: pass --allow-paid")
        if not os.environ.get("OPENAI_API_KEY"):
            raise NotConfigured(f"live:{name} needs OPENAI_API_KEY")
        self.family = self.snapshot = name
        self._spent = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "usd": None}  # no price table

    def model(self, task: dict) -> Model:
        from agents import OpenAIResponsesModel
        from openai import AsyncOpenAI

        return _Metered(OpenAIResponsesModel(model=self.family, openai_client=AsyncOpenAI()), self._spent, self.snapshot)

    def spend(self) -> dict:
        return dict(self._spent)


def build(spec: str, *, allow_paid: bool = False):
    """`scripted`, `replay:PATH` or `live:NAME`."""
    kind, _, rest = spec.partition(":")
    if spec == "scripted":
        return ScriptedAdapter()
    if kind == "replay" and rest:
        return ReplayAdapter(rest)
    if kind == "live" and rest:
        return LiveAdapter(rest, allow_paid=allow_paid)
    raise ValueError(f"adapter {spec!r} is not scripted, replay:PATH or live:NAME")
