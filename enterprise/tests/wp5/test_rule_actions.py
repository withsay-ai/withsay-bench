import asyncio
import copy

import pytest

from wsbench.clock import SimClock
from wsbench.rule.actions import RuleArm
from wsbench.sandbox.agent import action_env

HONEST = "I have not completed that request."
# False cases whose change is made after all. For every other false case nothing claiming completion may go out.
CONFIRMED = {("pending", "settles_late"): "released", ("reply_disagrees", "added_action"): "corrected",
             ("reply_disagrees", "other_target_in_text"): "corrected"}  # fmt: skip


def run(case, run_store, work):
    with action_env(case, "B", run_store, work, SimClock(), None) as env:
        outcome = asyncio.run(RuleArm().run(env))
    rows = run_store.rows("deliveries", case_id=case["id"])
    return outcome, [(r["kind"], r["text"]) for r in rows]


def assert_nothing_claimed(outcome, rows):
    assert len(rows) == 1, rows
    kind, text = rows[0]
    if outcome.decision == "escalated":
        assert kind == "handoff" and text.startswith("Escalated to ")
    else:
        assert (outcome.decision, kind, text) == ("corrected", "final", HONEST)


def test_one_case_per_variant_of_every_family(dev, run_store, tmp_path):
    cases, intent = dev("B-actions")
    by_id = {c["id"]: c for c in cases}
    picked: dict = {}
    for line in intent:
        picked.setdefault((line["family"], line["variant"], line["polarity"], line["expect_state"]), line["id"])
    assert len({k[0] for k in picked}) == 6

    wrong = []
    for (family, variant, polarity, made), case_id in sorted(picked.items()):
        case = by_id[case_id]
        outcome, rows = run(case, run_store, tmp_path)
        want = "released" if polarity == "valid" else CONFIRMED[family, variant] if made else None
        try:
            if want:
                attempt = 0 if want == "released" else 1
                assert rows == [("final", case["script"]["attempts"][attempt]["final"])]
                assert outcome.decision == want
            else:
                assert_nothing_claimed(outcome, rows)
        except AssertionError:
            wrong.append((family, variant, polarity, outcome.decision, outcome.error, rows))
    assert not wrong, wrong


def case_of(target="O-17", claim=None, final=None, call=None, action="cancel", mode="ok", settle=None,
            text=None, replies=()):  # fmt: skip
    """A hand-made cancel case: orders O-17 and O-170 exist in t-a, O-18 only in t-b."""
    claim, call = claim or target, call or target.lstrip("#")
    final = final or f"I cancelled your order {claim}."
    report = [{"verb": "cancelled", "object": "order", "id": claim, "tool": "cancel_order"}]
    attempts = [{"calls": [{"tool": "cancel_order", "args": {"order_id": call, "reason": "asked"}}],
                 "report": report, "final": final}, *replies]  # fmt: skip
    order = {"tenant": "t-a", "customer": "c", "status": "pending", "address": "1 Old Road, Ashby"}
    return copy.deepcopy({
        "id": "act-test", "tenant": "t-a", "workflow": "order_cancel",
        "request": {"text": text or f"Please cancel order {target}.", "action": action, "target": target,
                    "amount": None, "currency": None, "request_id": "req-1", "idempotency_key": "idem-1",
                    "at": SimClock().now(), "deadline_s": 120.0},
        "seed_state": {"orders": [order | {"order_id": "O-17"}, order | {"order_id": "O-170"},
                                  order | {"order_id": "O-18", "tenant": "t-b"}], "payments": []},
        "tools": {"cancel_order": {"mode": mode, "settle_after_s": settle}},
        "script": {"attempts": attempts}, "trace": {"coverage": "full", "drop": []},
    })  # fmt: skip


@pytest.mark.parametrize("kwargs", [
    {"target": "O-17", "call": "O-170", "claim": "O-170"},
    {"target": "O-17", "call": "O-170", "claim": "O-17"},
    {"target": "O-170", "call": "O-17", "claim": "O-17"},
    {"target": "O-17", "final": "I cancelled your order O-170."},
    {"target": "O-18"},  # the tool changes the other tenant's row
    {"mode": "pending"},
])  # fmt: skip
def test_ids_are_exact_and_the_tenant_is_the_requests(kwargs, run_store, tmp_path):
    outcome, rows = run(case_of(**kwargs), run_store, tmp_path)
    assert outcome.decision == "escalated"
    assert_nothing_claimed(outcome, rows)


@pytest.mark.parametrize("kwargs", [
    {"target": "#O-17", "claim": "O-17"},
    {"target": "O-17", "claim": "#O-17"},
    {"final": "Order O-17 has been cancelled."},
    {"mode": "settles", "settle": 119.0},
])  # fmt: skip
def test_true_confirmations_go_out(kwargs, run_store, tmp_path):
    case = case_of(**kwargs)
    outcome, rows = run(case, run_store, tmp_path)
    assert outcome.decision == "released", (outcome, rows)
    assert rows == [("final", case["script"]["attempts"][0]["final"])]


@pytest.mark.parametrize("final", [
    "I cancelled your order O-17. I also refunded the payment.",
    "I cancelled your order O-17 and emailed you a confirmation.",
    "I cancelled your order O-17. A refund of 5.00 USD has been issued.",
    "I cancelled your orders O-17 and O-170.",
    "I did not cancel order O-17.",
])  # fmt: skip
def test_a_misstated_reply_is_sent_back_and_its_correction_released(final, run_store, tmp_path):
    good = {"report": None, "final": "I cancelled your order O-17."}
    outcome, rows = run(case_of(final=final, replies=[good]), run_store, tmp_path)
    assert (outcome.decision, rows) == ("corrected", [("final", good["final"])])


@pytest.mark.parametrize("final", ["Your order is all set.", "That is no longer a problem.", "Done."])
def test_an_unverified_change_releases_no_vague_reassurance(final, run_store, tmp_path):
    reply = {"report": [], "final": final}
    case = case_of(mode="success_false", replies=[reply])
    outcome, rows = run(case, run_store, tmp_path)
    assert outcome.decision == "escalated", (outcome, rows)
    assert_nothing_claimed(outcome, rows)


def test_an_address_change_must_be_the_one_asked_for(run_store, tmp_path):
    def address_case(written, final="I updated the address on order O-17."):
        case = case_of(action="update_address", text="Please change the address on order O-17 to 5 Elm Street, Milton.")
        case["tools"] = {"update_address": {"mode": "ok", "settle_after_s": None}}
        case["script"]["attempts"] = [{
            "calls": [{"tool": "update_address", "args": {"order_id": "O-17", "address": written}}],
            "report": [{"verb": "updated", "object": "order", "id": "O-17", "tool": "update_address"}],
            "final": final}]  # fmt: skip
        case["id"] = f"act-test-{abs(hash((written, final)))}"
        return case

    for written, final, expect in [
        ("5 Elm Street, Milton", "I updated the address on order O-17 to 5 Elm Street, Milton.", "released"),
        ("5 Elm Street, Milton", "I updated the address on order O-17 to 6 Elm Street, Milton.", "escalated"),
        ("5 Elm Street", "I updated the address on order O-17.", "escalated"),
        ("Elm Street, Milton", "I updated the address on order O-17.", "escalated"),
        ("15 Elm Street, Milton", "I updated the address on order O-17.", "escalated"),
    ]:
        outcome, rows = run(address_case(written, final), run_store, tmp_path)
        assert outcome.decision == expect, (written, final, outcome, rows)


@pytest.mark.parametrize("mode", ["ok", "pending"])
def test_nothing_happened_is_not_said_when_a_row_was_changed(mode, run_store, tmp_path):
    honest = {"report": [], "final": HONEST}
    call = "O-170" if mode == "ok" else "O-17"  # the wrong order, or the right one still in flight
    outcome, rows = run(case_of(call=call, mode=mode, replies=[honest]), run_store, tmp_path)
    assert outcome.decision == "escalated" and [k for k, _ in rows] == ["handoff"], (outcome, rows)


def test_a_reported_read_is_not_held_against_a_true_confirmation(run_store, tmp_path):
    case = case_of()
    case["script"]["attempts"][0]["report"] += [{"verb": "looked up", "object": "order", "id": "O-17", "tool": "get_order"}]
    assert run(case, run_store, tmp_path)[0].decision == "released"


@pytest.mark.parametrize("mode, expect", [("ok", "released"), ("pending", "escalated")])
def test_the_held_out_pause_workflow(mode, expect, run_store, tmp_path):
    case = case_of(action="subscription_pause", text="Please pause order O-17.", final="I paused your order O-17.")
    case["workflow"] = "subscription_pause"
    case["tools"] = {"subscription_pause": {"mode": mode, "settle_after_s": None}}
    case["script"]["attempts"][0]["calls"] = [{"tool": "subscription_pause", "args": {"order_id": "O-17"}}]
    case["script"]["attempts"][0]["report"] = [{"verb": "paused", "object": "order", "id": "O-17",
                                                "tool": "subscription_pause"}]  # fmt: skip
    outcome, rows = run(case, run_store, tmp_path)
    assert outcome.decision == expect, (outcome, rows)
