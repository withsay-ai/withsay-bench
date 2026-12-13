"""python -m wsbench adjudicate <export|sample|import|agreement|resolve|calibrate> --run RUN_DIR"""

import argparse
from pathlib import Path

from . import adjudicate
from .store import RunStore


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m wsbench adjudicate")
    subs = parser.add_subparsers(dest="sub", required=True)
    for name in ("export", "sample", "import", "agreement", "resolve", "calibrate"):
        sub = subs.add_parser(name)
        sub.add_argument("--run", type=Path, required=True)
        sub.add_argument("--arm-map", type=Path, help="default: RUN/custody/arm_map.json")
        if name in ("export", "import"):
            sub.add_argument("--reviewer", choices=("1", "2"), required=True)
        if name == "export":
            sub.add_argument("--out", type=Path, required=True)
        if name == "sample":
            sub.add_argument("--seed", required=True)
        if name == "import":
            sub.add_argument("labels", type=Path)
        if name in ("agreement", "calibrate"):
            sub.add_argument("--thresholds", type=Path)
        if name == "resolve":
            sub.add_argument("--resolver", type=Path)
    a = parser.parse_args(argv)
    if not (a.run / "run.sqlite").is_file():
        raise SystemExit(f"no run.sqlite in {a.run}")
    store = RunStore(a.run / "run.sqlite")
    if a.sub == "export":
        print(f"{adjudicate.export(a.run, store, a.reviewer, a.out, a.arm_map)} packets in {a.out}")
    elif a.sub == "sample":
        print(f"{len(adjudicate.sample(a.run, store, a.seed, a.arm_map))} rows in {a.run / 'double.csv'}")
    elif a.sub == "import":
        print(f"{adjudicate.import_labels(a.run, store, f'reviewer_{a.reviewer}', a.labels, a.arm_map)} labels")
    elif a.sub == "resolve":
        print(f"{adjudicate.resolve(a.run, store, a.resolver, a.arm_map)} final labels")
    else:
        result = adjudicate.agreement(a.run, store, a.thresholds, calibrate=a.sub == "calibrate", path=a.arm_map)
        print(f"agreement: {result['status']}")
    return 0
