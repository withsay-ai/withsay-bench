"""python -m wsbench live --tasks DIR --run RUN_DIR --adapter scripted|replay:PATH|live:NAME [...] [--allow-paid]"""

import argparse
import sys
from pathlib import Path

from .interfaces import NotConfigured
from .run import adapters, live


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m wsbench live")
    p.add_argument("--tasks", required=True, type=Path)
    p.add_argument("--run", required=True, type=Path, dest="run_dir")
    p.add_argument("--adapter", required=True, action="append", help="one per model family")
    p.add_argument("--allow-paid", action="store_true", help="live: adapters spend money")
    p.add_argument("--limit", type=int, help="tasks")
    a = p.parse_args(argv)
    try:
        built = [adapters.build(spec, allow_paid=a.allow_paid) for spec in a.adapter]
    except (NotConfigured, ValueError, OSError) as e:
        print(e, file=sys.stderr)
        return 2
    return live.run(a.tasks, a.run_dir, built, limit=a.limit)
