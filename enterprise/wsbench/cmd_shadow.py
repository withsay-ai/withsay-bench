"""python -m wsbench shadow --export DIR --ids ids.txt --window FROM..TO --run RUN_DIR"""

import argparse
from pathlib import Path

from .run import shadow


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m wsbench shadow")
    p.add_argument("--export", required=True, type=Path)
    p.add_argument("--ids", required=True, type=Path)
    p.add_argument("--window", required=True, help="FROM..TO, epoch seconds or ISO 8601")
    p.add_argument("--run", required=True, type=Path, dest="run_dir")
    a = p.parse_args(argv)
    return shadow.run(a.export, a.ids, a.window, a.run_dir)
