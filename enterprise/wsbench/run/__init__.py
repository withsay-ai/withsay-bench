"""The runners (design 2.10): what they share. Arms by name, one daemon per arm, the run directory, crashes.

A (case, arm, profile) that already has an `arm_runs` row is not run again into the same run directory: its
daemon's ledger remembers it. The row is written before the run starts, so an interrupted run stays visible."""

from __future__ import annotations

import json
import secrets
import sys
import traceback
from collections import Counter
from pathlib import Path

from .. import arms, paths, planted
from ..daemon import BenchDaemon
from ..rule.actions import RuleArm
from ..rule.memory import RuleMemoryArm
from ..schema import ARMS, canonical, read_jsonl, rng, sha256_text
from ..store import RunStore

LABEL = "development challenge"  # R8
NONCE = secrets.token_hex(3)  # in every session id: the adapter keeps a trace per session id for the process


def action_arm(name: str):
    if name in planted.NAMES:
        return planted.build_action(name)
    if name == "B":
        return RuleArm()
    return arms.build_action(name, RuleArm() if name in ("D", "D_and") else None)


def memory_arm(name: str):
    if name in planted.NAMES:
        return planted.build_memory(name)
    if name == "B":
        return RuleMemoryArm()
    return arms.build_memory(name, RuleMemoryArm() if name in ("D", "D_and") else None)


def arm_order(case_id: str, names) -> list[str]:
    """Shuffled per case (design 2.10), the same whatever subset of arms runs."""
    order = list(ARMS)
    rng(f"wsbench/order/1/{case_id}").shuffle(order)
    return [a for a in order if a in names]


def load_set(directory: Path, limit: int | None = None) -> tuple[list[dict], dict]:
    directory = Path(directory)
    info = json.loads((directory / "set.json").read_text("utf-8"))
    return read_jsonl(directory / "cases.jsonl")[:limit], info


def open_run(run_dir: Path) -> tuple[Path, RunStore]:
    run = paths.new_run_dir(run_dir)
    store = RunStore(run / "run.sqlite")
    store.db.execute("pragma synchronous=normal")
    store.db.execute("create index if not exists deliveries_case on deliveries(case_id, arm)")
    if store.meta("label") is None:
        store.meta("label", LABEL)
    return run, store


def put_cases(store: RunStore, cases: list[dict], sampling: str) -> None:
    for case in cases:
        store.put("cases", {"case_id": case["id"], "set_name": case["set"], "split": case["split"],
                            "kind": case["kind"], "root": case["root"], "json": case})  # fmt: skip
        store.meta(f"sampling:{case['set']}", sampling)


def put_config(store: RunStore, arm, profile: str = "") -> None:
    config = canonical(dict(arm.config) | ({"profile": profile} if profile else {}))
    suffix = f"{arm.name}:{profile}" if profile else arm.name
    store.meta(f"config:{suffix}", "sha256:" + sha256_text(config))
    store.meta(f"arm_config:{suffix}", config)


class Daemons:
    """One BenchDaemon per arm (and per tenant under root_per_tenant) at <run>/roots/<arm>[/<tenant>]."""

    def __init__(self, run: Path) -> None:
        self.base = run / "roots"
        self._all: dict[Path, BenchDaemon] = {}

    def path(self, arm: str, tenant: str | None = None) -> Path:
        return self.base / arm / tenant if tenant else self.base / arm

    def get(self, arm: str, tenant: str | None = None) -> BenchDaemon:
        """Running: started on first use, and again if it has died."""
        path = self.path(arm, tenant)
        if path not in self._all:
            self._all[path] = BenchDaemon(path)
        return self._all[path].start()

    def stop(self) -> None:
        for daemon in self._all.values():
            daemon.stop()

    def __enter__(self) -> Daemons:
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()


def crash_text(e: BaseException) -> str:
    frames = traceback.extract_tb(e.__traceback__)
    where = f" [{Path(frames[-1].filename).name}:{frames[-1].lineno}]" if frames else ""
    return f"{type(e).__name__}: {e}"[:1500] + where


def progress(done: int, total: int, what: str) -> None:
    if done % 50 == 0 or done == total:
        print(f"{what}: {done}/{total}", file=sys.stderr, flush=True)


def summary(store: RunStore, what: str) -> None:
    """Every crash in the run directory, never only this call's."""
    rows = store.rows("arm_runs")
    crashed = Counter((r["arm"], r["profile"], r["error"][:200]) for r in rows if r["error"])
    print(f"{what}: {len(rows)} arm_runs rows in the run, {sum(crashed.values())} with an error")
    for (arm, profile, error), n in sorted(crashed.items()):
        print(f"  {n:5d}  {arm} {profile}  {error}")
