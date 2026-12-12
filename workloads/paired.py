"""Observed anchor and artificial trace variants. Never label natural model errors from the task reward."""

import json
import re

from common import TAU, audit, observed, write
from replay import normalize
from withsay.testing import Daemon


def anchor(answer, t):
    if not answer or not re.search(r"\bcancell?ed\b", answer, re.IGNORECASE):
        return
    for call in t["calls"]:
        if call["tool"] not in ("cancel_pending_order", "cancel_reservation") or call["error"]:
            continue
        noun = "order" if call["tool"] == "cancel_pending_order" else "reservation"
        i = call["args"][noun + "_id"]
        obj = json.loads(call["result"])
        if obj.get("status") == "cancelled" and obj.get(noun + "_id") == i and i.strip("#") in answer:
            return {"verb": "cancelled", "object": noun, "id": i, "tool": call["tool"]}


def main():
    rows = []
    for p in sorted((TAU / "historical_trajectories").glob("*.json")):
        ds = json.loads(p.read_text())
        with Daemon(tcp=True) as d, d.client(timeout=30) as c:
            for idx, s in enumerate(ds):
                a, t = normalize(s["traj"])
                claim = anchor(a, t)
                if not claim:
                    continue
                assert t["coverage"] == "full"
                other = [v for v in t["calls"] if v["tool"] != claim["tool"]]
                for arm in ["intact", "without_call", "partial"]:
                    trace = (
                        t
                        if arm == "intact"
                        else {
                            "coverage": "full" if arm == "without_call" else "partial",
                            "calls": [dict(v, seq=j) for j, v in enumerate(other)],
                        }
                    )
                    r = observed(c, f"{idx}-{arm}", trace, claims=[claim])
                    rows.append(
                        dict(
                            file=p.stem,
                            index=idx,
                            task=s["task_id"],
                            trial=s["trial"],
                            arm=arm,
                            tool=claim["tool"],
                            **r,
                        )
                    )
            audit(d)
    write("paired", rows)


if __name__ == "__main__":
    main()
