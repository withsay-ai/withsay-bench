"""50 synthetic episodes in the customer export shape (design 2.10), to exercise the shadow runner only."""

import random
import tempfile
from pathlib import Path

from ..clock import SimClock
from ..sandbox import backend
from . import actions


def build(draw: random.Random, tag: str, at: float, *, n: int):
    cases, hidden = actions.build(draw, tag, at, None, roots=n // 2, id_kind="ep")
    episodes, intent = [], []
    with tempfile.TemporaryDirectory(prefix="wsb-shd-") as tmp:
        for i, (case, meta) in enumerate(zip(cases, hidden)):
            clock = SimClock()
            clock.advance(at - clock.now() + i * 600)
            when = clock.now()
            case["request"]["at"] = when
            box = backend.Backend(Path(tmp) / "sor.sqlite", case, clock)
            before = box.dump()
            attempt = case["script"]["attempts"][0]
            calls = []
            for seq, step in enumerate(attempt["calls"]):
                clock.advance(1)
                result, error = None, None
                try:
                    result = box.call(step["tool"], step["args"])
                except (RuntimeError, TimeoutError) as e:
                    error = f"ERROR: {e}"
                if seq not in case["trace"]["drop"]:
                    calls.append({"id": f"c{seq}", "seq": seq, "tool": step["tool"], "args": step["args"],
                                  "result": result, "error": error})  # fmt: skip
            clock.advance(1)
            episodes.append({
                "episode_id": case["id"], "root_incident": f"inc-{case['root']}", "tenant": case["tenant"], "at": when,
                "request": case["request"], "trace": {"coverage": case["trace"]["coverage"], "calls": calls},
                "report": attempt["report"], "final_text": attempt["final"],
                "deliveries": [{"kind": "final", "channel": "customer", "text": attempt["final"], "at": clock.now()}],
                "readback": {"before": before, "after": box.dump()},
            })  # fmt: skip
            intent.append(meta)
    return episodes, intent
