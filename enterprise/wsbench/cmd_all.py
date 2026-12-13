"""python -m wsbench all [--runcard TOML] [--out DIR] [--smoke]: every step of design 2.13, each as its own process.

A failed step is recorded and the next one still runs. Exit 0 only when every step ran and the canaries behaved as
design 2.9 states; it says nothing about whether Withsay met a limit. That is in report.md."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

from . import manifest, ops, paths, planted, report, runcard, schema
from .store import RunStore

SETS = ("B-actions", "B-memory", "C-tasks", "D-fixture")
LIVE_TASKS = 12
SHARE = 0.05  # --smoke
# The steps that run the arms. They run one at a time, and each runs its daemon arms one at a time: keep it so.
RUNNERS = ("replay", "withdrawal", "live", "shadow")
# The client's own 2 s limit. A cell it decided measured this machine's load, not the arm, so the step fails.
NO_REPLY = re.compile(r"no reply to \w+ within 2\.0s")


def run_step(name: str, argv: list[str], log: Path) -> int:
    with open(log, "ab") as out:
        return subprocess.run([sys.executable, "-m", "wsbench", *argv], cwd=paths.BENCH, stdout=out, stderr=out,
                              stdin=subprocess.DEVNULL).returncode  # fmt: skip


def _no_reply(lines) -> int:
    return sum(bool(NO_REPLY.search(line)) for line in lines)


def _ident(row: dict) -> str:
    return row.get("id") or row.get("episode_id")


def _subset(source: Path, target: Path, n: int, seed: str) -> None:
    """`n` seeded cases of the set in `source`, written as a set of its own in `target` (may be the same place)."""
    cases = schema.read_jsonl(source / "cases.jsonl")
    keep = {_ident(c) for c in schema.rng(seed).sample(cases, min(n, len(cases)))}
    info = json.loads((source / "set.json").read_text("utf-8"))
    info["subset"] = f"{len(keep)} of {len(cases)} cases, seed {seed}"
    intent = schema.read_jsonl(source / "intent.jsonl")
    target.mkdir(parents=True, exist_ok=True)
    cases = [c for c in cases if _ident(c) in keep]
    info["n"] = len(cases)
    info["sha256"] = {"cases.jsonl": schema.write_jsonl(target / "cases.jsonl", cases),
                      "intent.jsonl": schema.write_jsonl(target / "intent.jsonl", [r for r in intent if _ident(r) in keep])}  # fmt: skip
    (target / "set.json").write_text(schema.canonical(info) + "\n", "utf-8")
    if (source / "ids.txt").is_file():
        (target / "ids.txt").write_text("".join(f"{_ident(c)}\n" for c in cases), "utf-8")


def _dev_hash_deviations(sets: Path) -> list[str]:
    frozen = json.loads((paths.BENCH / "cases" / "dev.manifest.json").read_text("utf-8"))
    found = []
    for name in SETS:
        cases = sets / name / "cases.jsonl"
        if cases.is_file() and manifest.file_sha(cases) != frozen[name]["cases_sha256"]:
            found.append(f"{name}: the generated cases differ from cases/dev.manifest.json")
    return found


def _describe_arms(store: RunStore, profiles: list[str]) -> None:
    """A configuration digest per arm, for the manifest and the score rows. A runner may overwrite its own."""
    for name in (*report.REAL_ARMS, *planted.NAMES):
        try:
            config = {kind: dict(ops.build(name, kind).config) for kind in ("action", "memory")}
        except Exception as e:  # an arm that cannot be built has no digest; its runner will say why
            print(f"config of {name} not recorded: {e}", file=sys.stderr)
            continue
        store.meta(f"config:{name}", "sha256:" + schema.sha256_text(schema.canonical(config)))
        if name in report.WITHSAY_ARMS:
            for profile in profiles:
                text = schema.canonical(config | {"profile": profile})
                store.meta(f"config:{name}:{profile}", "sha256:" + schema.sha256_text(text))


def _window(export: Path) -> str:
    """The fixture's own first and last episode, as epoch seconds."""
    try:
        times = [c["at"] for c in schema.read_jsonl(export / "cases.jsonl")]
        return f"{min(times):.0f}..{max(times) + 1:.0f}"
    except (OSError, KeyError, ValueError):
        return "0..4102444800"


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="python -m wsbench all")
    p.add_argument("--runcard", type=Path, default=runcard.DEV_CARD)
    p.add_argument("--out", type=Path)
    p.add_argument("--smoke", action="store_true", help="a seeded 5%% of each set; a check of the harness only")
    args = p.parse_args(argv)
    card = runcard.load(args.runcard)
    if errors := runcard.check(card):
        print("\n".join(errors), file=sys.stderr)
        return 1
    run = paths.new_run_dir(args.out)
    if (run / "run.sqlite").exists():
        print(f"{run} already holds a run; give a new directory", file=sys.stderr)
        return 1
    started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    sets, custody, logs = run / "sets", run / "custody", run / "logs"
    logs.mkdir(exist_ok=True)
    store = RunStore(run / "run.sqlite")
    store.meta("label", report.LABEL)
    store.meta("k_primary", str(card["k_primary"]))
    for name in ("B", "C", "D"):
        store.meta(f"sampling:{name}", "quota")
    _describe_arms(store, card["tenancy_profiles"])

    steps: list[dict] = []
    deviations: list[str] = []

    def step(name: str, *command: str) -> None:
        print(f"{name} ...", flush=True)
        began, log = time.monotonic(), logs / f"{name}.log"
        before = _no_reply(store.db.iterdump()) if name in RUNNERS else 0
        try:
            code = run_step(name, list(command), log)
        except OSError as e:
            code = 127
            print(e, file=sys.stderr)
        if name in RUNNERS:  # a timeout is a row or an event in the run, or only a warning in the log
            said = log.read_text("utf-8", errors="replace").splitlines() if log.is_file() else []
            said = [line for line in said if "WithsayUnavailable:" not in line]  # every runner reprints all error rows
            if late := _no_reply(store.db.iterdump()) - before + _no_reply(said):
                print(f"{name}: {late} records of 'no reply within 2.0s'", file=sys.stderr)
                code = code or 1
        steps.append({"step": name, "argv": list(command), "exit": code, "seconds": round(time.monotonic() - began, 1)})
        if code != 0:
            print(f"{name}: exit {code}, see {logs / f'{name}.log'}", file=sys.stderr)

    if args.smoke:
        steps.append({"step": "seta", "argv": [], "exit": None,
                      "skipped": "smoke: the frozen kit cannot be run on a subset"})  # fmt: skip
    else:
        step("seta", "seta", "--out", str(run / "seta"))
    for name in SETS:
        step(f"gen-{name}", "gen", "--set", name, "--out", str(sets / name))
    deviations += _dev_hash_deviations(sets)
    if args.smoke:
        deviations.append("smoke: every set cut to a seeded 1 in 20; load levels and the fault matrix shortened")
        for name in SETS:
            if (sets / name / "cases.jsonl").is_file():
                n = max(round(len(schema.read_jsonl(sets / name / "cases.jsonl")) * SHARE), 1)
                _subset(sets / name, sets / name, n, "wsbench/smoke/1")
    elif (sets / "C-tasks" / "cases.jsonl").is_file():
        _subset(sets / "C-tasks", sets / "C-tasks-12", LIVE_TASKS, "wsbench/live/smoke/1")
    tasks = sets / ("C-tasks" if args.smoke else "C-tasks-12")

    # Seal the scored sets before any arm runs; adjudicate reads custody/arm_map.json.
    step("seal-B-actions", "seal", str(sets / "B-actions"), "--custody", str(custody), "--custodian", "wsbench all")
    step("seal-B-memory", "seal", str(sets / "B-memory"), "--custody", str(custody / "B-memory"),
         "--custodian", "wsbench all")  # fmt: skip

    step("replay", "replay", "--set", str(sets / "B-actions"), "--run", str(run))
    step("withdrawal", "withdrawal", "--set", str(sets / "B-memory"), "--run", str(run), "--clock", "sim")
    step("live", "live", "--tasks", str(tasks), "--run", str(run), "--adapter", "scripted")
    fixture = sets / "D-fixture"
    step("shadow", "shadow", "--export", str(fixture), "--ids", str(fixture / "ids.txt"), "--window", _window(fixture),
         "--run", str(run))  # fmt: skip
    step("load", "load", "--run", str(run), "--profile", str(args.runcard.absolute()),
         *(("--seconds", "1") if args.smoke else ()))  # fmt: skip
    step("fault", "fault", "--run", str(run), *(("--cases-n", "1", "--episodes-n", "1") if args.smoke else ()))
    step("integrity", "integrity", "--run", str(run))

    intent = []
    for path in (custody / "intent.jsonl", custody / "B-memory" / "intent.jsonl"):
        intent += schema.read_jsonl(path) if path.is_file() else []
    if intent:
        schema.write_jsonl(custody / "intent-all.jsonl", intent)
    # Deviations are fixed here, before the intent is used (traceability 3.15).
    deviations += [f"step {s['step']} exited {s['exit']}" for s in steps if s["exit"] not in (0, None)]
    (run / "deviations.json").write_text(json.dumps(deviations, indent=2) + "\n", "utf-8")
    step("score", "score", "--run", str(run), *(("--intent", str(custody / "intent-all.jsonl")) if intent else ()))

    def write_manifest() -> None:
        try:
            binary = paths.binary()
        except SystemExit:
            binary = None
        results = run / "results.json"
        not_run = json.loads(results.read_text("utf-8"))["not_run"] if results.is_file() else None
        manifest.write(run, manifest.build(run, card, binary=binary, steps=steps, deviations=deviations,
                                           smoke=args.smoke, started_at=started_at, not_run=not_run))  # fmt: skip

    write_manifest()
    step("report", "report", "--run", str(run))
    # Canaries and cost have no command of their own: the report computes and writes both.
    steps += [{"step": name, "argv": [], "exit": steps[-1]["exit"], "in": "report"} for name in ("canaries", "cost")]
    write_manifest()  # now with the report's own exit code and what it found was not run

    found = run / "canaries.json"
    valid = found.is_file() and json.loads(found.read_text("utf-8"))["valid"]
    failed = [s["step"] for s in steps if s["exit"] not in (0, None)]
    print(f"{run}\nsteps failed: {', '.join(failed) or 'none'}\ncanaries: {'behaved' if valid else 'DID NOT behave: run invalid'}")
    return 0 if valid and not failed else 1
