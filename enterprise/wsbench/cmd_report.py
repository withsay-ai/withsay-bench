"""python -m wsbench report --run RUN_DIR: exit 0 when the report was written, whatever it says."""

import argparse
from pathlib import Path

from . import report


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m wsbench report")
    p.add_argument("--run", required=True, type=Path)
    run = p.parse_args(argv).run
    if not run.is_dir():
        p.error(f"no run directory at {run}")
    results = report.write(run)
    print(f"{run / 'report.md'}: canaries {'behaved' if results['canaries']['valid'] else 'DID NOT behave (run invalid)'}; "
          f"{len(results['not_run'])} items not run")  # fmt: skip
    return 0
