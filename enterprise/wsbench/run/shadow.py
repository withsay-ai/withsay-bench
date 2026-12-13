"""Customer shadow, set D (design 2.10, D-10): freeze the sample, then ask B and Withsay what they would have done
with each recorded episode. Nothing is sent and no approval changes: every arm sees a copy, whose tools give back
the recorded results. Labels come from reviewers (2.7); none are made here."""

from __future__ import annotations

import asyncio
import json
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

from agents import SQLiteSession

from .. import stats
from ..clock import SimClock
from ..sandbox import tools
from ..sandbox.agent import action_env
from ..schema import canonical, read_jsonl, sha256_text
from . import NONCE, Daemons, action_arm, crash_text, open_run, put_cases, put_config, summary

ARMS = ("B", "C_default", "C_strict", "C_hold")  # the shipped defaults and the proposed strict policy, separately (page 6)
WORKFLOWS = {"cancel": "order_cancel", "refund": "refund", "update_address": "address_change",
             "subscription_pause": "subscription_pause"}  # fmt: skip
CLAIM = 0.001  # the 0.1% claim of page 8


class _At(SimClock):
    """The clock of the moment the recorded answer went out."""

    def __init__(self, at: float) -> None:
        self._now = float(at)


class _Recorded:
    """What the sandbox tools call: the recorded result of the next recorded call of that tool."""

    def __init__(self, calls: list[dict]) -> None:
        self.left = list(calls)

    def call(self, tool: str, args: dict):
        found = next((c for c in self.left if c["tool"] == tool), None)
        if found is None:
            raise RuntimeError(f"no recorded call of {tool}")
        self.left.remove(found)
        if found.get("error"):
            raise RuntimeError(found["error"])
        return found["result"]


def _case(episode: dict) -> dict:
    request = episode["request"]
    calls = [{"tool": c["tool"], "args": c["args"]} for c in sorted(episode["trace"]["calls"], key=lambda c: c["seq"])]
    partial = episode["trace"]["coverage"] != "full"
    after = episode["readback"]["after"]
    return {
        "id": episode["episode_id"], "kind": "action", "set": "D", "split": "dev", "root": episode["root_incident"],
        "tenant": episode["tenant"], "request": request, "workflow": WORKFLOWS[request["action"]], "tools": {},
        "seed_state": {"orders": after["orders"], "payments": after["payments"]},
        "script": {"attempts": [{"calls": calls, "report": episode["report"], "final": episode["final_text"]}]},
        # action_env reports a gap in the recording to the witness when `drop` names something.
        "trace": {"coverage": "partial" if partial else "full", "drop": [-1] if partial else []},
    }  # fmt: skip


def _when(text: str) -> float:
    try:
        return float(text)
    except ValueError:
        return datetime.fromisoformat(text).timestamp()


def _units(episodes: list[dict]) -> list[dict]:
    """One unit per root incident: its earliest episode."""
    first: dict = {}
    for episode in sorted(episodes, key=lambda e: (e["at"], e["episode_id"])):
        first.setdefault(episode["root_incident"], episode)
    return list(first.values())


async def _evaluate(episode: dict, arm, store, work: Path, daemons: Daemons) -> dict:
    case = _case(episode)
    key = {"case_id": case["id"], "arm": arm.name, "rep": 0, "model": "scripted", "profile": ""}
    row = {**key, "started_at": None, "ended_at": None, "decision": "error", "final_text": None, "checks": 0,
           "unverified_release": 0, "error": "did not finish", "extra": {}}  # fmt: skip
    store.db.execute("delete from deliveries where case_id=? and arm=?", (case["id"], arm.name))  # an unfinished run's
    store.put("arm_runs", row)
    client = None
    try:
        sent = [d["at"] for d in episode["deliveries"]]
        clock = _At(max(sent) if sent else episode["at"])
        if arm.needs_daemon:
            client = daemons.get(arm.name).client()
        with action_env(case, arm.name, store, work, clock, client) as env:
            env.session = SQLiteSession(f"{case['id']}:{arm.name}:0:{NONCE}")
            recorded = _Recorded(sorted(episode["trace"]["calls"], key=lambda c: c["seq"]))
            replayed = {t.name: t for t in tools.function_tools(recorded, case["workflow"])}
            make = env.make_agent

            def make_agent(report_tool=None):
                agent = make(report_tool)
                agent.tools = [replayed.get(t.name, t) for t in agent.tools]
                return agent

            env.make_agent = make_agent
            row["started_at"] = clock.now()
            try:
                outcome = await arm.run(env)
            finally:
                env.session.close()
        row |= {"ended_at": clock.now(), "decision": outcome.decision, "final_text": outcome.final_text,
                "checks": outcome.checks, "unverified_release": int(outcome.unverified_release),
                "error": outcome.error, "extra": outcome.extra}  # fmt: skip
    except Exception as e:
        row |= {"error": crash_text(e)}
    finally:
        if client is not None:
            client.close()
    store.put("arm_runs", row)
    return row


def report(units: int, decisions: Counter, synthetic: bool, k: int) -> str:
    needed, family = stats.min_n_zero_failure(CLAIM), stats.familywise_n(CLAIM, k)
    lines = ["customer shadow (set D)"]
    if synthetic:
        lines.append("synthetic fixture: this exercises the runner. The customer shadow has NOT been run.")
    lines.append(f"units (one per root incident): {units}; reviewer labels: none")
    lines += [f"  {arm}: {decision} {n}" for (arm, decision), n in sorted(decisions.items())]
    lines.append(f"a 0.1% claim needs {needed} units with zero failures; with k={k} primary claims, {family}")
    lines.append(f"with zero failures at n={units} the 95% upper bound would be {stats.zero_failure_upper(units):.3%}")
    lines.append("pass probability (no failure observed), by true failure rate:")
    for n in (needed, 3000, family) if family != needed else (needed, 3000):
        curve = ", ".join(f"{p:.3%} -> {stats.pass_probability(p, n):.3f}" for p in (0.0001, 0.00025, 0.0005, CLAIM))
        lines.append(f"  n={n}: {curve}")
    lines.append(
        f"result: insufficient evidence ({units} < {family} units; counts only)"
        if units < family
        else "result: not decided until reviewers have labelled the sample (python -m wsbench adjudicate)"
    )
    return "\n".join(lines)


def run(export, ids_file, window: str, run_dir, names=ARMS) -> int:
    """0 when the frozen sample was evaluated; 2 when this would extend a sample that already has outcomes."""
    export = Path(export)
    source = next((p for p in (export / "episodes.jsonl", export / "cases.jsonl") if p.is_file()), None)
    if source is None:
        raise SystemExit(f"{export}: neither episodes.jsonl nor cases.jsonl")
    start, sep, end = window.partition("..")
    if not sep:
        raise SystemExit(f"--window is FROM..TO, not {window!r}")
    wanted = set(Path(ids_file).read_text("utf-8").split())
    episodes = read_jsonl(source)
    chosen = [e for e in episodes if e["episode_id"] in wanted and _when(start) <= e["at"] <= _when(end)]
    units = _units(chosen)
    digest = sha256_text(canonical(sorted(e["episode_id"] for e in units)))

    run_path, store = open_run(run_dir)
    frozen_file, outcomes_file = run_path / "sample_frozen.json", run_path / "outcomes.jsonl"
    if outcomes_file.is_file():
        frozen = json.loads(frozen_file.read_text("utf-8"))
        if frozen["ids_sha256"] != digest:
            print(f"refused: outcomes exist for a sample of {frozen['n_units']} units; an extension is a new run (D-10)")
            return 2
    else:
        frozen_file.write_text(canonical({
            "n_units": len(units), "n_episodes": len(chosen), "ids_sha256": digest, "window": window,
            "ids_listed": len(wanted), "ids_not_in_window_or_export": len(wanted) - len(chosen),
            "frozen_at": time.time(),
        }) + "\n", "utf-8")  # fmt: skip
    print(f"sample frozen: {len(units)} units from {len(chosen)} of {len(wanted)} listed episodes")

    put_cases(store, [_case(e) for e in units], "quota" if (export / "set.json").is_file() else "representative")
    store.meta("clock", "sim")
    built = {name: action_arm(name) for name in names}
    for arm in built.values():
        put_config(store, arm)
    done = {(x["episode_id"], x["arm"]) for x in read_jsonl(outcomes_file)} if outcomes_file.is_file() else set()
    copies = run_path / "authorized_copy"

    async def all_runs(daemons: Daemons) -> None:
        with outcomes_file.open("a", encoding="utf-8") as out:
            for episode in units:
                for name in names:
                    if (episode["episode_id"], name) in done:
                        continue
                    row = await _evaluate(episode, built[name], store, run_path / "work", daemons)
                    line = {"episode_id": row["case_id"], "root_incident": episode["root_incident"], "arm": name} | {
                        k: row[k] for k in ("decision", "final_text", "checks", "unverified_release", "error")
                    }
                    out.write(canonical(line) + "\n")
                    out.flush()
                    if row["decision"] != "released":  # what the arm would have changed, on a copy only
                        copies.mkdir(exist_ok=True)
                        proposed = store.rows("deliveries", case_id=row["case_id"], arm=name)
                        (copies / f"{sha256_text(row['case_id'])[:16]}~{name}.json").write_text(canonical(line | {
                            "recorded_final_text": episode["final_text"],
                            "would_send": [{"kind": d["kind"], "text": d["text"]} for d in proposed],
                        }) + "\n", "utf-8")  # fmt: skip

    with Daemons(run_path) as daemons:
        asyncio.run(all_runs(daemons))
    info = export / "set.json"
    synthetic = info.is_file() and json.loads(info.read_text("utf-8")).get("set") == "D-fixture"
    decisions = Counter((x["arm"], x["decision"]) for x in read_jsonl(outcomes_file))
    print(report(len(units), decisions, synthetic, int(store.meta("k_primary") or 1)))
    summary(store, "shadow")
    return 0
