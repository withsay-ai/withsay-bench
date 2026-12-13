"""python -m wsbench resume RUN_DIR: run every scheduled withdrawal checkpoint whose time has passed."""

import argparse
from pathlib import Path

from .run import withdrawal


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m wsbench resume")
    p.add_argument("run_dir", type=Path)
    return withdrawal.resume(p.parse_args(argv).run_dir)
