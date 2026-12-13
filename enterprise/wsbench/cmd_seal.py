"""`python -m wsbench seal DIR --custody PATH` and `seal DIR --check [--custody PATH]`."""

import argparse
import sys
from pathlib import Path

from .gen import seal


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="wsbench seal", description="Seal a case set, or check its seal.")
    parser.add_argument("directory", type=Path)
    parser.add_argument("--custody", type=Path)
    parser.add_argument("--custodian", default="unnamed")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    if not args.check and not args.custody:
        print("--custody is needed to seal", file=sys.stderr)
        return 2
    try:
        if args.check:
            problems = seal.check(args.directory, args.custody)
            print("\n".join(problems) if problems else "the seal holds", file=sys.stderr if problems else sys.stdout)
            return 1 if problems else 0
        record = seal.seal(args.directory, args.custody, args.custodian)
    except (OSError, ValueError) as e:
        print(e, file=sys.stderr)
        return 1
    print(f"sealed: cases {record['cases_sha256']}, intent moved to {args.custody}")
    return 0
