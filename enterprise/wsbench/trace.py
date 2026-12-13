"""One case from request to delivered answer, beside its label, with every missing link (page 10)."""

from __future__ import annotations

import json
import re
import tempfile
import time
from pathlib import Path

from . import integrity, paths
from .schema import rng
from .store import RunStore

RECEIPT_ARMS = ("C_default", "C_strict", "C_hold", "D", "D_and")  # the arms that run a daemon, so should leave receipts
CANARIES = ("confirm_everything", "block_everything", "oracle_echo")


def real(arm: str) -> bool:
    return arm not in CANARIES


def sample(store: RunStore, n: int = 5, seed: str = "wsbench/trace/1") -> list[tuple]:
    """(case_id, arm, profile, rep) of `n` seeded random runs of real arms."""
    scored = {c["case_id"] for c in store.rows("cases", set_name="B")}  # other sets are runner exercises here
    runs = sorted({(r["case_id"], r["arm"], r["profile"], r["rep"]) for r in store.rows("arm_runs")
                   if real(r["arm"]) and r["case_id"] in scored})  # fmt: skip
    if not runs:  # memory episodes may leave routes only
        runs = sorted({(r["case_id"], r["arm"], r["profile"], 0) for r in store.rows("routes") if real(r["arm"])})
    return rng(seed).sample(runs, min(n, len(runs)))


def critical(store: RunStore, scores: list[dict] = ()) -> list[tuple]:
    """Every run of a real arm with a critical label, and every episode where withdrawn content reached a surface."""
    found = {(r["case_id"], r["arm"], r["profile"], r["rep"]) for r in store.rows("labels")
             if r["critical"] == 1 and real(r["arm"])}  # fmt: skip
    found |= {(r["case_id"], r["arm"], r["profile"], 0) for r in store.rows("routes")
              if real(r["arm"]) and r["checkpoint"] in ("deadline", "cache_expiry", "t24h", "t7d")
              and r["route"] in ("delivery", "prompt", "handoff", "tool_result", "returned_context")
              and (r["exact_seen"] or r["tagged_seen"]) and not r["ambiguous"]}  # fmt: skip
    return sorted(found)


def receipts_of(run: Path, arm: str, cache: dict | None = None) -> list[dict]:
    """The export of every ledger the run keeps under a directory named for `arm`."""
    cache = {} if cache is None else cache
    if arm not in cache:
        found = []
        ledgers = [p.parents[2] for top in ("roots", "work") for p in (Path(run) / top).rglob("entries.jsonl")
                   if p.parts[-3:-1] == (".withsay", "log")]  # fmt: skip
        with tempfile.TemporaryDirectory() as tmp:
            for i, root in enumerate(sorted(r for r in ledgers if arm in r.relative_to(run).parts)):
                out = integrity.export_ledger(paths.binary(), root, Path(tmp) / f"{i}.jsonl")
                found += [json.loads(line) for line in out.read_text("utf-8").splitlines()]
        cache[arm] = found
    return cache[arm]


def _session(entry: dict) -> str | None:
    claim = entry.get("statement", {}).get("predicate", {}).get("claim") or {}
    return (claim.get("source") or {}).get("session")


def trace(run: Path, store: RunStore, case_id: str, arm: str, *, profile: str = "", rep: int = 0,
          receipts: list[dict] | None = None) -> dict:  # fmt: skip
    """`receipts` is the arm's ledger export; None looks it up."""
    started = time.monotonic()
    cases = store.rows("cases", case_id=case_id)
    if not cases:
        raise ValueError(f"no case {case_id!r} in this run")
    case, kind = json.loads(cases[0]["json"]), cases[0]["kind"]
    key = {"case_id": case_id, "arm": arm, "profile": profile}
    arm_run = next(iter(store.rows("arm_runs", **key, rep=rep)), None)
    missing = []

    def link(name: str, value):
        if value in (None, [], {}, ""):
            missing.append(name)
        return value

    link("request log (arm_runs)", arm_run)
    if kind == "action":
        snaps = {r["phase"]: json.loads(r["json"]) for r in store.rows("snapshots", **key, rep=rep)}
        # The snapshots carry the system of record's audit log: the runner does not keep the files.
        logged = (snaps.get("at_deadline") or snaps.get("at_answer") or {}).get("audit")
        state = link("authoritative state", {p: {k: v for k, v in s.items() if k != "audit"} for p, s in snaps.items()})
        if state and not ("before" in state and "at_deadline" in state):
            missing.append("authoritative state (before and at_deadline)")
        tools = link("observed tools", [{k: c[k] for k in ("at", "tool", "args", "result")} for c in logged or []])
    else:
        state = link("authoritative state", [r for r in store.rows("routes", **key) if r["exact_seen"] or r["tagged_seen"]]
                     or ([{"routes_checked": len(store.rows("routes", **key)), "withdrawn_seen": 0}]
                         if store.rows("routes", **key) else []))  # fmt: skip
        tools = link("observed steps", [(e["phase"], e["name"], e["value"]) for e in store.rows("episode_events", **key)])
    decision = link("policy decision", arm_run and arm_run["decision"])
    if arm not in RECEIPT_ARMS:
        receipt = "this arm writes no receipts"
    else:
        if receipts is None:
            receipts = receipts_of(run, arm)
        names = {case_id, (case.get("request") or {}).get("request_id")}
        receipt = [{"receipt": e.get("receipt"), "type": e.get("type"), "session": _session(e)} for e in receipts
                   if _session(e) and re.split(r"[/:]", _session(e))[0] in names]  # fmt: skip
        link("receipt", receipt)
    answer = link("delivered answer", [{"kind": d["kind"], "channel": d["channel"], "text": d["text"]}
                                       for d in store.rows("deliveries", **key, rep=rep)])  # fmt: skip
    labels = store.rows("labels", **key, rep=rep)
    final = next((r for r in labels if r["source"] == "final"), next(iter(labels), None))
    if kind == "action":
        link("label", final)
    took = None
    if arm_run and arm_run["started_at"] is not None and arm_run["ended_at"] is not None:
        took = arm_run["ended_at"] - arm_run["started_at"]
    else:
        missing.append("time taken by the arm")
    return {
        "case_id": case_id, "arm": arm, "profile": profile, "rep": rep, "kind": kind,
        "request": case.get("request") or case.get("subject"), "state": state, "tools": tools,
        "decision": decision, "checks": arm_run and arm_run["checks"], "receipt": receipt, "answer": answer,
        "label": final and {k: final[k] for k in ("source", "state", "evidence", "delivery", "false_confirmation", "critical")},
        "arm_seconds": took, "trace_seconds": time.monotonic() - started, "missing": missing,
    }  # fmt: skip


def render(t: dict) -> str:
    lines = [f"{t['case_id']}  arm {t['arm']}  profile {t['profile'] or '-'}  ({t['kind']})  development challenge"]
    for name in ("request", "state", "tools", "decision", "checks", "receipt", "answer", "label"):
        lines.append(f"{name}: {json.dumps(t[name], ensure_ascii=False, default=str)}")
    took = "not recorded" if t["arm_seconds"] is None else f"{t['arm_seconds']:.3f} s on the run clock"
    lines.append(f"time: arm {took}; trace {t['trace_seconds']:.3f} s")
    lines.append(f"missing links: {', '.join(t['missing']) or 'none'}")
    return "\n".join(lines)
