"""`python -m wsbench seta --out DIR`: exit 1 only when the frozen baseline is not reproduced."""

import argparse
import json
import sys
from pathlib import Path

from . import seta


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="wsbench seta")
    parser.add_argument("--out", required=True, type=Path)
    out = parser.parse_args(argv).out
    if failed := seta.run(out):
        print(f"{failed}: see {out / 'baseline.json'}", file=sys.stderr)
        return 1
    requirements = json.loads((out / "requirement.json").read_text())["requirements"]
    for name, found in requirements.items():
        print(f"{name}: {'not evaluated' if found['met'] is None else 'met' if found['met'] else 'NOT MET'}")
    return 0
