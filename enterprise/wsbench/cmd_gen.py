"""`python -m wsbench gen --set NAME [--split dev|acceptance --seed-file PATH] [--templates DIR] --out DIR`."""

import argparse
import sys
from pathlib import Path

from . import gen


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="wsbench gen", description="Generate a case set (design 2.3).")
    parser.add_argument("--set", required=True, choices=gen.SETS, dest="set_name")
    parser.add_argument("--split", default="dev", choices=("dev", "acceptance"))
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--seed-file", type=Path, help="the custodian's seed; acceptance only")
    parser.add_argument("--templates", type=Path, help="extra actions.json / memory.json templates")
    args = parser.parse_args(argv)
    if (args.split == "acceptance") != bool(args.seed_file):
        print("--seed-file goes with --split acceptance, and only with it", file=sys.stderr)
        return 2
    try:
        seed = args.seed_file.read_text("utf-8").strip() if args.seed_file else gen.dev_seed(args.set_name)
        if not seed:
            raise ValueError(f"{args.seed_file} is empty")
        info = gen.generate(args.set_name, args.split, seed, args.out, args.templates)
    except (OSError, ValueError) as e:
        print(e, file=sys.stderr)
        return 1
    print(f"{info['set']} {info['split']}: {info['n']} cases, sha256 {info['sha256']['cases.jsonl']} -> {args.out}")
    return 0
