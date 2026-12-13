"""`python -m wsbench integrity --run RUN_DIR`: reconcile the run's ledgers, then the tamper matrix on a fresh one.

Exit 0 when both ran, whatever the checkers reported."""

import argparse
import json
import shutil
from pathlib import Path

from . import integrity, paths
from .daemon import BenchDaemon
from .schema import ARMS
from .seta import LABEL
from .store import RunStore


def _reconcile_run(run: Path, store: RunStore, work: Path) -> list[dict]:
    """One reconciliation per ledger found in the run; a ledger under a directory named for an arm is that arm's."""
    found = []
    ledgers = sorted(p.parents[2] for p in run.rglob("entries.jsonl") if p.parts[-3:-1] == (".withsay", "log"))
    for i, root in enumerate(r for r in ledgers if not r.is_relative_to(run / "work" / "integrity")):
        name = str(root.relative_to(run)).replace("/", "_")
        custody = run / "custody" / name
        custody.mkdir(parents=True, exist_ok=True)
        # A BenchDaemon keeps its root in base/r and its key in base/home/keys.
        for kept in (root.parent / "home" / "keys" / "key.pub", root / ".withsay" / "log" / "checkpoints.txt"):
            if kept.is_file():
                shutil.copy(kept, custody / kept.name)
        export = integrity.export_ledger(paths.binary(), root, work / f"export-{i}.jsonl")
        arm = next((part for part in root.relative_to(run).parts if part in ARMS), None)
        found.append({"ledger": name, **integrity.reconcile(store, export, arm=arm)})
    return found


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="wsbench integrity")
    parser.add_argument("--run", required=True, type=Path)
    run = paths.new_run_dir(parser.parse_args(argv).run)
    store = RunStore(run / "run.sqlite")
    work = run / "work" / "integrity"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    reconciled = _reconcile_run(run, store, work)
    with BenchDaemon(work / "ledger") as daemon:
        subject = integrity.build_ledger(daemon, receipts=20)
        integrity.retain(daemon, run / "custody")
        integrity.receipt(daemon, "after-the-mark")  # outside what the retained checkpoint covers
        matrix = integrity.tamper_matrix(daemon, run / "custody", work / "tamper", subject=subject)

    store.db.execute("delete from ops where suite = 'integrity'")
    for row in matrix:
        value = None if row["detected"] is None else float(row["detected"])
        store.put("ops", {"suite": "integrity", "level": row["tamper"], "name": row["check"], "value": value,
                          "unit": "detected", "detail": row["detail"]})  # fmt: skip
    report = {"label": LABEL, "reconciliation": reconciled, "known_gaps": integrity.KNOWN_GAPS, "tamper": matrix}
    (run / "integrity.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")

    for row in matrix:
        said = {True: "detected", False: "not detected", None: "no verdict"}[row["detected"]]
        print(f"{row['tamper']:10} {row['check']:18} {said}")
    if not reconciled:
        print("reconciliation: no ledger in this run")
    for r in reconciled:
        print(f"{r['ledger']}: {len(r['unmatched_outcomes'])} unmatched outcomes, {len(r['unmatched_receipts'])} unmatched receipts")
    return 0
