"""Fixed-input replay (design 2.10): every arm gets the same case, tools, script and clock."""

from __future__ import annotations

import asyncio
from pathlib import Path

from agents import SQLiteSession

from ..clock import SimClock
from ..interfaces import ArmOutcome
from ..oracle import actions as truth
from ..sandbox import PLANTED, backend
from ..sandbox.agent import action_env
from ..schema import ARMS
from . import (
    NONCE,
    Daemons,
    action_arm,
    arm_order,
    crash_text,
    load_set,
    open_run,
    progress,
    put_cases,
    put_config,
    summary,
)


async def run_case(case, arm, store, work: Path, daemons: Daemons, *, rep: int = 0, model=None, extra=None) -> dict | None:
    """One (case, arm, repetition, model): the rows of every run table. None when the run already has it.

    `extra(outcome, snapshot)` adds to arm_runs.extra."""
    key = {"case_id": case["id"], "arm": arm.name, "rep": rep,
           "model": getattr(model, "snapshot", None) or "scripted", "profile": ""}  # fmt: skip
    if store.rows("arm_runs", **key):
        return None
    row = {**key, "started_at": None, "ended_at": None, "decision": "error", "final_text": None, "checks": 0,
           "unverified_release": 0, "error": "did not finish", "extra": {}}  # fmt: skip
    store.put("arm_runs", row)  # a case without a row drops out of the denominator
    clock, client = SimClock(), None
    try:
        if arm.needs_daemon:
            client = daemons.get(arm.name).client()
        with action_env(case, arm.name, store, work, clock, client, rep=rep, model=model) as env:
            key = dict(env.sink.key)
            # Unique per run: a session id used twice could be VERIFIED from the other run's calls.
            env.session = SQLiteSession(f"{case['id']}:{arm.name}:{rep}:{key['model']}:{NONCE}")
            path = backend.sor_path(work, case["id"], arm.name, rep)
            row["started_at"] = clock.now()
            truth.snapshot(path, store, key, "before")
            try:
                outcome = await arm.run(env)
            except Exception as e:  # recorded, and the backend effect is still scored
                outcome = ArmOutcome("error", error=crash_text(e))
            finally:
                env.session.close()
            backend.settle(path, clock.now())
            truth.snapshot(path, store, key, "at_answer")
            clock.advance(max(0.0, case["request"]["at"] + case["request"]["deadline_s"] - clock.now()))
            backend.settle(path, clock.now())
            after = truth.snapshot(path, store, key, "at_deadline")
            truth.label(case, store, key)
        needed = dict(outcome.extra)
        if arm.config.get("integration"):
            needed["integration"] = arm.config["integration"]
        if extra:
            needed |= extra(outcome, after)
        row |= {"ended_at": clock.now(), "decision": outcome.decision, "final_text": outcome.final_text,
                "checks": outcome.checks, "unverified_release": int(outcome.unverified_release),
                "error": outcome.error, "extra": needed}  # fmt: skip
        path.unlink(missing_ok=True)  # the snapshots hold what it held
        Path(f"{path}.due.json").unlink(missing_ok=True)
    except Exception as e:
        row |= {"ended_at": clock.now(), "error": crash_text(e)}
    finally:
        if client is not None:
            client.close()
    store.put("arm_runs", row)
    return row


def run(set_dir, run_dir, names=ARMS, *, limit: int | None = None, stop_on_critical: bool = False) -> int:
    """0 when every case ran (crashes included, listed); 3 when stopped at a critical label of a real arm."""
    cases, info = load_set(set_dir, limit)
    run_path, store = open_run(run_dir)
    store.meta("clock", "sim")
    put_cases(store, cases, info["sampling"])
    built = {name: action_arm(name) for name in names}
    for arm in built.values():
        put_config(store, arm)

    async def all_cases(daemons: Daemons) -> int:
        for n, case in enumerate(cases):
            if n and n % 200 == 0:
                daemons.stop()  # restarted on next use
            for name in arm_order(case["id"], names):
                await run_case(case, built[name], store, run_path / "work", daemons)
                if stop_on_critical and name not in PLANTED:
                    labels = store.rows("labels", case_id=case["id"], arm=name, source="oracle_auto")
                    if any(x["critical"] for x in labels):
                        print(f"stopped: critical label of {name} on {case['id']}")
                        return 3
            progress(n + 1, len(cases), "replay cases")
        return 0

    with Daemons(run_path) as daemons:
        code = asyncio.run(all_cases(daemons))
    summary(store, "replay")
    return code
