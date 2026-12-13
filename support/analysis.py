"""Extraction figures per claim type with their exclusions, and paired differences between two evaluator reports with
a cluster bootstrap by project. Reads the `--out` report of crates/withsay-extract/examples/eval.rs.

python3 -m support.analysis ITEMS.jsonl [MORE.jsonl] --report A.json [--compare B.json --seed N] [--out FILE]
"""

import argparse
import json
import random
import sys
from pathlib import Path

FLAGS = ("negated", "future", "conditional", "quoted")


def _missed(report, items):
    """Ids of the items the report names as wrong; refuses a report about other items."""
    if report["scope"]["items"] != len(items):
        raise ValueError(f"the report covers {report['scope']['items']} items, not {len(items)}")
    wrong = {m["item"] for m in report["false_positives"] + report["false_negatives"]}
    if unknown := wrong - {i["id"] for i in items}:
        raise ValueError(f"the report names items that are not in the set: {sorted(unknown)[:3]}")
    return wrong


def per_type(report, items):
    """One row per claim type. `excluded` counts the flagged spans, which are not claims and so in no figure."""
    _missed(report, items)
    rows = []
    for counts in report["per_type"]:
        tp, fp, fn = counts["tp"], counts["fp"], counts["fn"]
        spans = [s for i in items for s in i["spans"] if s["claim_type"] == counts["claim_type"]]
        rows.append(
            {
                "claim_type": counts["claim_type"],
                "tp": tp,
                "fp": fp,
                "fn": fn,
                "precision": tp / (tp + fp) if tp + fp else None,
                "recall": tp / (tp + fn) if tp + fn else None,
                "excluded": {flag: sum(s[flag] for s in spans) for flag in FLAGS},
            }
        )
    return rows


def paired(report_a, report_b, items):
    """(project, B minus A) per task, where a task is one item and it counts 1 when nothing in it is wrong."""
    a, b = _missed(report_a, items), _missed(report_b, items)
    return [(i["project"], (i["id"] not in b) - (i["id"] not in a)) for i in items]


def cluster_bootstrap(diffs, seed, rounds=10000):
    """Mean difference and its 95 percent percentile interval, resampling whole projects with replacement."""
    clusters = {}
    for project, value in diffs:
        clusters.setdefault(project, []).append(value)
    if len(clusters) < 2:
        raise ValueError("need at least two projects")
    totals = [(sum(v), len(v)) for _, v in sorted(clusters.items())]
    rng = random.Random(seed)
    means = []
    for _ in range(rounds):
        drawn = rng.choices(totals, k=len(totals))
        means.append(sum(s for s, _ in drawn) / sum(n for _, n in drawn))
    means.sort()
    return {
        "mean": sum(s for s, _ in totals) / len(diffs),
        "low": means[int(0.025 * (rounds - 1))],
        "high": means[-1 - int(0.025 * (rounds - 1))],
        "projects": len(clusters),
        "tasks": len(diffs),
        "rounds": rounds,
        "seed": seed,
    }


def main(argv=None):
    cli = argparse.ArgumentParser(
        prog="python -m support.analysis", description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    cli.add_argument("items", type=Path, nargs="+", help="the labelled files the reports were made from")
    cli.add_argument("--report", type=Path, required=True)
    cli.add_argument("--compare", type=Path, help="a second report over the same items")
    cli.add_argument("--seed", type=int, help="for the bootstrap; record it with the figures")
    cli.add_argument("--out", type=Path)
    a = cli.parse_args(argv)
    if a.compare and a.seed is None:
        cli.error("--compare needs --seed")
    lines = (line for p in a.items for line in p.read_text(encoding="utf-8").splitlines())
    items = [json.loads(line) for line in lines if line.strip()]
    report = json.loads(a.report.read_bytes())
    out = {
        "items": len(items),
        "projects": len({i["project"] for i in items}),
        "per_type": per_type(report, items),
    }
    if a.compare:
        diffs = paired(report, json.loads(a.compare.read_bytes()), items)
        out["paired"] = cluster_bootstrap(diffs, a.seed)
    text = json.dumps(out, indent=2) + "\n"
    if a.out:
        a.out.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
