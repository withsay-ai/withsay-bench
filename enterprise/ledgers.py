#!/usr/bin/env python3
"""Builds ledgers of 1k, 10k and 100k receipts with a real daemon, for the verify and lineage workloads.

  ledgers.py --binary BIN --out DIR [--sizes 1000,10000,100000] [--limit-gib 1]

The receipts are made the way a daemon makes them: one `witness` request carries up to 64 structured claims, each
backed by a matching tool call, and each claim becomes one signed receipt. The ledger is snapshotted (a copy of the
project directory) each time it reaches a size, then keeps growing. The loop stops early, and says so, when DIR holds
more than the size limit. Everything is synthetic-seed: order ids of the form A-<request>-<n>, no customer data.
DIR is a temporary directory; discard it when the run is over.
"""

import argparse
import json
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts", "gates"))
import wsharness as H  # noqa: E402


def request(n, k):
    """A witness request with k claims, each backed by a successful write call. n makes the ids unique."""
    calls = [{"seq": j, "tool": "update_order", "args": {"order_id": "A-%d-%d" % (n, j)},
              "result": {"order_id": "A-%d-%d" % (n, j), "status": "succeeded"}} for j in range(k)]
    claims = [{"verb": "updated", "object": "order", "id": "A-%d-%d" % (n, j)} for j in range(k)]
    return {"claims": claims, "trace": {"coverage": "full", "calls": calls}, "tools": {"update_order": "write"},
            "context": {"harness": "sdk", "session": "seed-%d" % n, "tiers": [0], "label": "synthetic-seed"}}


def dir_bytes(path):
    total = 0
    for dp, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
    return total


def build(binary, out, sizes, limit_bytes, log=sys.stderr, check_every=25):
    env = H.Env(at=out)
    root = H.init_project(binary, env)
    manifest = {"schema": "withsay-bench-ledgers/1", "label": "synthetic-seed", "binary": H.binary_description(binary),
                "limit_bytes": limit_bytes, "sets": {}, "stopped": None}
    done, n, started = 0, 0, time.time()
    d = H.Daemon(binary, env, root)
    c = d.client()
    try:
        for size in sizes:
            while done < size:
                k = min(64, size - done)
                c.ok("witness", request(n, k))
                n += 1
                done += k
                if n % check_every == 0:
                    used = dir_bytes(out)
                    if n % 100 == 0:
                        print("  %d receipts, %.0f s, %.0f MiB" % (done, time.time() - started, used / 2**20), file=log, flush=True)
                    if used > limit_bytes:
                        manifest["stopped"] = "size limit of %d bytes reached at %d receipts" % (limit_bytes, done)
                        break
            if manifest["stopped"]:
                break
            c.close()
            d.stop()
            name = "p%d" % size
            shutil.copytree(root, os.path.join(out, name), symlinks=True,
                            ignore=shutil.ignore_patterns("run"))  # the daemon's socket is not part of a snapshot
            manifest["sets"][str(size)] = {"root": name, "receipts": done, "bytes": dir_bytes(os.path.join(out, name))}
            print("snapshot %s: %d receipts, %.0f s" % (name, done, time.time() - started), file=log, flush=True)
            if size != sizes[-1]:
                d = H.Daemon(binary, env, root)
                c = d.client()
    finally:
        c.close()
        d.stop()
    manifest["seconds"] = round(time.time() - started, 1)
    with open(os.path.join(out, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=1)
    return manifest


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--binary", required=True)
    ap.add_argument("--out", required=True, help="a directory that does not exist yet")
    ap.add_argument("--sizes", default="1000,10000,100000")
    ap.add_argument("--limit-gib", type=float, default=1.0)
    a = ap.parse_args(argv)
    if os.path.exists(a.out):
        print("%s exists; give a new directory" % a.out, file=sys.stderr)
        return 2
    m = build(a.binary, a.out, [int(x) for x in a.sizes.split(",")], int(a.limit_gib * 2**30))
    print(json.dumps({k: m[k] for k in ("sets", "stopped", "seconds")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
