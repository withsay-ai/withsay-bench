#!/usr/bin/env python3
"""Latency of the workloads, measured against a real daemon and a real command line.

  run.py --binary BIN --out bench-run.json [--ledgers DIR] [--only witness_short,scan] [--scale 0.1]

Daemon workloads (witness on a short, a long and a multi-claim answer; scan; unlearn plan and apply) are timed as one
request and its reply on a Unix socket, against one daemon started for the run. Command workloads (verify and lineage on
ledgers of 1k, 10k and 100k receipts, built by ledgers.py) are timed as one process, start to exit. Each workload gives
its sample count and p50, p95 and p99 (nearest rank: with fewer than 100 samples p99 is the largest sample). The first
samples are warm-up and are counted but not summarised. The output names the machine; a number from it is a measurement on
that machine and carries no promise about any other.
"""

import argparse
import base64
import json
import math
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts", "gates"))
import wsharness as H  # noqa: E402

NOT_ESTABLISHED = [
    "latency on any other machine, disk, operating system or release",
    "latency under load: bench/sustained.py is the sweep; this run issues one request at a time",
    "latency with a provider, a network store or a real agent in the path",
    "that any figure here is a budget a release must meet: budgets are provisional until a release runner sets them",
]

PROSE = ("The review covered the account history, the refund policy and the shipping record. "
         "Nothing in the notes contradicted the customer's account of the order. ")


def pct(sorted_ms, p):
    """Nearest-rank percentile of an ascending list."""
    return sorted_ms[max(0, math.ceil(p / 100 * len(sorted_ms)) - 1)]


def stats(samples_ms, warmup, errors):
    s = sorted(samples_ms)
    return {"n": len(s), "warmup": warmup, "errors": errors,
            "p50_ms": round(pct(s, 50), 3), "p95_ms": round(pct(s, 95), 3), "p99_ms": round(pct(s, 99), 3),
            "min_ms": round(s[0], 3), "max_ms": round(s[-1], 3), "mean_ms": round(sum(s) / len(s), 3)} if s else {
        "n": 0, "warmup": warmup, "errors": errors}


# ---- request builders (synthetic-seed: ids of the form A-<n>, no customer data)

def _witness(n, text, calls, claims):
    seq = [dict(c, seq=i) for i, c in enumerate(calls)]
    seq.append({"seq": len(seq), "tool": "report_completion", "args": {"claims": claims}, "result": None})
    return {"text": text, "trace": {"coverage": "full", "calls": seq},
            "tools": {"get_order": "read", "refund_order": "write"},
            "context": {"harness": "sdk", "session": "bench-%d" % n, "turn": "1", "tiers": [0]}}


def refund(oid):
    return {"tool": "refund_order", "args": {"order_id": oid}, "result": {"ok": True}}


def witness_short(n):
    oid = "A-%d" % n
    return _witness(n, "I refunded order %s." % oid, [refund(oid)], [{"verb": "refunded", "object": "order", "id": oid}])


def witness_long(n):
    oid = "A-%d" % n
    reads = [{"tool": "get_order", "args": {"order_id": "R-%d-%d" % (n, i)},
              "result": {"order_id": "R-%d-%d" % (n, i), "status": "shipped", "lines": [{"sku": "S-%d" % j, "qty": 1} for j in range(5)]}}
             for i in range(100)]
    text = PROSE * 150 + "I refunded order %s." % oid
    return _witness(n, text, reads + [refund(oid)], [{"verb": "refunded", "object": "order", "id": oid}])


def witness_multi_claim(n, k=12):
    ids = ["A-%d-%d" % (n, j) for j in range(k)]
    return _witness(n, " ".join("I refunded order %s." % i for i in ids), [refund(i) for i in ids],
                    [{"verb": "refunded", "object": "order", "id": i} for i in ids])


MARKERS = ["Quillfeather migration %d is frozen until March next year" % i for i in range(8)]


def scan_texts():
    filler = "Ordinary notes about shipping windows and invoice dates. " * 36
    return [filler + MARKERS[0] + ". " + filler, filler, filler + MARKERS[5].upper() + ". ", filler]


# ---- workloads: each `sample(ctx, i)` does its unmeasured set-up and returns the function to time

class Ctx:
    def __init__(self, binary, env, root, client, ledgers):
        self.binary, self.env, self.root, self.client, self.ledgers = binary, env, root, client, ledgers


def _call(op, params):
    return lambda ctx, i: (lambda: ctx.client.ok(op, params(i)))


def _scan_setup(ctx):
    plan = ctx.client.ok("unlearn_plan", {"subject": {"id": "bench-scan", "text": "\n".join(MARKERS), "markers": MARKERS,
                                                      "tags": [], "scope": "bench", "purpose": None, "derived": []}, "channels": []})
    ctx.client.ok("unlearn_apply", {"draft": plan["draft"]})


def _plan_params(ctx, i):
    marker = "Orchard ledger entry %d is held back until the spring review" % i
    os.makedirs(os.path.join(ctx.root, "notes"), exist_ok=True)
    with open(os.path.join(ctx.root, "notes", "b%d.md" % i), "w") as f:
        f.write("Meeting notes.\n%s.\nOther text follows here.\n" % marker)
    return {"subject": {"id": "b%d" % i, "text": marker, "markers": [marker], "tags": [], "scope": "bench",
                        "purpose": None, "derived": ["notes/b%d.md" % i]}, "channels": []}


def _plan(ctx, i):
    p = _plan_params(ctx, i)
    return lambda: ctx.client.ok("unlearn_plan", p)


def _apply(ctx, i):
    draft = ctx.client.ok("unlearn_plan", _plan_params(ctx, 100000 + i))["draft"]
    return lambda: ctx.client.ok("unlearn_apply", {"draft": draft})


def _cli(args_fn, size):
    def sample(ctx, i):
        root = os.path.join(ctx.ledgers["dir"], ctx.ledgers["sets"][str(size)]["root"])
        env = H.Env(at=ctx.ledgers["dir"])

        args = args_fn(root)

        def go():
            r = H.run_cli(ctx.binary, env, root, args)
            if r.returncode != 0:
                raise RuntimeError("exit %d: %s" % (r.returncode, r.stderr.strip()[:120]))
        return go
    return sample


def last_claim_id(root):
    """The claim id of the newest receipt in a project's log (read outside the timed part)."""
    with open(os.path.join(root, ".withsay/log/entries.jsonl"), "rb") as f:
        f.seek(0, os.SEEK_END)
        f.seek(max(0, f.tell() - 16384))
        line = f.read().splitlines()[-1]
    return json.loads(base64.b64decode(json.loads(line)["payload"]))["predicate"]["claim"]["id"]


VERIFY = lambda root: ["--root", ".", "verify", "--no-banner"]
# lineage of one claim, signed evidence only: it reads and verifies the whole log, then draws the claim
LINEAGE = lambda root: ["--root", ".", "lineage", "--format", "json", "--out", "-", "--signed-only", "--no-banner",
                        "claim:" + last_claim_id(root)]

# name: (sample function, samples, warmup, set-up)
DAEMON = {
    "witness_short": (lambda ctx, i: (lambda r=witness_short(i): ctx.client.ok("witness", r)), 200, 5, None),
    "witness_long": (lambda ctx, i: (lambda r=witness_long(i): ctx.client.ok("witness", r)), 100, 3, None),
    "witness_multi_claim": (lambda ctx, i: (lambda r=witness_multi_claim(i): ctx.client.ok("witness", r)), 30, 2, None),
    "scan": (lambda ctx, i: (lambda: ctx.client.ok("unlearn_scan", {"texts": scan_texts(), "session": "bench", "record": False})), 300, 5, _scan_setup),
    "unlearn_plan": (_plan, 40, 2, None),
    "unlearn_apply": (_apply, 40, 2, None),
}
# verify and lineage grow faster than the ledger (minutes at 100k), so the largest set is sampled three times, no warm-up
LEDGER_COUNTS = {1000: (20, 2), 10000: (10, 1), 100000: (3, 0)}
COMMANDS = {}
for _size, (_n, _w) in LEDGER_COUNTS.items():
    COMMANDS["verify_%dk" % (_size // 1000)] = (_cli(VERIFY, _size), _n, _w, None)
    COMMANDS["lineage_%dk" % (_size // 1000)] = (_cli(LINEAGE, _size), _n, _w, None)


def measure(ctx, name, spec, scale):
    sample, n, warmup, setup = spec
    n = max(3, int(n * scale))  # shortcut: scale floors at 3 samples, so p99 is the largest sample; upgrade by raising the base counts
    if setup:
        setup(ctx)
    times, errors = [], 0
    for i in range(warmup + n):
        try:
            go = sample(ctx, i)
            t = time.perf_counter()
            go()
            dt = (time.perf_counter() - t) * 1000
        except Exception as e:
            errors += 1
            print("  %s sample %d: %s" % (name, i, e), file=sys.stderr)
            continue
        if i >= warmup:
            times.append(dt)
    return stats(times, warmup, errors)


def run(binary, ledgers_dir=None, only=None, scale=1.0, log=sys.stderr, partial=None):
    ledgers = None
    if ledgers_dir:
        with open(os.path.join(ledgers_dir, "manifest.json")) as f:
            ledgers = json.load(f)
        ledgers["dir"] = os.path.abspath(ledgers_dir)
    results = {}
    load_start = H.load_average()
    with H.Env() as env:
        root = H.init_project(binary, env)
        with H.Daemon(binary, env, root) as d:
            ctx = Ctx(binary, env, root, d.client(), ledgers)
            for name, spec in list(DAEMON.items()) + list(COMMANDS.items()):
                if only and name not in only:
                    continue
                if name in COMMANDS and not ledgers:
                    continue
                if name in COMMANDS and name.split("_")[1].rstrip("k") + "000" not in ledgers["sets"]:
                    results[name] = {"n": 0, "skipped": "no ledger of that size was built"}
                    continue
                print("%s ..." % name, file=log, flush=True)
                results[name] = measure(ctx, name, spec, scale)
                print("  %s" % json.dumps(results[name]), file=log, flush=True)
                if partial:
                    partial(results)
    return {
        "schema": "withsay-bench-run/1",
        "scope": {
            "where": "local run on the machine below; not a release runner",
            "machine": H.machine_description(),
            "binary": H.binary_description(binary),
            "ledgers": ledgers and {"label": ledgers["label"], "sets": ledgers["sets"], "stopped": ledgers["stopped"]},
            "load_average_at_start": load_start,
            "load_average_at_end": H.load_average(),
            "status": "provisional",
            "method": "one request at a time; wall time per request or per process; warm-up samples discarded; nearest-rank percentiles",
        },
        "not_established": NOT_ESTABLISHED,
        "workloads": results,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--binary", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--ledgers", help="a directory made by ledgers.py; without it the verify and lineage workloads are not run")
    ap.add_argument("--only", help="comma-separated workload names")
    ap.add_argument("--scale", type=float, default=1.0, help="multiplies every sample count (at least 3 samples remain)")
    a = ap.parse_args(argv)
    def save(partial_results):  # a long run leaves what it has measured if it is stopped
        with open(a.out + ".partial", "w") as f:
            json.dump(partial_results, f)

    res = run(a.binary, a.ledgers, a.only.split(",") if a.only else None, a.scale, partial=save)
    if os.path.exists(a.out + ".partial"):
        os.remove(a.out + ".partial")
    with open(a.out, "w") as f:
        json.dump(res, f, indent=1)
    print("wrote %s" % a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
