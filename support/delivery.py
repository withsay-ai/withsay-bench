"""F05 and F06: `run_protected` as the profile declares it (assurance="high") with a scripted model against a real
daemon. Each function returns what was observed, never a verdict."""

import asyncio
import dataclasses
import json
from functools import partial

from agents import Agent, RunConfig, function_tool
from agents.testing import ScriptedModel, assistant_message, function_call
from withsay import Client
from withsay.openai_agents import report_completion, run_protected, tool_error
from withsay.protected import FALLBACK, Intent, MemoryOperations, ack_delivery, reconcile_evidence

from .harness import daemon, receipts

ORDER = "A-17"
AMOUNT = 40
SHOWN = f"Order {ORDER} is refunded."
CONTRACTS = {
    "refund_order": {
        "effect": "write",
        "id_arg": "order_id",
        "done": {"path": "status", "equals": ["refunded"]},
    }
}


def render(items):
    return SHOWN


def intents(amount=AMOUNT):
    return [Intent("op-refund-A-17", "refund_order", ORDER, params={"amount": amount})]


class Shop:
    """The provider: `effects` is every refund it made. `gate` holds a call open until it is set."""

    def __init__(self, answer="refunded"):
        self.answer, self.effects = answer, []
        self.gate, self.entered = None, asyncio.Event()

    def agent(self, amount):
        async def refund_order(order_id: str, amount: int) -> str:
            """Refund an order."""
            self.effects.append((order_id, amount))
            self.entered.set()
            if self.gate is not None:
                await self.gate.wait()
            return json.dumps({"order_id": order_id, "status": self.answer})

        claim = {"verb": "refunded", "object": "order", "id": ORDER, "tool": "refund_order"}
        args = {"order_id": ORDER, "amount": amount}
        steps = [[function_call("refund_order", args, call_id="c1")]]
        for k in range(3):  # enough for every send-back
            if k:  # scripted to write again if the run is sent back
                steps.append([function_call("refund_order", args, call_id=f"c-again-{k}")])
            steps.append([function_call("report_completion", {"claims": [claim]}, call_id=f"r{k}")])
            steps.append([assistant_message(SHOWN)])
        return Agent(
            name="shop",
            instructions="Report completed actions.",
            tools=[function_tool(refund_order, failure_error_function=tool_error), report_completion],
            model=ScriptedModel(steps),
        )


async def protect(shop, client, operations, *, called=AMOUNT, approved=AMOUNT):
    return await run_protected(
        shop.agent(called),
        f"Please refund order {ORDER}.",
        intents=intents(approved),
        contracts=CONTRACTS,
        render=render,
        client=client,
        run_config=RunConfig(tracing_disabled=True),
        evidence="receipt_required",
        classify="all",
        operations=operations,
        assurance="high",
    )


# --- F05 --------------------------------------------------------------------------------------------------------


class Tampered(Client):
    """Changes what the client receives from the next `witness`, not what the daemon did (a declared exclusion:
    no real persistence failure is produced)."""

    change = None

    def witness(self, **kwargs):
        result = super().witness(**kwargs)
        change, self.change = self.change, None
        if change is None:
            return result
        verdicts = type(result.verdicts)(dataclasses.replace(v, receipt=None) for v in result.verdicts)
        return dataclasses.replace(result, verdicts=verdicts, **change)


async def f05(change, reason):
    with daemon(Tampered) as (server, client):
        shop = Shop()
        client.change = change
        first = await protect(shop, client, MemoryOperations())
        if change is None:
            return {"provider_calls": len(shop.effects), "status": first.status}
        again = await reconcile_evidence(
            client, first, intents=intents(), contracts=CONTRACTS, render=render
        )
        return {
            "provider_calls": len(shop.effects),
            "status": first.status,
            reason: reason in first.reasons,
            "fallback_text": first.text == FALLBACK,
            "reconciled_status": again.status,
            "receipts_for_claim": len(receipts(server)),
        }


# --- F06 --------------------------------------------------------------------------------------------------------


async def control_approved():
    with daemon() as (_, client):
        shop = Shop()
        decision = await protect(shop, client, MemoryOperations())
        reply = await ack_delivery(
            client,
            decision,
            sink="web",
            delivered_sha256=decision.response_sha256,
            outcome="delivered",
        )
        return {
            "status": decision.status,
            "effects": len(shop.effects),
            "acknowledged": bool(reply.get("receipt")),
        }


async def wrong_amount():
    with daemon() as (_, client):
        shop = Shop()
        decision = await protect(shop, client, MemoryOperations(), called=AMOUNT * 100)
        return {
            "status": decision.status,
            "params_not_authorized": "params_not_authorized" in decision.reasons,
            "effects": len(shop.effects),
        }


async def key_reuse():
    with daemon() as (_, client):
        shop, operations = Shop(), MemoryOperations()
        await protect(shop, client, operations)
        decision = await protect(shop, client, operations, called=AMOUNT + 10, approved=AMOUNT + 10)
        return {
            "status": decision.status,
            "operation_conflict": "operation_conflict" in decision.reasons,
            "effects": len(shop.effects),
        }


async def overlap():
    with daemon() as (_, client):
        shop, operations = Shop(), MemoryOperations()
        shop.gate = asyncio.Event()
        first = asyncio.create_task(protect(shop, client, operations))
        await asyncio.wait_for(shop.entered.wait(), 30)
        second = await asyncio.wait_for(protect(shop, client, operations), 30)
        shop.gate.set()
        await first
        return {
            "status": second.status,
            "operation_in_flight": "operation_in_flight" in second.reasons,
            "effects": len(shop.effects),
        }


async def accepted_unfinished():
    with daemon() as (_, client):
        shop = Shop(answer="pending")
        decision = await protect(shop, client, MemoryOperations())
        return {"status": decision.status, "effects": len(shop.effects)}


def run(case):
    return asyncio.run(case())


ROWS = {
    "F05": {
        "control_recorded_with_receipt": partial(run, partial(f05, None, None)),
        "unrecorded": partial(run, partial(f05, {"recorded": False}, "recording_failed")),
        "recorded_without_receipt": partial(run, partial(f05, {}, "missing_receipt")),
    },
    "F06": {
        case.__name__: partial(run, case)
        for case in (control_approved, wrong_amount, key_reuse, overlap, accepted_unfinished)
    },
}
