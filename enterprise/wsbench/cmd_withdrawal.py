"""python -m wsbench withdrawal --set DIR --run RUN_DIR [--clock sim|wall] [--arms A,B] [--limit N]"""

import argparse
from pathlib import Path

from .cmd_replay import arm_list
from .run import withdrawal
from .schema import ARMS


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m wsbench withdrawal")
    p.add_argument("--set", required=True, type=Path, dest="set_dir")
    p.add_argument("--run", required=True, type=Path, dest="run_dir")
    p.add_argument("--clock", choices=("sim", "wall"), default="sim")
    p.add_argument("--arms", type=arm_list, default=ARMS)
    p.add_argument("--limit", type=int)
    a = p.parse_args(argv)
    return withdrawal.run(a.set_dir, a.run_dir, a.arms, clock=a.clock, limit=a.limit)
