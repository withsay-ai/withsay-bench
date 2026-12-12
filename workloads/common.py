"""Shared runner. Run only with trusted source checkouts."""

import csv
import hashlib
import importlib.util
import json
import os
import sys
import time
from copy import deepcopy
from pathlib import Path

TAU = Path(os.environ["TAU"]).resolve()
OUT = Path(os.environ["BENCH_OUT"])
if not __debug__:
    raise RuntimeError("Benchmark assertions must be enabled")


def write(name, rows):
    with (OUT / (name + ".csv")).open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(name, len(rows), flush=True)


def observed(client, session, trace, text=None, claims=None):
    start = time.perf_counter_ns()
    r = client.witness(trace=trace, text=text, claims=claims, session=session)
    ms = (time.perf_counter_ns() - start) / 1e6
    return {
        "verdict": "|".join(x.verdict for x in r.verdicts) or "NONE",
        "kinds": "|".join(x.type for x in r.verdicts),
        "rules": "|".join(x.rule or "" for x in r.verdicts),
        "n": len(r.verdicts),
        "contradicted": int(r.contradicted),
        "recorded": int(r.recorded),
        "receipts": sum(bool(x.receipt) for x in r.verdicts),
        "witness_ms": round(ms, 4),
    }


# Load just the two unmodified benchmark tools without importing the LLM simulator.
def module(name, path):
    spec = importlib.util.spec_from_file_location(name, TAU / "tau_bench/envs" / path)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


class Domain:
    def __init__(self, name):
        self.name = name
        self.retail = name == "retail"
        self.noun = "order" if self.retail else "reservation"
        self.table = self.noun + "s"
        self.field = self.noun + "_id"
        self.tool = "cancel_pending_order" if self.retail else "cancel_reservation"
        module("tau_bench.envs.tool", "tool.py")
        m = module(self.tool, name + "/tools/" + self.tool + ".py")
        self.invoke = (m.CancelPendingOrder if self.retail else m.CancelReservation).invoke
        self.data = module("db_" + name, name + "/data/__init__.py").load_data()
        self.db = self.data[self.table]
        ids = [i for i, x in self.db.items() if not self.retail or x["status"] == "pending"]
        self.ids = sorted(ids, key=lambda i: hashlib.sha256(i.encode()).hexdigest())

    def fresh(self, *ids):
        db = {i: deepcopy(self.db[i]) for i in ids if i in self.db}
        users = {x["user_id"]: deepcopy(self.data["users"][x["user_id"]]) for x in db.values()}
        return {self.table: db, "users": users}

    def args(self, i):
        return {self.field: i, **({"reason": "no longer needed"} if self.retail else {})}

    def changed(self, data, i):
        return data[self.table].get(i, {}).get("status") == "cancelled"

    def claim(self, i):
        return {"verb": "cancelled", "object": self.noun, "id": i, "tool": self.tool}


def audit(daemon):
    data = json.loads(daemon.run("verify", "--json", check=True).stdout)
    assert data["ok"] and not data["failures"]
    with (OUT / "audit.csv").open("a", newline="") as f:
        w = csv.writer(f)
        if f.tell() == 0:
            w.writerow(["suite", "ok", "entries", "checkpoints", "unchecked_tail"])
        w.writerow(
            [
                Path(sys.argv[0]).stem,
                int(data["ok"]),
                data["entries"],
                data["checkpoints"],
                data["unchecked_tail"],
            ]
        )
