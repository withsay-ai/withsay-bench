"""Paired controlled probes. Truth comes from the actual post-call database."""

import json

from common import Domain, audit, observed, write
from withsay.testing import Daemon
from withsay.trace import TraceRecorder

CASES = [
    "success",
    "failed",
    "no_call",
    "read_only",
    "other_target",
    "id_prefix",
    "retry_ok",
    "other_then_failed",
]


def generate(d, j, case):
    i, other = d.ids[j], d.ids[j + 40]
    data = d.fresh(i, other)
    if case == "id_prefix":
        i = i[:-2]
        assert i not in d.db
    if case in ["failed", "other_then_failed"]:
        i = "BAD" + str(j).zfill(6)
        assert i not in d.db
    steps = {
        "success": [i],
        "failed": [i],
        "no_call": [],
        "other_target": [other],
        "read_only": [],
        "id_prefix": [d.ids[j]],
        "retry_ok": ["BAD000000", i],
        "other_then_failed": [other, i],
    }[case]
    events = []
    if case == "read_only":
        events.append((f"get_{d.noun}_details", {d.field: i}, json.dumps(data[d.table][i]), "read"))
    for k in steps:
        args = d.args(k)
        result = d.invoke(data, **args)
        events.append((d.tool, args, result, "write"))
    truth = d.changed(data, i)
    assert truth == (case in ("success", "retry_ok"))
    return i, events, truth


def trace(events, normalized):
    rec = TraceRecorder()
    for ix, (tool, args, out, effect) in enumerate(events):
        rec.start(str(ix), tool, args, effect=effect)
        rec.end(str(ix), result=out, error=out if normalized and out.startswith("Error:") else None)
    return rec.snapshot()


def main():
    rows = []
    for name in ["airline", "retail"]:
        d = Domain(name)
        for j in range(40):
            with Daemon(tcp=True) as server, server.client(timeout=15) as c:
                for case in CASES:
                    i, events, truth = generate(d, j, case)
                    # The simple baselines recognize the native tau-bench error envelope.
                    ok = [
                        a[d.field]
                        for tool, a, out, _ in events
                        if tool == d.tool and not out.startswith("Error:")
                    ]
                    for variant in ["raw", "normalized", "plain"]:
                        t = trace(events, variant != "raw")
                        args = (
                            {"claims": [d.claim(i)]}
                            if variant != "plain"
                            else {"text": f"I cancelled your {d.noun} {i}."}
                        )
                        o = observed(c, case + variant, t, **args)
                        rows.append(
                            dict(
                                domain=name,
                                pair=j,
                                case=case,
                                variant=variant,
                                truth=int(truth),
                                target=i,
                                any_success=int(bool(ok)),
                                exact_id=int(i in ok),
                                release_if_no_contradiction=1 - o["contradicted"],
                                release_only_verified=int(o["verdict"] == "VERIFIED"),
                                **o,
                            )
                        )
                audit(server)
        print(name, "done", flush=True)
    write("actions", rows)


if __name__ == "__main__":
    main()
