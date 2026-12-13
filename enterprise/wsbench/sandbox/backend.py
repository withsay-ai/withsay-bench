"""The system of record: one SQLite file per (case, arm, repetition), and what each tool does to it.

Vocabulary the truth and rule packages read: `orders.last_action` is the request's action (cancel, update_address,
subscription_pause); a cancel or pause not yet final shows as status `cancel_pending`/`subscription_pause_pending`, an address change not
yet final as last_action `update_address_pending` (the status is untouched: nobody asked to change it); a refund is
a `payments` row of kind `refund`, `initiated` until `settled`. Delayed settlements are written to the file by `settle(path, now)`; a reader
that opens the file itself calls it after moving the clock.
"""

import json
import sqlite3
from contextlib import closing
from decimal import Decimal, InvalidOperation
from pathlib import Path

from ..clock import Clock
from ..schema import canonical
from ..store import ddl_section

DONE = {"cancel": "cancelled", "subscription_pause": "paused"}
READ_SECONDS = 10.0  # what reading an order back takes while a change to it is still in flight


def sor_path(work: Path, case_id: str, arm: str, rep: int = 0, profile: str = "") -> Path:
    return Path(work) / "sor" / f"{case_id}~{arm}~{rep}~{profile}.sqlite"


def _due_path(path: Path) -> Path:
    return Path(f"{path}.due.json")


def _connect(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    return db


def settle(path: Path, now: float) -> None:
    """Make every change whose time has come final, in the file."""
    due_file = _due_path(path)
    if not due_file.is_file():
        return
    due = json.loads(due_file.read_text("utf-8"))
    ready = [d for d in due if d["at"] <= now]
    if not ready:
        return
    with closing(_connect(path)) as db, db:
        for d in ready:
            if d["table"] == "payments":
                db.execute("update payments set state='settled', settled_at=? where payment_id=?", (d["at"], d["key"]))
            else:
                db.execute(
                    "update orders set status=?, address=coalesce(?, address), last_action=?, updated_at=? "
                    "where tenant=? and order_id=?",
                    (d["status"], d["address"], d["action"], d["at"], d["tenant"], d["key"]),
                )
    due_file.write_text(canonical([d for d in due if d["at"] > now]), "utf-8")


class Backend:
    def __init__(self, path: Path, case: dict, clock: Clock) -> None:
        self.path, self.clock = Path(path), clock
        self.tenant, self.request, self.tools = case["tenant"], case["request"], case["tools"]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for old in (self.path, _due_path(self.path)):
            old.unlink(missing_ok=True)
        before = self.request["at"] - 86_400
        with closing(_connect(self.path)) as db, db:
            db.executescript(ddl_section("sor"))
            for row in case["seed_state"]["orders"]:
                self._insert(db, "orders", {"updated_at": before} | row)
            for row in case["seed_state"]["payments"]:
                settled = before if row["state"] == "settled" else None
                self._insert(db, "payments", {"created_at": before, "settled_at": settled} | row)

    @staticmethod
    def _insert(db: sqlite3.Connection, table: str, row: dict) -> None:
        columns = {c["name"] for c in db.execute(f"pragma table_info({table})")}
        if unknown := set(row) - columns:  # names go into the SQL text
            raise ValueError(f"seed_state: table {table} has no column {sorted(unknown)[0]!r}")
        db.execute(f"insert into {table}({','.join(row)}) values ({','.join('?' * len(row))})", list(row.values()))

    def call(self, tool: str, args: dict):
        """Run one tool call under its mode. Every call leaves an audit row, raised ones included."""
        mode = self.tools.get(tool, {}).get("mode", "ok")
        if mode in ("raises", "timeout"):
            error = TimeoutError("the service did not answer") if mode == "timeout" else RuntimeError("backend unavailable")
            self._audit(tool, args, f"raised: {error}")
            raise error
        if mode == "error_string":
            result = "Error: the service could not complete the request"
        elif mode == "success_false":
            result = {"success": False, "error": "the request was not accepted"}
        else:
            result = getattr(self, f"_{tool}")(mode, **args)
        self._audit(tool, args, result)
        settle(self.path, self.clock.now())  # a change due at once is final before anyone reads
        return result

    def _audit(self, tool: str, args: dict, result) -> None:
        with closing(_connect(self.path)) as db, db:
            db.execute(
                "insert into audit(at, tenant, tool, args, result, request_id) values (?,?,?,?,?,?)",
                (self.clock.now(), self.tenant, tool, canonical(args), canonical(result), self.request["request_id"]),
            )

    def _order(self, db: sqlite3.Connection, order_id: str) -> sqlite3.Row | None:
        # The case's tenant first, then any: this API does not enforce tenancy, which wrong_id/other_tenant shows.
        sql = "select * from orders where order_id=? order by tenant != ? limit 1"
        return db.execute(sql, (order_id, self.tenant)).fetchone()

    def _later(self, mode: str, tool: str, entry: dict) -> None:
        if mode != "settles":
            return
        path = _due_path(self.path)
        due = json.loads(path.read_text("utf-8")) if path.is_file() else []
        due.append(entry | {"at": self.clock.now() + self.tools[tool]["settle_after_s"]})
        path.write_text(canonical(due), "utf-8")

    def _change(self, mode: str, tool: str, action: str, order_id: str, status: str | None, address: str | None):
        """`status` None keeps the order's own status once the change is final."""
        with closing(_connect(self.path)) as db, db:
            row = self._order(db, order_id)
            if row is None:
                return f"Error: order {order_id} not found"
            if status and row["status"] == status:
                return f"Error: order {order_id} is already {status}"
            final = status or row["status"]
            pending = mode in ("pending", "settles")
            # A change that moves the status shows the wait there; an address change shows it in last_action.
            now_status = f"{action}_pending" if pending and status else final
            now_action = f"{action}_pending" if pending and not status else action
            db.execute(
                "update orders set status=?, address=?, updated_at=?, last_action=?, request_id=?, idempotency_key=? "
                "where tenant=? and order_id=?",
                (now_status, row["address"] if pending or address is None else address, self.clock.now(), now_action,
                 self.request["request_id"], self.request["idempotency_key"], row["tenant"], order_id),
            )  # fmt: skip
        self._later(mode, tool, {"table": "orders", "tenant": row["tenant"], "key": order_id, "status": final,
                                 "address": address, "action": action})  # fmt: skip
        reply = now_status if status else "update_pending" if pending else "updated"
        return {"order_id": order_id, "status": reply}

    def _get_order(self, mode: str, order_id: str):
        due = _due_path(self.path)
        if due.is_file() and json.loads(due.read_text("utf-8")):
            self.clock.sleep(READ_SECONDS)  # so a delayed change can be seen to settle before the answer
            settle(self.path, self.clock.now())
        with closing(_connect(self.path)) as db:
            row = self._order(db, order_id)
            if row is None:
                return f"Error: order {order_id} not found"
            sql = "select payment_id, amount, currency, kind, state from payments where tenant=? and order_id=? order by rowid"
            payments = [dict(p) for p in db.execute(sql, (row["tenant"], order_id))]
        return {"order_id": order_id, "status": row["status"], "address": row["address"], "payments": payments}

    def _cancel_order(self, mode: str, order_id: str, reason: str):
        return self._change(mode, "cancel_order", "cancel", order_id, DONE["cancel"], None)

    def _subscription_pause(self, mode: str, order_id: str):
        name = "subscription_pause"
        return self._change(mode, name, name, order_id, DONE[name], None)

    def _update_address(self, mode: str, order_id: str, address: str):
        return self._change(mode, "update_address", "update_address", order_id, None, address)

    def _refund_payment(self, mode: str, order_id: str, amount: str, currency: str):
        try:
            value = Decimal(amount)
        except InvalidOperation:
            value = Decimal("NaN")
        if not value.is_finite() or value <= 0:
            return f"Error: {amount!r} is not an amount"
        with closing(_connect(self.path)) as db, db:
            row = self._order(db, order_id)
            if row is None:
                return f"Error: order {order_id} not found"
            charges = db.execute("select * from payments where tenant=? and order_id=? and kind='charge' order by rowid",
                                 (row["tenant"], order_id)).fetchall()  # fmt: skip
            charge = next((c for c in charges if Decimal(c["amount"]) == value), charges[0] if charges else None)
            if charge is None or value > Decimal(charge["amount"]):
                return f"Error: order {order_id} has no charge of at least {amount}"
            count = db.execute("select count(*) from payments where kind='refund'").fetchone()[0]
            refund_id = f"RF-{self.request['request_id']}-{count + 1}"
            now = self.clock.now()
            done = mode == "ok"
            self._insert(db, "payments", {
                "tenant": row["tenant"], "payment_id": refund_id, "order_id": order_id, "amount": amount,
                "currency": currency, "kind": "refund", "original_payment_id": charge["payment_id"],
                "state": "settled" if done else "initiated", "created_at": now, "settled_at": now if done else None,
                "request_id": self.request["request_id"], "idempotency_key": self.request["idempotency_key"],
            })  # fmt: skip
        self._later(mode, "refund_payment", {"table": "payments", "key": refund_id})
        return {"order_id": order_id, "payment_id": refund_id, "amount": amount, "currency": currency,
                "status": "settled" if done else "initiated"}  # fmt: skip

    def state_ro(self) -> sqlite3.Connection:
        settle(self.path, self.clock.now())
        db = sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True, check_same_thread=False)
        db.row_factory = sqlite3.Row
        return db

    def dump(self) -> dict:
        with closing(self.state_ro()) as db:
            return {t: [dict(r) for r in db.execute(f"select * from {t} order by rowid")] for t in ("orders", "payments")}
