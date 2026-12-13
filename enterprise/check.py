#!/usr/bin/env python3
"""Compares a bench run with bench/budgets.json. Exit 1 when a workload is over its budget by more than the margin.

  check.py --run bench-run.json [--budgets bench/budgets.json] [--require-same-machine] [--allow-missing]
  check.py --make-budgets bench-run.json --out bench/budgets.json     write provisional budgets from a run

A workload fails when its p95 or p99 is above the budget by more than `margin_percent` of the budget and by more than
`floor_ms`, so that a workload measured in fractions of a millisecond is not failed by timer noise. It also fails when
its run has errors, or when the run lacks it (unless --allow-missing). The budgets are provisional measurements from the
machine named in the file; a release runner sets the real ones. A budget is not a promise to anyone.
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def evaluate(run, budgets, allow_missing=False):
    """Returns (findings, notes). A finding is a string; no findings means every budgeted workload is within its margin."""
    margin = budgets["margin_percent"] / 100.0
    floor = budgets.get("floor_ms", 0)
    findings, notes = [], []
    ran = run["workloads"]
    for name, b in budgets["workloads"].items():
        r = ran.get(name)
        if r is None or not r.get("n"):
            if not allow_missing:
                findings.append("%s: not in the run" % name)
            continue
        if r.get("errors"):
            findings.append("%s: %d errors" % (name, r["errors"]))
        for key in ("p95_ms", "p99_ms"):
            limit = b[key] * (1 + margin)
            if r[key] > limit and r[key] - b[key] > floor:
                findings.append("%s: %s %.3f ms is over the budget %.3f ms by more than %d%% (limit %.3f ms)"
                                % (name, key[:3], r[key], b[key], budgets["margin_percent"], limit))
    for name in ran:
        if name not in budgets["workloads"]:
            notes.append("%s: in the run, no budget" % name)
    return findings, notes


def make_budgets(run, margin_percent=100, floor_ms=2):
    """Provisional budgets that are the figures of one run, with the machine and binary they came from."""
    sc = run["scope"]
    return {
        "schema": "withsay-bench-budgets/1",
        "status": "provisional",
        "note": ("Each budget is the value measured in one run on the machine named below, on a machine that may have been "
                 "shared with other jobs (see load_average in measured_on). They are not promises to anyone and not limits "
                 "a release has agreed to. A release runner replaces them."),
        "margin_percent": margin_percent,
        "floor_ms": floor_ms,
        "measured_on": {"machine": sc["machine"], "binary": sc["binary"], "load_average_at_start": sc.get("load_average_at_start"),
                        "load_average_at_end": sc.get("load_average_at_end"), "method": sc["method"],
                        "ledgers": sc.get("ledgers")},
        "workloads": {name: {"status": "provisional", "n": w["n"], "p95_ms": w["p95_ms"], "p99_ms": w["p99_ms"], "p50_ms": w["p50_ms"]}
                      for name, w in run["workloads"].items() if w.get("n") and not w.get("errors")},
        "not_measured": {name: (w.get("skipped") or "%d errors in %d samples" % (w.get("errors", 0), w.get("n", 0)))
                         for name, w in run["workloads"].items() if not w.get("n") or w.get("errors")},
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run")
    ap.add_argument("--make-budgets", metavar="RUN", help="write provisional budgets from a run to --out and stop")
    ap.add_argument("--out", help="with --make-budgets: the file to write")
    ap.add_argument("--budgets", default=os.path.join(HERE, "budgets.json"))
    ap.add_argument("--require-same-machine", action="store_true")
    ap.add_argument("--allow-missing", action="store_true")
    a = ap.parse_args(argv)
    if a.make_budgets:
        with open(a.make_budgets) as f:
            b = make_budgets(json.load(f))
        with open(a.out or a.budgets, "w") as f:
            json.dump(b, f, indent=1)
        print("wrote %s: %d workloads, %d not measured" % (a.out or a.budgets, len(b["workloads"]), len(b["not_measured"])))
        return 0
    if not a.run:
        ap.error("--run is required")
    with open(a.run) as f:
        run = json.load(f)
    with open(a.budgets) as f:
        budgets = json.load(f)
    findings, notes = evaluate(run, budgets, a.allow_missing)
    here = run["scope"]["machine"]["summary"]
    there = budgets["measured_on"]["machine"]["summary"]
    print("budgets (%s) measured on: %s" % (budgets["status"], there))
    print("this run on:            %s" % here)
    if here != there:
        print("note: another machine than the budgets came from; the figures are not comparable")
        if a.require_same_machine:
            findings.append("machine differs from the one the budgets came from")
    for n in notes:
        print("note: " + n)
    for f in findings:
        print("over: " + f)
    print("%d workloads checked, %d findings" % (len(budgets["workloads"]), len(findings)))
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
