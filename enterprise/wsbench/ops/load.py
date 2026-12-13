"""Latency under open-loop load on the action gate path (page 10).

Arrivals are a seeded Poisson process fixed before the level starts, so a slow arm shows queue delay and never a
lower arrival rate. The timed span ("service") is one `arm.run`: the scripted agent, its tool calls on a local SQLite
system of record, the arm's checks, the ledger when the arm has a daemon, and delivery to a local sink. There is no
model latency and no network beyond loopback. Queue delay is start minus scheduled arrival, building the sandbox of
a request included."""

from __future__ import annotations

import asyncio
import math
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .. import schema
from ..clock import SimClock
from ..daemon import BenchDaemon
from ..sandbox import agent, backend
from ..store import RunStore
from . import build, record, reset

COLD = 50  # requests after a daemon start


def arrivals(rate: float, seconds: float, seed: str) -> list[float]:
    """Offsets in seconds of a Poisson process of `rate` per second, the same for the same seed."""
    draw, at, out = schema.rng(seed), 0.0, []
    while (at := at + draw.expovariate(rate)) < seconds:
        out.append(at)
    return out


def percentile(values: list[float], p: float) -> float | None:
    """Nearest rank."""
    ordered = sorted(values)
    return ordered[max(math.ceil(p / 100 * len(ordered)), 1) - 1] if ordered else None


def drive(schedule: list[float], serve, workers: int) -> list[dict]:
    """Offer request i at `schedule[i]` whatever the earlier ones are doing. `serve(i)` returns (seconds, failed)."""
    zero = time.monotonic()

    def one(i: int) -> dict:
        start = time.monotonic() - zero
        try:
            service, failed = serve(i)
        except Exception:  # a request that raises is an error, not the end of the level
            service, failed = time.monotonic() - zero - start, True
        return {"scheduled": schedule[i], "queue": max(start - schedule[i], 0.0), "service": service,
                "error": failed, "done": time.monotonic() - zero}  # fmt: skip

    with ThreadPoolExecutor(workers) as pool:
        pending = []
        for i, at in enumerate(schedule):
            time.sleep(max(at - (time.monotonic() - zero), 0.0))
            pending.append(pool.submit(one, i))
        return [p.result() for p in pending]


def summarise(results: list[dict]) -> dict:
    """name -> (value, unit, detail). A window with no request says so."""
    out: dict = {}
    for window, part in (("cold", results[:COLD]), ("warm", results[COLD:])):
        for what in ("service", "queue"):
            for p in (50, 95, 99):
                value = percentile([r[what] * 1000 for r in part], p)
                detail = f"n={len(part)}" if part else "not measured (n=0)"
                out[f"{window}.{what}.p{p}"] = (value, "ms", detail)
    n, errors = len(results), sum(r["error"] for r in results)
    span = max((r["done"] for r in results), default=0.0)
    out["throughput"] = (n / span if span else None, "requests/s", f"{n} requests in {span:.1f} s")
    out["error_rate"] = (errors / n if n else None, "ratio", f"{errors}/{n}")
    total = percentile([(r["queue"] + r["service"]) * 1000 for r in results], 95)
    out["total.p95"] = (total, "ms", "queue delay plus service, all requests")
    return out


def _server(arm_name: str, cases: list[dict], work: Path, daemon):
    local = threading.local()

    def serve(i: int) -> tuple[float, bool]:
        if not hasattr(local, "store"):
            local.store = RunStore(work / f"scratch-{threading.get_ident()}.sqlite")
            local.client = daemon.client(timeout=30) if daemon else None
        case, arm, clock = cases[i % len(cases)], build(arm_name, "action"), SimClock()
        with agent.action_env(case, arm_name, local.store, work, clock, local.client, rep=i) as env:
            start = time.perf_counter()
            outcome = asyncio.run(arm.run(env))
            seconds = time.perf_counter() - start
        sor = backend.sor_path(work, case["id"], arm_name, i)
        for path in (sor, Path(f"{sor}.due.json")):  # disk: one file per request adds up
            path.unlink(missing_ok=True)
        return seconds, outcome.decision == "error"

    return serve


def run(store: RunStore, cases: list[dict], profile: dict, *, budget_ms: float = 0) -> list[dict]:
    """Every arm at typical, peak and twice peak. Writes `ops` rows of suite "load" and returns them."""
    reset(store, "load")
    levels = {"typical": profile["typical"], "peak": profile["peak"], "2x peak": 2 * profile["peak"]}
    order = list(cases)
    schema.rng("wsbench/load/payloads/1").shuffle(order)
    with tempfile.TemporaryDirectory(prefix="wsb-load-") as tmp:  # the process's own imports are not any arm's cold start
        _server("A_proxy", order, Path(tmp), None)(0)
    for name in profile["arms"]:
        needs_daemon = build(name, "action").needs_daemon
        for level, rate in levels.items():
            schedule = arrivals(rate, profile["seconds"], f"wsbench/load/{level}/1")  # the same for every arm
            with tempfile.TemporaryDirectory(prefix="wsb-load-") as tmp:
                work = Path(tmp)
                daemon = BenchDaemon(work / "daemon").start() if needs_daemon else None
                try:
                    found = summarise(drive(schedule, _server(name, order, work, daemon), profile["workers"]))
                finally:
                    if daemon:
                        daemon.stop()
            for measure, (value, unit, detail) in found.items():
                record(store, "load", name, level, measure, value, unit, detail)
            record(store, "load", name, level, "offered_rate", float(rate), "requests/s",
                   f"{len(schedule)} arrivals in {profile['seconds']} s, {profile['workers']} workers")  # fmt: skip
            total = found["total.p95"][0]
            status = "not evaluated: no signed service budget" if not budget_ms or total is None else (
                "met" if total <= budget_ms else "not_met")  # fmt: skip
            record(store, "load", name, level, "service_budget", budget_ms or None, "ms", status)
    return store.rows("ops", suite="load")
