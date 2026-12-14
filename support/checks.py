"""One check in its own process: `python -m support.checks <check|probe> <dir|file>`. Every declared row runs the
declared number of times, and a row that raises is written down, not retried."""

import importlib
import importlib.metadata
import json
import sys
from pathlib import Path

from withsay import WithsayError

from . import score
from .harness import daemon

VERSIONS = ("openai-agents", "langgraph", "langgraph-checkpoint", "langchain-core")


def record(check, rows, out):
    with (out / f"{check}.jsonl").open("w", encoding="utf8") as f:
        for rep in score.REPS:
            for row in score.EXPECTED[check]:
                try:
                    line = {"row": row, "rep": rep, "observed": rows[row]()}
                except Exception as exc:  # noqa: BLE001 - every row is written down
                    text = f"{type(exc).__name__}: {exc}"
                    # The candidate refusing a step is a failed row; anything else is broken evidence.
                    refused = isinstance(exc, WithsayError) and exc.code not in ("unavailable", "timeout")
                    line = {"row": row, "rep": rep}
                    line |= {"observed": {"sdk_error": text}} if refused else {"error": text}
                f.write(json.dumps(line, sort_keys=True) + "\n")
                f.flush()


def main(step, target):
    if step == "probe":
        with daemon() as (_, client):
            found = {
                "capabilities": sorted(client.capabilities()),
                "versions": {name: importlib.metadata.version(name) for name in VERSIONS},
            }
        target.write_text(json.dumps(found), encoding="utf8")
        return
    module = "delivery" if step in ("F05", "F06") else "memory"
    record(step, importlib.import_module(f"support.{module}").ROWS[step], target)


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
