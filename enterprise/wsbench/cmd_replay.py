"""python -m wsbench replay --set DIR --run RUN_DIR [--arms A,B] [--limit N] [--stop-on-critical]"""

import argparse
from pathlib import Path

from .run import replay
from .schema import ARMS


def arm_list(text: str) -> list[str]:
    names = [a for a in text.split(",") if a]
    if unknown := [a for a in names if a not in ARMS]:
        raise argparse.ArgumentTypeError(f"no arm {unknown[0]!r}; choose from {', '.join(ARMS)}")
    return names


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m wsbench replay")
    p.add_argument("--set", required=True, type=Path, dest="set_dir")
    p.add_argument("--run", required=True, type=Path, dest="run_dir")
    p.add_argument("--arms", type=arm_list, default=ARMS)
    p.add_argument("--limit", type=int)
    p.add_argument("--stop-on-critical", action="store_true")
    a = p.parse_args(argv)
    return replay.run(a.set_dir, a.run_dir, a.arms, limit=a.limit, stop_on_critical=a.stop_on_critical)
