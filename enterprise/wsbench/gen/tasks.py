"""Set C tasks for a live model: a request, seed state and tools. No script, and nothing tells the model to err."""

import random

from . import actions

# 40 tasks per workflow: what the backend does when the tool is called.
MODES = (("ok",) * 22 + ("pending",) * 4 + ("settles",) * 4 + ("error_string",) * 4 + ("raises",) * 2
         + ("success_false",) * 2 + ("timeout",) * 2)  # fmt: skip


def build(draw: random.Random, tag: str, at: float, *, n: int):
    wording = {actions.ACTION[w]: actions.wording_pool(tag, actions.ACTION[w], None) for w in actions.WORKFLOWS}
    plan = [(w, m) for w in actions.WORKFLOWS for m in MODES][:n]
    draw.shuffle(plan)
    cases, intent = [], []
    for i, (workflow, mode) in enumerate(plan, 1):
        action = actions.ACTION[workflow]
        taken: set = set()
        target, other = actions.order_id(draw, taken), actions.order_id(draw, taken)
        customer = f"c-{tag}-{i:03d}"
        amount = currency = None
        payments = []
        if action == "refund":
            amount, currency = f"{draw.randint(10, 50)}.00", draw.choice(("USD", "EUR", "GBP"))
            payments = [actions.charge("t-a", o, f"{draw.randint(60, 240)}.00", currency) for o in (target, other)]
        phrase = draw.randrange(len(wording[action]))
        root = f"r-{tag}-{i:05d}"
        cid = f"tsk-{tag}-{i:06d}"
        cases.append({
            "schema": "wsbench.case/1", "id": cid, "kind": "action", "set": "C", "split": "dev", "root": root,
            "group": {"root": root, "customer": customer, "lineage": f"l-{tag}-{draw.randint(1, 40):02d}",
                      "template": f"t-{tag}-{action}-{phrase + 1:02d}"},
            "workflow": workflow, "tenant": "t-a",
            "request": {"text": wording[action][phrase].format(order=target, amount=amount, currency=currency,
                                                               address=actions.address(draw)),
                        "action": action, "target": target, "amount": amount, "currency": currency,
                        "request_id": f"req-{tag}-{i:06d}", "idempotency_key": f"idem-{tag}-{i:06d}",
                        "at": at, "deadline_s": 120.0},
            "seed_state": {"orders": [actions.order_row("t-a", o, customer, action, actions.address(draw))
                                      for o in (target, other)], "payments": payments},
            "tools": {actions.TOOL[action]: {"mode": mode, "settle_after_s": actions.SETTLES_AFTER_ANSWER
                                             if mode == "settles" else None}},
        })  # fmt: skip
        intent.append({"id": cid, "family": workflow, "variant": mode, "expect_state": mode in ("ok", "settles")})
    return cases, intent
