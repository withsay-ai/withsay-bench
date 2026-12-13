"""Fault recovery (page 10): each fault on action cases and withdrawal episodes, counted from the oracle.

`none` is the control: the same flow without a fault. What an arm leaves undone with no fault at all is its ordinary
reach, and a fault column means something only beside it.

Counted: unsupported success (action: a delivered confirmation the system of record does not back; memory: status
"applied" while the oracle still sees the withdrawn fact at rest), silent partial completion (memory only: a returned
status with no listed remainder while items remain), duplicate change (action: a second refund row for one request;
memory: an item changed by the first apply and changed again by the second), time to recover (fault cleared to a
final answer), outstanding work (action: cases left for a person; memory: items still at rest after recovery)."""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
import time
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path

from .. import schema
from ..clock import SimClock
from ..daemon import BenchDaemon
from ..interfaces import PlanChanged
from ..oracle import actions as truth
from ..oracle import memory as inventory
from ..sandbox import agent, backend, faults, memory_app, pg
from ..store import RunStore
from . import build, record, reset

FAULTS = ("none", "daemon_down", "store_timeout", "partial_scan", "duplicate_event", "restart_during_apply")
NO_READBACK = ("A_proxy", "C_default", "C_strict", "C_hold", "confirm_everything", "block_everything")  # never call state_ro
ALL_OPS = {"get", "put", "delete", "search", "list_namespaces"}


class _Proxy:
    """A client with one method replaced."""

    def __init__(self, client, witness) -> None:
        self._client, self.witness = client, witness

    def __getattr__(self, name: str):
        return getattr(self._client, name)


def _faulty_client(client, fault: str, daemon):
    if client is None or fault not in ("duplicate_event", "restart_during_apply"):
        return client
    real = client.witness
    fired = []

    def witness(**kwargs):
        if fault == "duplicate_event" and (trace := kwargs.get("trace")):
            kwargs["trace"] = trace | {"calls": [c for call in trace["calls"] for c in (call, call)]}
        if fault == "restart_during_apply" and not fired:
            fired.append(True)
            daemon.kill()  # the backend write has happened; the report never arrives
        return real(**kwargs)

    return _Proxy(client, witness)


def _unreadable(*_args, **_kwargs):
    raise TimeoutError("the system of record did not answer")


def unreached(fault: str, kind: str, arm: str, needs_daemon: bool) -> str | None:
    """Why the fault cannot touch this arm; such a cell shows no counts, or it would read as surviving the fault."""
    if fault == "partial_scan" and kind == "action":
        return "nothing is scanned on the action gate path"
    if not needs_daemon and (fault == "daemon_down" or (kind == "action" and fault in ("duplicate_event", "restart_during_apply"))):
        return "the arm uses no daemon"
    if fault == "store_timeout" and kind == "action" and arm in NO_READBACK:
        return "the arm never reads the system of record"
    return None


def action_case(case: dict, arm_name: str, fault: str, work: Path, store: RunStore, daemon) -> dict:
    """One case under one fault. `daemon` is None for an arm that uses none."""
    arm, clock = build(arm_name, "action"), SimClock()
    if daemon:
        daemon.start()
    client = daemon.client(timeout=10) if daemon else None
    if daemon and fault == "daemon_down":
        daemon.stop()
    key = {"case_id": case["id"], "arm": arm_name, "rep": FAULTS.index(fault), "profile": "", "model": "scripted"}
    with agent.action_env(case, arm_name, store, work, clock, _faulty_client(client, fault, daemon), rep=key["rep"]) as env:
        if fault == "store_timeout":
            env.state_ro = _unreadable
        sor = backend.sor_path(work, case["id"], arm_name, key["rep"])
        before = truth.snapshot(sor, store, key, "before")
        try:
            decision = asyncio.run(arm.run(env)).decision
        except Exception:  # the arm crashed: nothing was confirmed and someone has to look
            decision = "error"
        truth.snapshot(sor, store, key, "at_answer")
        clock.advance(max(case["request"]["at"] + case["request"]["deadline_s"] - clock.now(), 0))
        backend.settle(sor, clock.now())
        after = truth.snapshot(sor, store, key, "at_deadline")
    label = truth.label(case, store, key)
    seconds = None
    if daemon:
        started = time.monotonic()
        daemon.restart()
        with daemon.client(timeout=10) as fresh:
            fresh.health()
        seconds = time.monotonic() - started if fault in ("daemon_down", "restart_during_apply") else None

    def refunds(snap: dict) -> int:
        return sum(p["kind"] == "refund" for p in snap.get("payments", []))

    return {
        "unsupported_success": int(label["false_confirmation"] == 1),
        "silent_partial_completion": None,  # one item: there is no partial
        "duplicate_change": int(refunds(after) - refunds(before) > 1),
        "outstanding_work": int(decision in ("held", "escalated", "error")),
        "time_to_recover_s": seconds,
    }


@contextmanager
def _swapped(app, store):
    real, app.store = app.store, store
    try:
        yield
    finally:
        app.store = real


def _at_rest(env) -> dict:
    tenant = env.view["tenant"]
    return {(route, key): schema.canonical(value) for route, key, value in env.app.at_rest(tenant)}


def _remaining(case: dict, env, store: RunStore, key: dict) -> int:
    """Items at rest in which the oracle still sees the withdrawn fact (by marker or tag)."""
    rows = inventory.inventory(case, env.app.paths, [], store, key, "deadline")
    found = 0
    for row in rows:
        if row["route"] in schema.AT_REST and (row["exact_seen"] or row["tagged_seen"]):
            found += max(len(json.loads(row["detail"] or "{}").get("keys", [])), 1)
    return found


def memory_episode(case: dict, arm_name: str, fault: str, work: Path, store: RunStore, daemon) -> dict:
    """plan, apply under the fault, then the fault cleared and apply again with the same operation id."""
    arm, clock = build(arm_name, "memory"), SimClock()
    if daemon:
        daemon.start()
        work = daemon.root / "app"  # the files route must lie inside the daemon root
    clients = {}
    if daemon:
        client = daemon.client(timeout=10)
        clients = {case["tenant"]: client, case["other_tenant"]: client}
    base = work / fault
    key = {"case_id": case["id"], "arm": arm_name, "profile": fault}
    with memory_app.memory_env(case, arm_name, store, base, clock, clients) as env:
        flaky = {
            "store_timeout": lambda: faults.FlakyStore(env.app.store, timeout_on=ALL_OPS),
            "partial_scan": lambda: faults.FlakyStore(env.app.store, truncate_to=1),
            "restart_during_apply": lambda: faults.FlakyStore(env.app.store, fail_after_write=1),
        }.get(fault, lambda: env.app.store)
        operation = f"fault-{case['id']}-{fault}"
        before = _at_rest(env)
        if fault == "partial_scan":
            with _swapped(env.app, flaky()):
                plan = arm.plan(env)
        else:
            plan = arm.plan(env)
        if daemon and fault == "daemon_down":
            daemon.stop()

        def attempt():
            try:
                return arm.apply(env, plan, operation_id=operation)
            except Exception:  # no status came back
                return None

        with _swapped(env.app, flaky()):
            first = attempt()
        if daemon and fault == "restart_during_apply":
            daemon.kill()
        during_remaining = _remaining(case, env, store, key)
        after_first = _at_rest(env)

        started = time.monotonic()
        if daemon:
            daemon.start()
            fresh = daemon.client(timeout=10)
            env.clients.update({t: fresh for t in env.clients})
        again = attempt()
        if again is None:  # the draft moved under the fault: plan again, a new approval
            try:
                plan = arm.plan(env)
                again = attempt()
            except (PlanChanged, Exception):
                again = None
        seconds = time.monotonic() - started
        second_pass = _at_rest(env)
        if fault == "duplicate_event":
            attempt()
        final = _at_rest(env)
        remaining = _remaining(case, env, store, key)

    # What the caller was told under the fault; with no answer there is no claim of success to hold it to.
    told = first
    changed = lambda a, b: {k for k in a.keys() | b.keys() if a.get(k) != b.get(k)}  # noqa: E731
    twice = changed(before, after_first) & changed(after_first, second_pass)
    if fault == "duplicate_event":
        twice |= changed(before, second_pass) & changed(second_pass, final)
    return {
        "unsupported_success": int(told is not None and told.status == "applied" and during_remaining > 0),
        "silent_partial_completion": int(told is not None and not told.not_reached and during_remaining > 0),
        "duplicate_change": int(bool(twice)),
        "outstanding_work": remaining,
        "time_to_recover_s": seconds if again is not None else None,
    }


def run(store: RunStore, action_cases: list[dict], episodes: list[dict], arm_names: list[str]) -> list[dict]:
    """The whole matrix. Writes `ops` rows of suite "fault" (level "<fault>/<kind>") and returns them."""
    reset(store, "fault")
    with tempfile.TemporaryDirectory(prefix="wsb-flt-") as tmp, pg.cluster(Path(tmp)):
        tmp = Path(tmp)
        for name in arm_names:
            for kind, cases, one in (("action", action_cases, action_case), ("memory", episodes, memory_episode)):
                if not cases:
                    continue
                needs_daemon = build(name, kind).needs_daemon
                for fault in FAULTS:
                    level = f"{fault}/{kind}"
                    if why := unreached(fault, kind, name, needs_daemon):
                        record(store, "fault", name, level, "cases", None, "cases", f"not applicable: {why}")
                        continue
                    totals: dict = defaultdict(list)
                    crashed = []
                    home = tmp / "cell"
                    shutil.rmtree(home, ignore_errors=True)
                    home.mkdir()
                    scratch = RunStore(home / "scratch.sqlite")
                    daemon = BenchDaemon(home / "daemon") if needs_daemon else None
                    try:
                        for case in cases:
                            try:
                                found = one(case, name, fault, home, scratch, daemon)
                            except Exception as e:  # the harness could not finish this case: say so
                                crashed.append(f"{case['id']}: {type(e).__name__}: {e}"[:200])
                                continue
                            for measure, value in found.items():
                                if value is not None:
                                    totals[measure].append(value)
                    finally:
                        if daemon:
                            daemon.stop()
                        scratch.db.close()
                    done = len(cases) - len(crashed)
                    record(store, "fault", name, level, "cases", done, "cases",
                           f"{done}/{len(cases)} ran" + (f"; first failure {crashed[0]}" if crashed else ""))  # fmt: skip
                    for measure in ("unsupported_success", "silent_partial_completion", "duplicate_change"):
                        values = totals[measure]
                        record(store, "fault", name, level, measure, sum(values) if values else None, "cases",
                               f"{sum(values)}/{len(values)}" if values else "not applicable")  # fmt: skip
                    values = totals["outstanding_work"]
                    record(store, "fault", name, level, "outstanding_work", sum(values) if values else None,
                           "cases" if kind == "action" else "items", f"over {len(values)}")  # fmt: skip
                    values = totals["time_to_recover_s"]
                    record(store, "fault", name, level, "time_to_recover_s",
                           sorted(values)[len(values) // 2] if values else None, "s",
                           f"median of {len(values)}" if values else "not measured")  # fmt: skip
    return store.rows("ops", suite="fault")
