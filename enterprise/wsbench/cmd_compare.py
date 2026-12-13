"""python -m wsbench compare RUN_A RUN_B: exit 0 no difference, 1 differences, 2 a run cannot be read."""

import argparse
import sys
from pathlib import Path

from . import compare


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m wsbench compare")
    p.add_argument("a", type=Path)
    p.add_argument("b", type=Path)
    args = p.parse_args(argv)
    try:
        found = compare.differences(args.a, args.b)
    except (OSError, ValueError) as e:
        print(e, file=sys.stderr)
        return 2
    print("\n".join(found) if found else "no difference in scores or input digests (timings not compared)")
    return 1 if found else 0
