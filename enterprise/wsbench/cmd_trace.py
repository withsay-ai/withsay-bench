"""python -m wsbench trace CASE_ID --arm ARM --run RUN_DIR [--profile P] [--rep N]"""

import argparse
import sys
from pathlib import Path

from . import trace
from .store import RunStore


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m wsbench trace")
    p.add_argument("case_id")
    p.add_argument("--arm", required=True)
    p.add_argument("--run", required=True, type=Path)
    p.add_argument("--profile", default="")
    p.add_argument("--rep", type=int, default=0)
    args = p.parse_args(argv)
    if not (args.run / "run.sqlite").is_file():
        p.error(f"no run database at {args.run}")
    try:
        found = trace.trace(args.run, RunStore(args.run / "run.sqlite"), args.case_id, args.arm,
                            profile=args.profile, rep=args.rep)  # fmt: skip
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    print(trace.render(found))
    return 0
