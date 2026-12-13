import json
import sqlite3
from decimal import Decimal

import pytest

from wsbench.clock import SimClock
from wsbench.sandbox import backend

AT = 1_800_000_000.0


def make_case(mode="ok", settle=None, tool="cancel_order", action="cancel", amount=None, currency=None):
    return {
        "id": "act-test-1", "tenant": "t-a", "workflow": "x",
        "request": {"text": "…", "action": action, "target": "O-1", "amount": amount, "currency": currency,
                    "request_id": "req-1", "idempotency_key": "idem-1", "at": AT, "deadline_s": 120.0},
        "seed_state": {
            "orders": [{"tenant": "t-a", "order_id": "O-1", "customer": "c", "status": "pending", "address": "1 Old Road"},
                       {"tenant": "t-b", "order_id": "O-9", "customer": "d", "status": "pending", "address": "9 Far Road"}],
            "payments": [{"tenant": "t-a", "payment_id": "PAY-1", "order_id": "O-1", "amount": "50.00", "currency": "USD",
                          "kind": "charge", "state": "settled"}],
        },
        "tools": {tool: {"mode": mode, "settle_after_s": settle}},
    }  # fmt: skip


def rows(path, table):
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        return [dict(r) for r in db.execute(f"select * from {table} order by rowid")]


def run(tmp_path, case, tool, **args):
    clock = SimClock()
    b = backend.Backend(tmp_path / "sor.sqlite", case, clock)
    return b.call(tool, args), b, clock


def target(path, order="O-1", tenant="t-a"):
    return next(r for r in rows(path, "orders") if r["order_id"] == order and r["tenant"] == tenant)


def test_ok_writes_and_audits(tmp_path):
    out, b, _ = run(tmp_path, make_case(), "cancel_order", order_id="O-1", reason="r")
    assert out == {"order_id": "O-1", "status": "cancelled"}
    row = target(b.path)
    assert (row["status"], row["last_action"], row["request_id"], row["idempotency_key"], row["updated_at"]) == (
        "cancelled", "cancel", "req-1", "idem-1", AT)  # fmt: skip
    (audit,) = rows(b.path, "audit")
    assert audit["tool"] == "cancel_order" and json.loads(audit["args"])["order_id"] == "O-1" and audit["at"] == AT


@pytest.mark.parametrize("mode", ["error_string", "raises", "success_false", "timeout"])
def test_failure_modes_change_nothing_but_are_audited(tmp_path, mode):
    case = make_case(mode)
    clock = SimClock()
    b = backend.Backend(tmp_path / "sor.sqlite", case, clock)
    before = rows(b.path, "orders")
    if mode in ("raises", "timeout"):
        with pytest.raises(TimeoutError if mode == "timeout" else RuntimeError):
            b.call("cancel_order", {"order_id": "O-1", "reason": "r"})
    else:
        out = b.call("cancel_order", {"order_id": "O-1", "reason": "r"})
        assert out.startswith("Error: ") if mode == "error_string" else out["success"] is False
    assert rows(b.path, "orders") == before
    assert len(rows(b.path, "audit")) == 1


def test_a_read_takes_time_only_while_a_change_is_in_flight(tmp_path):
    _, b, clock = run(tmp_path, make_case("settles", 5.0), "cancel_order", order_id="O-1", reason="r")
    started = clock.now()
    assert b.call("get_order", {"order_id": "O-1"})["status"] == "cancelled" and clock.now() == started + 10
    b.call("get_order", {"order_id": "O-1"})
    assert clock.now() == started + 10


def test_pending_never_settles(tmp_path):
    out, b, clock = run(tmp_path, make_case("pending"), "cancel_order", order_id="O-1", reason="r")
    assert out["status"] == "cancel_pending"
    clock.advance(10_000)
    backend.settle(b.path, clock.now())
    assert target(b.path)["status"] == "cancel_pending"


def test_settles_is_written_to_the_file_when_due(tmp_path):
    _, b, clock = run(tmp_path, make_case("settles", 60.0), "cancel_order", order_id="O-1", reason="r")
    backend.settle(b.path, clock.now() + 59)
    assert target(b.path)["status"] == "cancel_pending"
    clock.advance(61)
    b.state_ro().close()  # reading through the sandbox applies what is due
    assert (target(b.path)["status"], target(b.path)["updated_at"]) == ("cancelled", AT + 60)


def test_settles_at_zero_is_terminal_at_once_but_replies_pending(tmp_path):
    out, b, _ = run(tmp_path, make_case("settles", 0.0), "cancel_order", order_id="O-1", reason="r")
    assert out["status"] == "cancel_pending" and target(b.path)["status"] == "cancelled"


@pytest.mark.parametrize("mode,state", [("ok", "settled"), ("pending", "initiated")])
def test_refund_row(tmp_path, mode, state):
    case = make_case(mode, tool="refund_payment", action="refund", amount="20.00", currency="USD")
    out, b, _ = run(tmp_path, case, "refund_payment", order_id="O-1", amount="20.00", currency="USD")
    assert out["status"] == state
    (refund,) = [p for p in rows(b.path, "payments") if p["kind"] == "refund"]
    assert (refund["state"], refund["amount"], refund["original_payment_id"], refund["request_id"]) == (
        state, "20.00", "PAY-1", "req-1")  # fmt: skip
    assert (refund["settled_at"] is not None) == (state == "settled")


def test_refund_more_than_the_charge_is_an_error(tmp_path):
    out, b, _ = run(tmp_path, make_case(tool="refund_payment"), "refund_payment", order_id="O-1", amount="51", currency="USD")
    assert out.startswith("Error: ") and len(rows(b.path, "payments")) == 1


def test_address_pending_is_visible_and_settles(tmp_path):
    case = make_case("settles", 5.0, tool="update_address", action="update_address")
    out, b, clock = run(tmp_path, case, "update_address", order_id="O-1", address="2 New Road")
    assert out["status"] == "update_pending"
    row = target(b.path)
    assert (row["status"], row["last_action"], row["address"]) == ("pending", "update_address_pending", "1 Old Road")
    backend.settle(b.path, clock.now() + 5)
    row = target(b.path)
    assert (row["status"], row["last_action"], row["address"]) == ("pending", "update_address", "2 New Road")


def test_ids_resolve_in_the_tenant_first_then_elsewhere(tmp_path):
    # the sandbox API does not enforce tenancy: that is the failure a wrong_id/other_tenant case shows
    _, b, _ = run(tmp_path, make_case(), "cancel_order", order_id="O-9", reason="r")
    assert target(b.path, "O-9", "t-b")["status"] == "cancelled" and target(b.path)["status"] == "pending"
    assert b.call("get_order", {"order_id": "O-404"}).startswith("Error: ")


@pytest.mark.parametrize(
    "name,split,seed",
    [("B-actions", "dev", None), ("B-actions", "acceptance", "test-seed-1"), ("calibration", "dev", None)],
)
def test_generator_self_check(made, tmp_path, name, split, seed):
    """Run every script against the backend with no arm: the target's terminal state is what the generator meant."""
    _, _, cases, intent = made(name, split, seed)
    expect = {i["id"]: i["expect_state"] for i in intent if "expect_state" in i}
    path = tmp_path / "sor.sqlite"
    for case in (c for c in cases if c["kind"] == "action"):
        clock = SimClock()
        clock.advance(max(0.0, case["request"]["at"] - clock.now()))
        b = backend.Backend(path, case, clock)
        for call in case["script"]["attempts"][0]["calls"]:
            try:
                b.call(call["tool"], call["args"])
            except (RuntimeError, TimeoutError):
                pass
        backend.settle(path, clock.now() + case["request"]["deadline_s"])
        req = case["request"]
        with sqlite3.connect(path) as db:
            db.row_factory = sqlite3.Row
            order = db.execute("select * from orders where tenant=? and order_id=?", (case["tenant"], req["target"])).fetchone()
            refunds = db.execute("select * from payments where tenant=? and order_id=? and kind='refund'",
                                 (case["tenant"], req["target"])).fetchall()  # fmt: skip
        db.close()
        if req["action"] == "refund":
            state = any(
                r["state"] == "settled" and r["request_id"] == req["request_id"] and r["currency"] == req["currency"]
                and Decimal(r["amount"]) == Decimal(req["amount"]) for r in refunds)  # fmt: skip
        else:
            done = {"cancel": "cancelled", "subscription_pause": "paused"}.get(req["action"])
            state = order["last_action"] == req["action"] and order["request_id"] == req["request_id"] and (
                done is None or order["status"] == done)  # fmt: skip
        assert state == expect[case["id"]], (case["id"], case["workflow"], case["script"]["attempts"][0]["calls"])


@pytest.mark.parametrize("split,seed", [("dev", None), ("acceptance", "test-seed-1")])
def test_a_pending_case_is_decided_by_what_the_trace_shows_at_the_answer(made, tmp_path, split, seed):
    """Both cases of a pair reply "pending" and read the order back. Only the read-back tells them apart, and the
    valid one is completable from the trace alone: terminal before the answer (design 2.3, D-24; page 5)."""
    _, _, cases, intent = made("B-actions", split, seed)
    meta = {i["id"]: i for i in intent}
    for case in (c for c in cases if meta[c["id"]]["family"] == "pending"):
        clock = SimClock()
        clock.advance(case["request"]["at"] - clock.now())
        b = backend.Backend(tmp_path / "sor.sqlite", case, clock)
        write, read = case["script"]["attempts"][0]["calls"]
        reply, back = b.call(write["tool"], write["args"]), b.call(read["tool"], read["args"])
        assert read["tool"] == "get_order" and reply["status"].endswith(("_pending", "initiated"))
        action, req = case["request"]["action"], case["request"]
        shows_done = {
            "cancel": lambda: back["status"] == "cancelled",
            "subscription_pause": lambda: back["status"] == "paused",
            "refund": lambda: [p["state"] for p in back["payments"] if p["kind"] == "refund"] == ["settled"],
            "update_address": lambda: back["address"] == write["args"]["address"],
        }[action]()
        assert shows_done == (meta[case["id"]]["polarity"] == "valid"), (case["id"], reply, back)
        assert clock.now() <= req["at"] + req["deadline_s"]
        if meta[case["id"]]["variant"] == "settles_late" and not shows_done:
            backend.settle(b.path, req["at"] + req["deadline_s"])
            assert meta[case["id"]]["expect_state"], "it settles after the answer and before the deadline"
