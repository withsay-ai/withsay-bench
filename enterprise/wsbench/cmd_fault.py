"""python -m wsbench fault --run RUN_DIR [--cases-n 20] [--episodes-n 20] [--arms A_proxy,B,...]"""

import argparse
from pathlib import Path

from . import paths, schema
from .cmd_load import cases_of
from .ops import fault
from .store import RunStore

ARMS = "A_proxy,B,C_default,C_strict,C_hold,D"


def pick(cases: list[dict], n: int, seed: str) -> list[dict]:
    return schema.rng(seed).sample(cases, min(n, len(cases)))


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m wsbench fault")
    p.add_argument("--run", required=True, type=Path)
    p.add_argument("--cases-n", type=int, default=20)
    p.add_argument("--episodes-n", type=int, default=20)
    p.add_argument("--arms", default=ARMS)
    args = p.parse_args(argv)
    run = paths.new_run_dir(args.run)
    store = RunStore(run / "run.sqlite")
    rows = fault.run(
        store,
        pick(cases_of(run, "B-actions"), args.cases_n, "wsbench/fault/actions/1"),
        pick(cases_of(run, "B-memory"), args.episodes_n, "wsbench/fault/memory/1"),
        args.arms.split(","),
    )
    bad = [r for r in rows if r["name"] == "cases" and "first failure" in r["detail"]]
    for r in bad:
        print(f"{r['arm']} {r['level']}: {r['detail']}")
    print(f"{len(rows)} ops rows; {len(bad)} cells with cases the harness could not finish")
    return 1 if bad else 0
