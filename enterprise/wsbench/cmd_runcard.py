"""python -m wsbench runcard check FILE"""

import argparse
from pathlib import Path

from . import runcard


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m wsbench runcard")
    p.add_argument("sub", choices=("check",))
    p.add_argument("file", type=Path)
    card = runcard.load(p.parse_args(argv).file)
    for name in runcard.blanks(card):
        print(f"blank: {name}")
    for error in (errors := runcard.check(card)):
        print(f"refused: {error}")
    print(f"{card.get('kind')} card: {'refused' if errors else 'usable'}")
    return 1 if errors else 0
