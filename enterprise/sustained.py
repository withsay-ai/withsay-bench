#!/usr/bin/env python3
"""A sweep at rising concurrency and duration against one daemon, with a time limit. Writes sustained-run.json.

  sustained.py --binary BIN [--out sustained-run.json] [--max-seconds 300] [--plan 1:20,2:30,4:40,8:60,16:90]

Each step is `clients:seconds`: that many client threads, each on its own connection, send witness requests (one
claim, one matching tool call) back to back for that many seconds. The run records, per step, requests, errors, p50,
p95 and p99, ledger growth (receipts and bytes of the log) and the daemon's resident memory before, after and at its
peak (sampled once a second). It stops when the plan is done or the time limit is reached, whichever is first, and says
which. At the end it runs `verify` on the ledger it grew. The ledger is a temporary directory, discarded at the end.
This is a measurement on one machine; it promises nothing about another or about longer runs.
"""

import argparse
import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts", "gates"))
sys.path.insert(0, HERE)
import wsharness as H  # noqa: E402
from run import pct, witness_short  # noqa: E402

NOT_ESTABLISHED = [
    "behaviour beyond the longest step run here, or with a ledger much larger than the one grown here",
    "behaviour on another machine, disk or operating system",
    "behaviour with several daemons, a network store or a real agent in the path",
    "that the figures are a limit or a budget",
]


def parse_plan(text):
    return [tuple(int(x) for x in part.split(":")) for part in text.split(",")]


def log_bytes(root):
    p = os.path.join(root, ".withsay/log/entries.jsonl")
    return os.path.getsize(p) if os.path.exists(p) else 0


def step(daemon, root, clients, seconds, counter, deadline):
    stop = min(time.time() + seconds, deadline)
    lat, errs, first_errors = [], [0], []
    lock = threading.Lock()
    rss = [daemon.rss_kib() or 0]
    before_receipts = daemon.client().ok("health", {})["ledger_size"]
    before_bytes = log_bytes(root)

    def worker():
        c = daemon.client()
        mine = []
        while time.time() < stop:
            with lock:
                counter[0] += 1
                n = counter[0]
            t = time.perf_counter()
            try:
                c.ok("witness", witness_short(n))
                mine.append((time.perf_counter() - t) * 1000)
            except Exception as e:
                with lock:
                    errs[0] += 1
                    if len(first_errors) < 5:
                        first_errors.append(str(e)[:160])
                try:
                    c = daemon.client()
                except Exception:
                    return
        with lock:
            lat.extend(mine)
        c.close()

    def sampler():
        while time.time() < stop:
            r = daemon.rss_kib()
            if r:
                rss.append(r)
            time.sleep(1)

    started = time.time()
    ths = [threading.Thread(target=worker) for _ in range(clients)] + [threading.Thread(target=sampler)]
    [t.start() for t in ths]
    [t.join() for t in ths]
    elapsed = time.time() - started
    s = sorted(lat)
    after = daemon.client().ok("health", {})["ledger_size"]
    out = {
        "clients": clients, "planned_seconds": seconds, "seconds": round(elapsed, 1),
        "requests": len(s), "errors": errs[0], "first_errors": first_errors,
        "requests_per_second": round(len(s) / elapsed, 2) if elapsed else 0,
        "ledger_receipts_before": before_receipts, "ledger_receipts_after": after,
        "ledger_bytes_growth": log_bytes(root) - before_bytes,
        "rss_kib_before": rss[0], "rss_kib_after": daemon.rss_kib(), "rss_kib_peak": max(rss),
    }
    if s:
        out.update({"p50_ms": round(pct(s, 50), 3), "p95_ms": round(pct(s, 95), 3), "p99_ms": round(pct(s, 99), 3),
                    "max_ms": round(s[-1], 3)})
    return out


def sweep(binary, plan, max_seconds, log=sys.stderr):
    started = time.time()
    load_start = H.load_average()
    deadline = started + max_seconds
    steps, stopped = [], "plan complete"
    with H.Env() as env:
        root = H.init_project(binary, env)
        with H.Daemon(binary, env, root) as d:
            counter = [0]
            for clients, seconds in plan:
                if time.time() >= deadline:
                    stopped = "time limit of %d s reached before the step with %d clients" % (max_seconds, clients)
                    break
                print("step: %d clients, %d s ..." % (clients, seconds), file=log, flush=True)
                steps.append(step(d, root, clients, seconds, counter, deadline))
                print("  %s" % json.dumps({k: steps[-1].get(k) for k in ("requests", "errors", "p50_ms", "p95_ms", "p99_ms")}), file=log, flush=True)
                if time.time() >= deadline and (clients, seconds) != plan[-1]:
                    stopped = "time limit of %d s reached" % max_seconds
                    break
            final_receipts = d.client().ok("health", {})["ledger_size"]
        t = time.time()
        r = H.run_cli(binary, env, root, ["--root", ".", "verify", "--no-banner"])
        verify = {"exit": r.returncode, "seconds": round(time.time() - t, 2), "first_line": (r.stdout or r.stderr).strip().splitlines()[:1]}
    return {
        "schema": "withsay-sustained-run/1",
        "scope": {
            "where": "local run on the machine below; not a release runner",
            "machine": H.machine_description(),
            "binary": H.binary_description(binary),
            "workload": "witness_short, one claim per request, one connection per client",
            "load_average_at_start": load_start,
            "load_average_at_end": H.load_average(),
            "status": "provisional",
        },
        "not_established": NOT_ESTABLISHED,
        "plan": [{"clients": c, "seconds": s} for c, s in plan],
        "time_limit_seconds": max_seconds,
        "stopped_by": stopped,
        "total_seconds": round(time.time() - started, 1),
        "steps": steps,
        "ledger": {"receipts_at_end": final_receipts, "verify": verify},
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--binary", required=True)
    ap.add_argument("--out", default="sustained-run.json")
    ap.add_argument("--max-seconds", type=int, default=300)
    ap.add_argument("--plan", default="1:20,2:30,4:40,8:60,16:90", help="clients:seconds steps, comma-separated")
    a = ap.parse_args(argv)
    res = sweep(a.binary, parse_plan(a.plan), a.max_seconds)
    with open(a.out, "w") as f:
        json.dump(res, f, indent=1)
    print("wrote %s: %d steps, stopped by: %s" % (a.out, len(res["steps"]), res["stopped_by"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
