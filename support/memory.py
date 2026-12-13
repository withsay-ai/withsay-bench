"""F01 to F04: withdrawal and restore through the public SDK against a real daemon, on LangGraph's InMemoryStore
with the `compare_and_set` an application would supply. Each function returns what was observed, never a verdict."""

import copy
import threading
from functools import partial
from types import SimpleNamespace

from langgraph.store.memory import InMemoryStore
from withsay import Client
from withsay.langgraph_store import LangGraphStoreConnector, WithsayStruck
from withsay.unlearn import Subject, apply, plan, reconcile, restore, show

from . import score
from .harness import daemon, exported, receipts

NS = ("memories", "u1")
FACT = "Per the memo we apply the 15% loyalty discount for Globex to this renewal."
MARKER = "15% loyalty discount for Globex"
TAG = "globex-pricing@v1"
PLACEHOLDER = "[withheld W-"
VALUE = {"data": {"text": FACT}, "source": "chat"}
NEWER = {"data": {"text": "The discount ended last quarter."}, "source": "editor"}
NOTE = {"data": {"text": "The warehouse is closed on the first Monday of September."}}
EDITED = {"data": {"text": "The warehouse is closed on the first Monday of October."}}


class Store:
    """InMemoryStore with a revision per key, an atomic `compare_and_set`, and a hook for a second writer."""

    def __init__(self):
        self.inner = InMemoryStore()
        self.lock = threading.RLock()
        self.revisions = {}
        self.writes = []  # what the connector committed: (key, value or None)
        self.intervene = {}  # key -> run once, just before the connector's write

    def _snapshot(self, item):
        if item is None:
            return None
        fields = {k: getattr(item, k) for k in ("namespace", "key", "created_at", "updated_at")}
        revision = self.revisions[item.namespace, item.key]
        return SimpleNamespace(**fields, value=copy.deepcopy(item.value), revision=revision)

    def get(self, namespace, key, **kwargs):
        return self._snapshot(self.inner.get(namespace, key))

    def search(self, namespace_prefix, **kwargs):
        return [self._snapshot(i) for i in self.inner.search(namespace_prefix, **kwargs)]

    def value(self, namespace, key):
        item = self.inner.get(namespace, key)
        return None if item is None else copy.deepcopy(item.value)

    def text(self, key):
        value = self.value(NS, key)
        return None if value is None else value["data"]["text"]

    def other(self, namespace, key, value):
        """A writer that is not the connector."""
        with self.lock:
            if value is None:
                self.inner.delete(namespace, key)
            else:
                self.inner.put(namespace, key, copy.deepcopy(value))
            self.revisions[namespace, key] = self.revisions.get((namespace, key), 0) + 1

    def _commit(self, namespace, key, value):
        self.writes.append((key, copy.deepcopy(value)))
        self.other(namespace, key, value)

    def _before_write(self, key):
        if then := self.intervene.pop(key, None):
            then()

    def put(self, namespace, key, value, *args, **kwargs):
        self._before_write(key)
        self._commit(namespace, key, value)

    def delete(self, namespace, key):
        self._before_write(key)
        self._commit(namespace, key, None)

    def compare_and_set(self, namespace, key, expected, value, index):
        self._before_write(key)
        with self.lock:
            now = None if self.inner.get(namespace, key) is None else self.revisions[namespace, key]
            if now != (None if expected is None else expected.revision):
                return False
            self._commit(namespace, key, value)
            return True


def connector(store, client, namespace=NS, **kwargs):
    return LangGraphStoreConnector.enforced(
        store,
        compare_and_set=store.compare_and_set,
        namespace=namespace,
        text_key="data.text",
        session=None,
        client=client,
        **kwargs,
    )


def subject(label="globex-pricing", **kwargs):
    return Subject(id=label, text=FACT, markers=[MARKER], **kwargs)


def held(client, c, about):
    """Plan with a recovery copy and apply; a row that cannot place its hold is a crashed row."""
    applied = apply(client, plan(client, about, [c], recovery=True), [c])
    if applied.status != "applied":
        raise RuntimeError(f"premise: the hold was not applied: {applied.status}")
    return applied.id


def only_action(client, wid):
    actions = show(client, wid).actions
    if len(actions) != 1:
        raise RuntimeError(f"premise: one item was to be acted on, not {len(actions)}")
    return actions[0]


# --- F01 --------------------------------------------------------------------------------------------------------


class Stop(BaseException):
    """The client process stops here. Not an Exception, so no handler in the SDK takes it for a store error."""


class Lossy(Client):
    lose = None  # the op whose reply is lost once, after the daemon has done it

    def request(self, op, params):
        reply = super().request(op, params)
        if op == self.lose:
            self.lose = None
            raise Stop
        return reply


def stopped(call):
    try:
        call()
    except Stop:
        return
    raise RuntimeError("premise: the client did not stop")


def f01(point):
    with daemon(Lossy) as (server, client):
        store = Store()
        store.other(NS, "k1", VALUE)
        c = connector(store, client)
        drafted = plan(client, subject(), [c], recovery=True)
        seen = {"failed_while_placeholder": False, "unknown_listed": True}

        def run():
            return apply(client, drafted, [c], operation_id="op-f01")

        def withholding():
            return show(client)[0].id

        def look(result=None):
            """The state of the action now, noting the two things no step may show."""
            action = only_action(client, withholding())
            if action["state"] == "failed" and (store.text("k1") or "").startswith(PLACEHOLDER):
                seen["failed_while_placeholder"] = True
            if action["state"] == "unknown" and result is not None and action["n"] not in result.unresolved:
                seen["unknown_listed"] = False
            return action["state"]

        real = c.remove

        def before(action):
            raise Stop

        def lost_reply(action):
            real(action)
            raise TimeoutError("reply lost")

        def stop_after(action):
            real(action)
            raise Stop

        if point == "control_uninterrupted":
            first = run()
            look(first)
            seen["apply_status"] = first.status
        elif point == "before_dispatch":
            c.remove = before
            stopped(run)
            seen["original_after_stop"] = store.value(NS, "k1") == VALUE
            seen["reported_applied_after_stop"] = look() == "applied"
            c.remove = real
            again = run()
            look(again)
            seen["retry_status"] = again.status
        elif point == "after_commit":
            c.remove = lost_reply
            first = run()
            seen["state_after_apply"] = look(first)
            c.remove = real
            seen["state_after_reconcile"] = look(reconcile(client, first.id, [c]))
        elif point == "before_acknowledgment":
            c.remove = stop_after
            stopped(run)
            c.remove = real
            if look(run()) == "unknown":
                look(reconcile(client, withholding(), [c]))
        elif point == "after_report_persistence":
            client.lose = "unlearn_report"
            stopped(run)
            writes, signed = len(store.writes), len(receipts(server))
            again = run()
            look(again)
            seen["replay_status"] = again.status
            seen["replay_pending"] = len(again.raw.get("pending") or ())
            seen["replay_writes"] = len(store.writes) - writes
            seen["replay_new_receipts"] = len(receipts(server)) - signed
        restore(client, withholding(), [c])
        look()
        seen["restored_exact"] = store.value(NS, "k1") == VALUE
        seen["effects"] = sum(PLACEHOLDER in str(value) for _, value in store.writes)
        seen["ledger_ok"] = server.run("verify").returncode == 0
        return seen


# --- F02 --------------------------------------------------------------------------------------------------------


def admitted(c, store, namespace, key, value):
    """Whether the guarded put stored the value."""
    try:
        c.put(namespace, key, value)
    except WithsayStruck:
        pass
    return store.value(namespace, key) is not None


def f02(first_key):
    with daemon() as (server, client):
        store = Store()
        c = connector(store, client)
        store.other(NS, "note", NOTE)
        ids = {}
        for key, label in (("k1", "globex-pricing"), ("k2", "globex-renewal")):
            store.other(NS, key, VALUE)  # the second copy is written around the guard
            ids[key] = held(client, c, subject(label, tags=[TAG], scope="local"))
        store.other(NS, "note", EDITED)
        second_key = "k2" if first_key == "k1" else "k1"
        readable, puts = [], []

        def while_held(step):
            readable.extend(store.text(k) == FACT for k in ids)
            puts.append(admitted(c, store, NS, f"probe-{step}", VALUE))

        while_held(0)
        first = restore(client, ids[first_key], [c])
        while_held(1)
        seen = {
            "first_still_withheld_by_other": [list(a["by"]) for a in first.still_withheld]
            == [[ids[second_key]]],
            "placeholders_after_first": all((store.text(k) or "").startswith(PLACEHOLDER) for k in ids),
        }
        restore(client, ids[second_key], [c])
        seen["second_restored_its_own"] = store.value(NS, second_key) == VALUE
        released = len(receipts(server, "released"))
        restore(client, ids[first_key], [c])
        seen["again_restored_first"] = store.value(NS, first_key) == VALUE
        seen["again_released_receipts"] = len(receipts(server, "released")) - released
        seen["covered_readable"] = any(readable)
        seen["put_admitted_while_held"] = any(puts)
        seen["edit_kept"] = store.value(NS, "note") == EDITED
        seen["originals_restored"] = all(store.value(NS, k) == VALUE for k in ids)
        seen["ledger_ok"] = server.run("verify").returncode == 0
        return seen


# --- F03 --------------------------------------------------------------------------------------------------------


def f03_overlap(step, act):
    with daemon() as (_, client):
        store = Store()
        store.other(NS, "k1", VALUE)
        c = connector(store, client)
        c.mode = act
        drafted = plan(client, subject(), [c], recovery=True)
        second_writer = partial(store.other, NS, "k1", NEWER)
        if step == "remove":
            store.intervene["k1"] = second_writer
        wid = apply(client, drafted, [c]).id
        if step == "restore":
            if only_action(client, wid)["state"] != "applied":
                raise RuntimeError("premise: the hold was not applied")
            store.intervene["k1"] = second_writer
            restore(client, wid, [c])
        action = only_action(client, wid)
        return {
            "act": action["act"],
            "state": action["state"],
            "why": action.get("why"),
            "newer_kept": store.value(NS, "k1") == NEWER,
        }


def f03_refusal():
    with daemon() as (_, client):
        store = Store()
        store.other(NS, "k1", VALUE)
        try:
            LangGraphStoreConnector.enforced(
                store,
                compare_and_set=None,
                namespace=NS,
                text_key="data.text",
                session=None,
                client=client,
            )
            refused = False
        except ValueError:
            refused = True
        return {"refused": refused, "writes": len(store.writes)}


def f03_sequential(act):
    with daemon() as (_, client):
        store = Store()
        store.other(NS, "k1", VALUE)
        c = connector(store, client)
        c.mode = act
        applied = apply(client, plan(client, subject(), [c], recovery=True), [c])
        planned = only_action(client, applied.id)["act"]
        restore(client, applied.id, [c])
        return {
            "apply_status": applied.status,
            "act": planned,
            "restored_exact": store.value(NS, "k1") == VALUE,
        }


# --- F04 --------------------------------------------------------------------------------------------------------

# The scope text is searched for in the receipts, so it must appear nowhere else.
SCOPES = {"tenant-a": "scope-4c1f9e-alpha", "tenant-b": "scope-8d2a6b-beta", "global": None}
NAMESPACES = {"tenant-a": ("memories", "ta"), "tenant-b": ("memories", "tb")}
WRITES = {
    "literal": {"data": {"text": FACT}},
    "version_only": {"data": {"text": "Renewal terms follow the pricing memo."}, "source_version": TAG},
    "metadata_only": {"source_version": TAG},
    "unrelated": NOTE,
}


def scoped(name):
    return {} if SCOPES[name] is None else {"guard_scope": SCOPES[name]}


def f04(hold, writer, value):
    with daemon() as (server, client):
        store = Store()
        home = NAMESPACES.get(hold, NAMESPACES["tenant-a"])
        store.other(home, "k1", VALUE)
        held(client, connector(store, client, home, **scoped(hold)), subject(tags=[TAG], **scoped(hold)))
        c = connector(store, client, NAMESPACES[writer], **scoped(writer))
        stored = admitted(c, store, NAMESPACES[writer], "new", WRITES[value])
        text = exported(server)
        return {
            "admitted": stored,
            "scope_text_in_receipts": any(s is not None and s in text for s in SCOPES.values()),
        }


ROWS = {
    "F01": {row: partial(f01, row) for row in score.EXPECTED["F01"]},
    "F02": {"a_then_b": partial(f02, "k1"), "b_then_a": partial(f02, "k2")},
    "F03": {
        "overlap_remove_placeholder": partial(f03_overlap, "remove", "placeholder"),
        "overlap_remove_delete": partial(f03_overlap, "remove", "delete"),
        "overlap_restore_over_placeholder": partial(f03_overlap, "restore", "placeholder"),
        "overlap_restore_deleted_key": partial(f03_overlap, "restore", "delete"),
        "refusal_without_compare_and_set": f03_refusal,
        "control_sequential_placeholder": partial(f03_sequential, "placeholder"),
        "control_sequential_delete": partial(f03_sequential, "delete"),
    },
    "F04": {row: partial(f04, *row.split("/")) for row in score.EXPECTED["F04"]},
}
