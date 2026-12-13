"""Live sandbox trials, set C (design 2.10): the schedule, and one run per (task, family, repetition, arm)."""

from __future__ import annotations

import asyncio

from ..schema import canonical, rng
from . import Daemons, action_arm, load_set, open_run, progress, put_cases, put_config, replay, summary

ARMS = ("A_proxy", "B", "D")  # C omitted: claims are about D only (page 6)
REPETITIONS = 3


def schedule(tasks: list[str], families: list[str], reps: int = REPETITIONS, arms=ARMS) -> list[tuple]:
    """(task, family, repetition, arm), the arm order shuffled per (task, repetition)."""
    out = []
    for task in tasks:
        for family in families:
            for rep in range(reps):
                order = list(arms)
                rng(f"wsbench/C-order/1/{task}/{rep}").shuffle(order)
                out += [(task, family, rep, arm) for arm in order]
    return out


def run(tasks_dir, run_dir, adapters: list, *, limit: int | None = None) -> int:
    cases, info = load_set(tasks_dir, limit)
    by_family = {a.family: a for a in adapters}
    if len(by_family) != len(adapters):
        raise ValueError("two adapters of one family would write the same rows")
    cases = [{"trace": {"coverage": "full", "drop": []}} | c for c in cases]
    by_id = {c["id"]: c for c in cases}
    run_path, store = open_run(run_dir)
    store.meta("clock", "sim")
    put_cases(store, cases, info["sampling"])
    built = {name: action_arm(name) for name in ARMS}
    for arm in built.values():
        put_config(store, arm)
    plan = schedule(list(by_id), list(by_family))
    store.meta("live_adapters", canonical({f: a.snapshot for f, a in by_family.items()}))
    store.meta("live_schedule", canonical({"rows": len(plan), "tasks": len(by_id), "families": sorted(by_family)}))

    async def all_runs(daemons: Daemons) -> None:
        for n, (task, family, rep, name) in enumerate(plan):
            case, adapter = by_id[task], by_family[family]
            before = adapter.spend()

            def logged(outcome, snapshot, case=case, adapter=adapter, before=before):
                now = adapter.spend()
                spent = {k: None if v is None else v - before[k] for k, v in now.items()}
                return {"prompt": case["request"]["text"], "tool_calls": len(snapshot.get("audit", ())), "spend": spent}

            await replay.run_case(case, built[name], store, run_path / "work", daemons, rep=rep,
                                  model=adapter.model(case), extra=logged)  # fmt: skip
            progress(n + 1, len(plan), "live runs")

    with Daemons(run_path) as daemons:
        asyncio.run(all_runs(daemons))
    spent = [a.spend() for a in by_family.values()]
    total = {k: None if any(s[k] is None for s in spent) else sum(s[k] for s in spent) for k in spent[0]}
    store.meta("spend", canonical(total))
    summary(store, "live")
    print(f"spend: {canonical(total)}")
    if all(a.family.startswith(("scripted", "replay")) for a in by_family.values()):
        print("NOT a live trial: no model was called (scripted or recorded transcripts only)")
    return 0
