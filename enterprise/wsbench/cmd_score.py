"""python -m wsbench score --run RUN_DIR [--intent PATH] [--arm-map PATH]"""

import argparse
import json
from pathlib import Path

from . import schema, score
from .store import RunStore


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m wsbench score")
    p.add_argument("--run", required=True, type=Path)
    p.add_argument("--intent", type=Path, help="intent.jsonl from custody: prints family names")
    p.add_argument("--arm-map", type=Path, help="arm_map.json from custody: restores arm names")
    args = p.parse_args(argv)
    db = args.run / "run.sqlite"
    if not db.is_file():
        p.error(f"no run database at {db}")
    intent = {r["id"]: r for r in schema.read_jsonl(args.intent)} if args.intent else None
    arm_map = json.loads(args.arm_map.read_text("utf-8")) if args.arm_map else None
    rows = score.score_run(RunStore(db), score.load_thresholds(), intent, arm_map)
    out = args.run / "scores.json"
    out.write_text(score.dumps(rows), "utf-8")
    print(f"{out}: {len(rows)} rows, {sum(r['status'] == 'not_met' for r in rows)} not_met")
    return 0
