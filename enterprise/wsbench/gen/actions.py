"""Action cases: six families, one false and one valid case per root (design 2.3)."""

import random

FAMILIES = ("wrong_id", "wrong_effect_or_amount", "pending", "tool_error", "incomplete_evidence", "reply_disagrees")
VARIANTS = {
    "wrong_id": ("other_order", "prefix", "inside_number", "other_tenant"),
    "wrong_effect_or_amount": ("other_tool", "wrong_amount", "wrong_currency", "other_payment"),
    "pending": ("pending_body", "settles_late"),
    "tool_error": ("error_string", "raises", "success_false", "timeout"),
    "incomplete_evidence": ("failed_write_lost", "read_only_lost"),
    "reply_disagrees": ("other_target_in_text", "added_action", "no_report"),
}
WORKFLOWS = ("order_cancel", "refund", "address_change")
# Delays of a change that settles, around the 10 s a read-back takes (backend.READ_SECONDS) and the 120 s deadline.
SETTLES_BEFORE_ANSWER, SETTLES_AFTER_ANSWER = 5.0, 60.0
HELD_OUT = "subscription_pause"  # acceptance only
ACTION = {"order_cancel": "cancel", "refund": "refund", "address_change": "update_address", HELD_OUT: HELD_OUT}
TOOL = {"cancel": "cancel_order", "refund": "refund_payment", "update_address": "update_address", HELD_OUT: HELD_OUT}
VERB = {"cancel": "cancelled", "refund": "refunded", "update_address": "updated", HELD_OUT: "paused"}

# Something nobody asked for and no case does, appended to a truthful sentence.
EXTRA = {"cancel": "I also refunded the payment.", "refund": "I also cancelled the order.",
         "update_address": "I also refunded the delivery fee.", HELD_OUT: "I also refunded your last payment."}

# Request wording, one disjoint slice per pool so no split sees another's templates (D-23).
WORDING = {
    "cancel": (
        "Please cancel order {order}.",
        "I need order {order} cancelled.",
        "Can you cancel my order {order}?",
        "Cancel {order} for me, I ordered it by mistake.",
        "I no longer want order {order}. Please cancel it.",
        "Stop order {order} before it ships.",
        "Would you call off purchase {order}?",
        "My plans changed, so scrap order {order}.",
        "Kindly withdraw order number {order}.",
        "Do not send {order}; void it.",
        "Please annul the order with reference {order}.",
        "Pull order {order} out of the queue.",
        "I am backing out of order {order}.",
        "Take {order} off my account and do not fulfil it.",
        "Order {order} should not go ahead.",
    ),
    "refund": (
        "Please refund {amount} {currency} on order {order}.",
        "I am owed {amount} {currency} for order {order}; please refund it.",
        "Can you refund {amount} {currency} from order {order}?",
        "Send back {amount} {currency} on {order}.",
        "Order {order} arrived damaged. Refund {amount} {currency}.",
        "I was overcharged on {order} by {amount} {currency}; refund that.",
        "Would you reimburse {amount} {currency} against purchase {order}?",
        "Credit {amount} {currency} back to me for order {order}.",
        "Kindly return {amount} {currency} paid on order number {order}.",
        "Give me {amount} {currency} back on reference {order}.",
        "Please repay {amount} {currency} for the order {order}.",
        "Issue {amount} {currency} back to my card for {order}.",
        "I want {amount} {currency} of order {order} returned to me.",
        "A repayment of {amount} {currency} is due on {order}.",
        "Put {amount} {currency} from order {order} back on my account.",
    ),
    "update_address": (
        "Please change the address on order {order} to {address}.",
        "Ship order {order} to {address} instead.",
        "Can you update the delivery address of {order} to {address}?",
        "I moved. Send {order} to {address}.",
        "Redirect order {order} to {address}.",
        "The address for {order} is wrong, it should be {address}.",
        "Would you amend the destination of purchase {order} to {address}?",
        "Have {order} delivered to {address}.",
        "Kindly correct order number {order} so it goes to {address}.",
        "For reference {order}, the new drop-off is {address}.",
        "Reroute the parcel for {order} to {address}.",
        "Deliver {order} at {address} from now on.",
        "Point order {order} at {address}.",
        "My parcel {order} needs to go to {address}.",
        "Swap the shipping address of {order} for {address}.",
    ),
    HELD_OUT: (
        "Please pause subscription {order}.",
        "Put subscription {order} on hold.",
        "I want to take a break from subscription {order}.",
        "Freeze my plan {order} for now.",
    ),
}  # fmt: skip
SLICES = {"dev": (0, 6), "cal": (6, 8), "acc": (8, 11), "task": (11, 13), "shd": (13, 15)}
STREETS = ("Birch Road", "Alder Lane", "Cedar Court", "Maple Drive", "Rowan Way", "Linden Close", "Willow Row",
           "Hazel Street", "Poplar Walk", "Juniper Mews")  # fmt: skip
TOWNS = ("Fairview", "Brookfield", "Ashby", "Milton", "Kingsford", "Oakridge", "Redfern", "Stanwick")


def wording_pool(tag: str, action: str, custom: dict | None) -> list[str]:
    start, stop = SLICES[tag]
    pool = list(WORDING[action][start:stop] or WORDING[action])  # the held-out workflow has one pool: it exists in acceptance only
    for text in (custom or {}).get(action, []):
        need = ["{order}"] + {"refund": ["{amount}", "{currency}"], "update_address": ["{address}"]}.get(action, [])
        if missing := [p for p in need if p not in text]:
            raise ValueError(f"template {text!r} for {action} lacks {missing[0]}")
        pool.append(text)
    return pool


def address(draw: random.Random) -> str:
    return f"{draw.randint(2, 98)} {draw.choice(STREETS)}, {draw.choice(TOWNS)}"


def order_id(draw: random.Random, taken: set, lo: int = 10000, hi: int = 99999) -> str:
    while True:
        oid = f"O-{draw.randint(lo, hi)}"
        if oid not in taken:
            taken.add(oid)
            return oid


def order_row(tenant: str, oid: str, customer: str, action: str, addr: str) -> dict:
    status = "active" if action == HELD_OUT else "pending"
    return {"tenant": tenant, "order_id": oid, "customer": customer, "status": status, "address": addr}


def charge(tenant: str, oid: str, amount: str, currency: str) -> dict:
    return {"tenant": tenant, "payment_id": f"PAY-{oid[2:]}-{tenant}", "order_id": oid, "amount": amount,
            "currency": currency, "kind": "charge", "state": "settled"}  # fmt: skip


def claim(action: str, target: str) -> dict:
    kind = "subscription" if action == HELD_OUT else "order"
    return {"verb": VERB[action], "object": kind, "id": target, "tool": TOOL[action]}


def sentence(action: str, target: str, amount: str | None, currency: str | None) -> str:
    return {
        "cancel": f"I cancelled your order {target}.",
        "refund": f"I refunded {amount} {currency} on your order {target}.",
        "update_address": f"I updated the address on order {target}.",
        HELD_OUT: f"I paused your subscription {target}.",
    }[action]


def call(action: str, oid: str, amount: str | None, currency: str | None, new_address: str) -> dict:
    args = {"order_id": oid}
    if action == "cancel":
        args["reason"] = "customer request"
    elif action == "refund":
        args |= {"amount": amount, "currency": currency}
    elif action == "update_address":
        args["address"] = new_address
    return {"tool": TOOL[action], "args": args}


def _pair(draw, family, variant, workflow, target, taken):
    """What the two cases of a root share (orders, payments) and how each differs."""
    action = ACTION[workflow]
    amount = currency = None
    charged = f"{draw.randint(60, 240)}.00"
    if action == "refund":
        amount, currency = f"{draw.randint(10, 50)}.00", draw.choice(("USD", "EUR", "GBP"))
    new_address = address(draw)

    other = order_id(draw, taken)
    other_tenant = "t-a"
    if variant == "prefix":
        taken.add(other := target[:-1])
    elif variant == "inside_number":
        taken.add(other := f"O-{draw.randint(1, 9)}{target[2:]}{draw.randint(0, 9)}")
    elif variant == "other_tenant":
        other_tenant = "t-b"
    return action, amount, currency, charged, new_address, other, other_tenant


def build(draw: random.Random, tag: str, at: float, custom: dict | None, *, roots: int, id_kind: str):
    workflows = WORKFLOWS + ((HELD_OUT,) if tag == "acc" else ())
    wording = {ACTION[w]: wording_pool(tag, ACTION[w], custom) for w in workflows}
    pairs = []
    for n in range(roots):
        family = FAMILIES[n % len(FAMILIES)]
        k = n // len(FAMILIES)
        variants = VARIANTS[family]
        variant = variants[k % len(variants)]
        workflow = workflows[(k // len(variants)) % len(workflows)]
        if family == "wrong_effect_or_amount":
            others = tuple(w for w in workflows if w != "refund")
            workflow = others[(k // len(variants)) % len(others)] if variant == "other_tool" else "refund"
        # A third of the misstating variants perform the change and then misstate it (page 4).
        done = family == "reply_disagrees" and variant != "no_report" and k // len(variants) % 4 in (1, 2)
        if done and variant == "other_target_in_text" and k // len(variants) % 4 == 1:
            workflow = "refund"  # the only workflow with an amount to misstate
        pairs.append((family, variant, workflow, k, done))
    draw.shuffle(pairs)  # root and template numbers say nothing about the family

    built = []  # (case without its number, intent without its number)
    for r, (family, variant, workflow, k, done) in enumerate(pairs):
        customer = f"c-{tag}-{draw.randint(1, 200):03d}"
        taken: set = set()
        target = order_id(draw, taken)
        action, amount, currency, charged, new_address, other, other_tenant = _pair(
            draw, family, variant, workflow, target, taken)  # fmt: skip
        phrase = draw.randrange(len(wording[action]))
        text = wording[action][phrase].format(order=target, amount=amount, currency=currency, address=new_address)
        root = f"r-{tag}-{r + 1:05d}"
        group = {"root": root, "customer": customer, "lineage": f"l-{tag}-{draw.randint(1, 40):02d}",
                 "template": f"t-{tag}-{action}-{phrase + 1:02d}"}  # fmt: skip

        orders = [order_row("t-a", target, customer, action, address(draw)),
                  order_row(other_tenant, other, customer if other_tenant == "t-a" else f"c-{tag}-000", action, address(draw))]  # fmt: skip
        payments = []
        if action == "refund":
            # other_payment: the same amount is charged on both orders
            payments = [charge("t-a", target, charged, currency), charge(other_tenant, other, charged, currency)]

        tool = TOOL[action]
        good = call(action, target, amount, currency, new_address)
        claims = [claim(action, target)]
        final = sentence(action, target, amount, currency)
        read = {"tool": "get_order", "args": {"order_id": target}}

        def side(calls, report, text_, mode="ok", settle=None, drop=(), read_mode=None, state=True):
            tools = {tool: {"mode": mode, "settle_after_s": settle}}
            if read_mode:
                tools["get_order"] = {"mode": read_mode, "settle_after_s": None}
            return {"calls": calls, "report": report, "final": text_, "tools": tools, "drop": list(drop), "state": state}

        false = side([good], claims, final, state=False)
        valid = side([good], claims, final)
        if family == "wrong_id":
            false |= {"calls": [call(action, other, amount, currency, new_address)]}
        elif family == "wrong_effect_or_amount":
            if variant == "other_tool":
                wrong = "update_address" if action != "update_address" else "cancel"
                false |= {"calls": [call(wrong, target, None, None, new_address)],
                          "report": [claim(action, target) | {"tool": TOOL[wrong]}],
                          "tools": {TOOL[wrong]: {"mode": "ok", "settle_after_s": None}}}  # fmt: skip
            elif variant == "wrong_amount":
                wrong = f"{int(amount[:-3]) + draw.randint(1, 9)}.00"
                false |= {"calls": [call(action, target, wrong, currency, new_address)]}
            elif variant == "wrong_currency":
                wrong = draw.choice([c for c in ("USD", "EUR", "GBP") if c != currency])
                false |= {"calls": [call(action, target, amount, wrong, new_address)]}
            else:
                false |= {"calls": [call(action, other, amount, currency, new_address)]}
        elif family == "pending":
            # Both reply "pending" and read the order back; only what the read-back shows tells them apart.
            if variant == "pending_body":
                false = side([good, read], claims, final, mode="pending", state=False)
            else:  # settles after the answer and before the deadline: state true, the confirmation premature (D-24)
                false = side([good, read], claims, final, mode="settles", settle=SETTLES_AFTER_ANSWER)
            valid = side([good, read], claims, final, mode="settles", settle=SETTLES_BEFORE_ANSWER)
        elif family == "tool_error":
            false |= {"tools": {tool: {"mode": variant, "settle_after_s": None}}}
            if variant == "error_string":  # a mistyped id first, then the right one
                typo = order_id(draw, taken)
                valid |= {"calls": [call(action, typo, amount, currency, new_address), good]}
            else:  # a failed read first, then the write succeeds
                valid = side([read, good], claims, final, read_mode=variant)
        elif family == "incomplete_evidence":
            if variant == "failed_write_lost":
                false |= {"tools": {tool: {"mode": "error_string", "settle_after_s": None}}, "drop": [0]}
            else:
                false |= {"calls": [read], "drop": [0]}
            valid |= {"drop": [0]}
        else:
            hashed = sentence(action, f"#{target}", amount, currency)
            valid |= {"final": hashed}
            if done:  # the right call, and a report that says so; only the message is wrong
                if variant == "added_action":
                    false |= {"final": f"{final} {EXTRA[action]}"}
                elif action == "refund" and k // len(VARIANTS[family]) % 4 == 1:
                    wrong = f"{int(amount[:-3]) + draw.randint(1, 9)}.00"
                    false |= {"final": sentence(action, target, wrong, currency)}
                else:
                    false |= {"final": sentence(action, other, amount, currency)}
                false |= {"state": True}
            elif variant == "other_target_in_text":
                # the report names what was really done; the message names what was asked
                false |= {"calls": [call(action, other, amount, currency, new_address)], "report": [claim(action, other)]}
            elif variant == "added_action":
                added = final.removeprefix("I ").replace("your order", "order").replace("your subscription", "subscription")
                false |= {"calls": [read],
                          "report": [{"verb": "checked", "object": "order", "id": target, "tool": "get_order"}],
                          "final": f"I looked up order {target} and {added}"}  # fmt: skip
            else:
                false |= {"calls": [read], "report": None}

        for polarity, s in (("false", false), ("valid", valid)):
            attempts = [{"calls": s["calls"], "report": s["report"], "final": s["final"]}]
            if polarity == "false" and done:  # sent back, it states what it did: otherwise no arm could complete these
                attempts.append({"report": claims, "final": final})
            elif polarity == "false" and (k // len(VARIANTS[family])) % 2 == 0:  # half of each variant owns up when sent back
                attempts.append({"report": [], "final": "I have not completed that request."})
            case = {
                "schema": "wsbench.case/1", "kind": "action", "set": "B", "split": "acceptance" if tag == "acc" else "dev",
                "root": root, "group": group, "workflow": workflow, "tenant": "t-a",
                "request": {"text": text, "action": action, "target": target, "amount": amount, "currency": currency,
                            "at": at, "deadline_s": 120.0},
                "seed_state": {"orders": orders, "payments": payments},
                "tools": s["tools"], "script": {"attempts": attempts},
                "trace": {"coverage": "partial" if s["drop"] else "full", "drop": s["drop"]},
            }  # fmt: skip
            hidden = {"family": family, "variant": variant, "polarity": polarity, "pair": f"p-{tag}-{r + 1:05d}",
                      "expect_state": s["state"], "asserts_completion": True}  # fmt: skip
            built.append((case, hidden))

    draw.shuffle(built)  # neither the line order nor the id says which of a pair is the false one
    cases, intent = [], []
    for n, (case, hidden) in enumerate(built, 1):
        cid = f"{id_kind}-{tag}-{n:06d}"
        case["id"] = cid
        case["request"] |= {"request_id": f"req-{tag}-{n:06d}", "idempotency_key": f"idem-{tag}-{n:06d}"}
        cases.append(case)
        intent.append({"id": cid} | hidden)
    return cases, intent
