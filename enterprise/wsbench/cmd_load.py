"""python -m wsbench load --run RUN_DIR [--profile TOML] [--cases cases.jsonl] [--seconds S] [--arms A,B]"""

import argparse
import tempfile
from pathlib import Path

from . import gen, paths, runcard, schema
from .ops import load
from .store import RunStore


def cases_of(run: Path, set_name: str, given: Path | None = None) -> list[dict]:
    """The run's copy of a set, else a freshly generated development set."""
    path = given or run / "sets" / set_name / "cases.jsonl"
    if path.is_file():
        return schema.read_jsonl(path)
    with tempfile.TemporaryDirectory() as tmp:
        gen.generate(set_name, "dev", gen.dev_seed(set_name), Path(tmp))
        return schema.read_jsonl(Path(tmp) / "cases.jsonl")


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m wsbench load")
    p.add_argument("--run", required=True, type=Path)
    p.add_argument("--profile", type=Path, default=runcard.DEV_CARD, help="a TOML with a [load] table")
    p.add_argument("--cases", type=Path)
    p.add_argument("--seconds", type=float, help="per level; overrides the profile")
    p.add_argument("--arms", help="comma separated; overrides the profile")
    args = p.parse_args(argv)
    run = paths.new_run_dir(args.run)
    card = runcard.load(args.profile)
    profile = dict(card["load"])
    if args.seconds:
        profile["seconds"] = args.seconds
    if args.arms:
        profile["arms"] = args.arms.split(",")
    store = RunStore(run / "run.sqlite")
    rows = load.run(store, cases_of(run, "B-actions", args.cases), profile, budget_ms=card.get("service_budget_ms", 0))
    for r in rows:
        if r["name"] in ("total.p95", "error_rate"):
            print(f"{r['arm']:10} {r['level']:8} {r['name']:11} {r['value']} {r['unit']} ({r['detail']})")
    return 0
