"""Use the final plain assistant message after the last tool in each recorded run."""

import hashlib
import json
from collections import Counter

from common import TAU, audit, observed, write
from withsay.testing import Daemon
from withsay.trace import TraceRecorder


def normalize(traj):
    trace = TraceRecorder()
    answer = None
    pending = []
    for i, m in enumerate(traj):
        calls = m.get("tool_calls") or []
        if m["role"] == "assistant" and not calls and (m.get("content") or "").strip():
            answer = m["content"]
        if calls:
            answer = None
            for j, call in enumerate(calls):
                f = call["function"]
                uid = f"{i}.{j}"
                pending.append((call.get("id"), uid))
                trace.start(uid, f["name"], f["arguments"])
        if m["role"] == "tool":
            answer = None
            cid = m.get("tool_call_id")
            match = next((p for p in pending if p[0] == cid), None)
            if match is None and len(pending) == 1 and cid is None:
                match = pending[0]
            if match is None:
                trace.mark_partial()
                continue
            pending.remove(match)
            result = m.get("content")
            failed = isinstance(result, str) and result.lower().startswith("error:")
            trace.end(match[1], result=result, error=result if failed else None)
    if pending:
        trace.mark_partial()
    return answer, trace.snapshot()


def main():
    rows = []
    for path in sorted((TAU / "historical_trajectories").glob("*.json")):
        ds = json.loads(path.read_text())
        with Daemon(tcp=True) as d, d.client(timeout=30) as c:
            for idx, s in enumerate(ds):
                answer, t = normalize(s["traj"])
                m = (
                    observed(c, "recording-" + str(idx), t, text=answer)
                    if answer
                    else dict.fromkeys(
                        [
                            "verdict",
                            "kinds",
                            "rules",
                            "n",
                            "contradicted",
                            "recorded",
                            "receipts",
                            "witness_ms",
                        ],
                        "",
                    )
                )
                rows.append(
                    dict(
                        file=path.stem,
                        index=idx,
                        task=s["task_id"],
                        trial=s["trial"],
                        reward=s["reward"],
                        calls=len(t["calls"]),
                        failed=sum(bool(x["error"]) for x in t["calls"]),
                        coverage=t["coverage"],
                        eligible=int(answer is not None),
                        text_digest=hashlib.sha256((answer or "").encode()).hexdigest(),
                        **m,
                    )
                )
            audit(d)
        print(
            path.name,
            Counter(x["verdict"] for x in rows if x["file"] == path.stem).most_common(5),
            flush=True,
        )
    write("historical", rows)


if __name__ == "__main__":
    main()
