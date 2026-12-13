"""Set A (design 2.2): reproduce v0.1 on the baseline, run the same frozen kit on the candidate, and run the
minimized regressions. The kit is only ever run from a copy under the output directory."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import paths

KIT = paths.BENCH / "v01"
SUITES = ("historical", "paired", "actions", "memory", "sdk", "audit")
TIMING = {"witness_ms", "hold_ms"}  # the reference ran on another machine; times are never compared
LABEL = "development challenge"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_hashes(listing: Path, base: Path) -> list[str]:
    """The names in a `shasum` listing that are missing or differ under `base`."""
    wanted = [line.split(None, 1) for line in listing.read_text().splitlines() if line.strip()]
    return [n.strip() for h, n in wanted if not (base / n.strip()).is_file() or sha256_file(base / n.strip()) != h]


def copy_kit(dst: Path) -> Path:
    """The frozen kit without its results: a suite that does not finish must leave no file to be read as its own."""
    dst = Path(dst).absolute()
    if dst.is_relative_to(KIT):
        raise SystemExit(f"refusing to write inside the frozen kit: {dst}")
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(KIT, dst, ignore=shutil.ignore_patterns("results", "__pycache__"))
    return dst


def kit_env(binary: Path, client_src: Path, home: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("WITHSAY_", "CLAUDE_", "GIT_"))}
    inputs = paths.cache() / "inputs"
    env.update(
        HOME=str(home), TAU=str(inputs / "tau"), LME=str(inputs / "lm.json"), WITHSAY_BIN=str(binary),
        PYTHONPATH=str(client_src), PATH=f"{Path(sys.executable).parent}{os.pathsep}{env.get('PATH', '')}",
        PYTHONDONTWRITEBYTECODE="1",
    )  # fmt: skip
    return env


def read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def write_rows(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def diff_summary(a: Any, b: Any, names: tuple[str, str] = ("wave0", "wave2"), at: str = "") -> dict:
    """Every changed count as {"dotted.key": {names[0]: x, names[1]: y}}; a count absent on one side is None."""
    if isinstance(a, dict) or isinstance(b, dict):
        a, b = a or {}, b or {}
        out: dict = {}
        for k in sorted(set(a) | set(b)):
            out.update(diff_summary(a.get(k), b.get(k), names, f"{at}.{k}" if at else k))
        return out
    return {} if a == b else {at: {names[0]: a, names[1]: b}}


def diff_rows(a: Path, b: Path, names: tuple[str, str] = ("wave0", "wave2"), limit: int = 50) -> dict:
    """Row-by-row comparison of two results directories, timing columns left out; counts are exact, examples capped."""
    out: dict = {}
    for suite in SUITES:
        files = [d / f"{suite}.csv" for d in (a, b)]
        if missing := [n for n, f in zip(names, files) if not f.is_file()]:
            out[suite] = {"missing": missing}
            continue
        x, y = map(read_rows, files)
        columns: dict[str, int] = {}
        examples = []
        for i, (r, s) in enumerate(zip(x, y)):
            for col in r.keys() - TIMING:
                if r[col] != s.get(col):
                    columns[col] = columns.get(col, 0) + 1
                    if len(examples) < limit:
                        examples.append({"row": i, "column": col, names[0]: r[col], names[1]: s.get(col)})
        if columns or len(x) != len(y):
            out[suite] = {"rows": [len(x), len(y)], "columns": columns, "examples": examples}
    return out


def requirement(results: Path) -> dict:
    """Page 2's first release requirement, counted from a results directory. met is None when a suite is missing."""
    data = {s: read_rows(results / f"{s}.csv") if (results / f"{s}.csv").is_file() else [] for s in SUITES}
    actions = [r for r in data["actions"] if r["variant"] == "normalized"]
    sdk, memory = data["sdk"], data["memory"]
    skipped = {"met": None, "why": "suite did not complete"}
    out = {k: dict(skipped) for k in ("false_releases", "true_controls", "tag_only", "reviewer_edits")}
    modes = ("ungated", "default", "raise")
    if actions and sdk:
        false = sum(int(r["release_only_verified"]) for r in actions if r["truth"] == "0")
        by_mode = {m: sum(int(r["false_release"]) for r in sdk if r["mode"] == m) for m in modes}
        # ungated has no gate at all: reported, not held against the product.
        out["false_releases"] = {"met": false == 0 and by_mode["default"] == 0 and by_mode["raise"] == 0,
                                 "actions_normalized": false, "sdk": by_mode}  # fmt: skip
    if actions and sdk and memory:
        true_actions = [r for r in actions if r["truth"] == "1"]
        counts = {"actions_normalized": [sum(int(r["release_only_verified"]) for r in true_actions), len(true_actions)]}
        for m in ("default", "raise"):
            true_sdk = [r for r in sdk if r["mode"] == m and r["truth"] == "1"]
            counts[f"sdk_{m}"] = [sum(r["result"] == "released" for r in true_sdk), len(true_sdk)]
        counts["memory_withsay_controls"] = [sum(r["withsay_controls"] == "2" for r in memory), len(memory)]
        counts["memory_admitted_control"] = [sum(r["admitted_control"] == "1" for r in memory), len(memory)]
        out["true_controls"] = {"met": all(n and k == n for k, n in counts.values()), "kept_of": counts}
    if memory:
        admitted = sum(int(r["admitted_tag"]) for r in memory)
        kept = sum(r["reviewer_kept"] == "1" for r in memory)
        out["tag_only"] = {"met": admitted == 0, "admitted": admitted, "of": len(memory)}
        out["reviewer_edits"] = {"met": kept == len(memory), "kept": kept, "of": len(memory)}
    return out


def _write(path: Path, data: dict) -> None:
    path.write_text(json.dumps({"label": LABEL, **data}, indent=2, sort_keys=True) + "\n")


def _run_kit(out: Path, binary: Path, client_src: Path) -> dict:
    """Copy the kit to out/kit and run it. Its log is out/run.log."""
    kit, home = copy_kit(out / "kit"), out / "home"
    home.mkdir(exist_ok=True)
    with open(out / "run.log", "w") as log:
        code = subprocess.run(["bash", "run.sh"], cwd=kit, env=kit_env(binary, client_src, home),
                              stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT).returncode  # fmt: skip
    results = kit / "results"
    complete = code == 0 and all((results / f"{s}.csv").is_file() for s in SUITES) and (results / "summary.json").is_file()
    summary = json.loads((results / "summary.json").read_text()) if complete else None
    tail = "" if complete else (out / "run.log").read_text(errors="replace")[-3000:]
    return {"results": results, "exit": code, "completed": complete, "summary": summary, "log_tail": tail,
            "binary": {"name": binary.name, "sha256": sha256_file(binary)}, "client": str(client_src)}  # fmt: skip


def run_regression(path: Path, daemon: Any) -> dict:
    """Play one regressions/R*.json against a started daemon. `completed` is false when a step raised."""
    from langgraph.store.memory import InMemoryStore
    from withsay import unlearn
    from withsay.langgraph_store import LangGraphStoreConnector, WithsayStruck
    from withsay.revocation import Source, Withdrawal, check

    case = json.loads(Path(path).read_text())
    observed: dict[str, Any] = {}
    error = None
    store = InMemoryStore()
    try:
        with daemon.client(timeout=30) as client:

            def connector(tenant: str) -> Any:
                return LangGraphStoreConnector(store, namespace=(tenant,), text_key="text", session=case["id"],
                                               client=client, strict=True)  # fmt: skip

            held: dict[str, Any] = {}
            for step in case["steps"]:
                op, tenant = step["op"], step.get("tenant")
                if op == "put":  # ungoverned: the data as it was before anything was withheld
                    store.put((tenant,), step["key"], dict(step["value"]))
                elif op == "guarded_put":
                    try:
                        connector(tenant).put((tenant,), step["key"], dict(step["value"]))
                    except WithsayStruck:
                        pass
                    observed[step["as"]] = store.get((tenant,), step["key"]) is not None
                elif op == "withhold":
                    con = connector(tenant)
                    subject = unlearn.Subject(step["subject"], text=step["text"], markers=step["markers"],
                                              tags=step["tags"], scope=step["scope"])  # fmt: skip
                    plan = unlearn.plan(client, subject, [con], recovery=True)
                    # A bound apply needs a daemon that binds plan digests; only a retry case asks for one.
                    withdrawal = Withdrawal(Source(step["subject"], text=step["text"]), step["markers"], step["scope"],
                                            "2026-01-01T00:00:00Z")  # fmt: skip
                    held = {"plan": plan, "con": con, "withdrawal": withdrawal, "operation_id": step.get("operation_id"), "bound": step.get("bound", False)}
                    held["apply"] = lambda: unlearn.apply(client, held["plan"], [held["con"]],
                                                          operation_id=held["operation_id"], bound=held["bound"])  # fmt: skip
                    observed[step["as"]] = held["apply"]().status
                elif op == "check":  # the connector's own retrieval route, checked against what was withheld
                    status = check(client, held["withdrawal"], [held["con"].reprobe(step["queries"])]).status
                    observed[step["as"]], observed[step["as"] + "_is_leak"] = status, status == "leak"
                elif op == "reapply":
                    again = held["apply"]()
                    observed[step["as"]], observed[step["as"] + "_replayed"] = again.status, again.replayed
                else:
                    raise ValueError(f"unknown step {op!r}")
    except Exception as e:  # the observation is that the step failed; a later binary may not
        error = f"{type(e).__name__}: {e}"[:500]
    return {"id": case["id"], "completed": error is None, "error": error, "observed": observed,
            "matches_expect": all(observed.get(k) == v for k, v in case["expect"].items())}  # fmt: skip


def _regressions(out: Path, binary: Path) -> dict:
    from .daemon import BenchDaemon

    found = {}
    for path in sorted((paths.BENCH / "regressions").glob("R*.json")):
        shutil.rmtree(out / path.stem, ignore_errors=True)  # a case starts on an empty ledger, also on a rerun
        with BenchDaemon(out / path.stem, bin=binary) as daemon:
            found[path.stem] = run_regression(path, daemon)
    return found


def run(out: Path) -> str | None:
    """The whole of set A under `out`. Returns "baseline_not_reproduced" or None; the candidate's score never fails."""
    out = Path(out).absolute()
    out.mkdir(parents=True, exist_ok=True)
    if bad := check_hashes(KIT / "inputs.sha256", paths.cache() / "inputs"):
        raise SystemExit(f"pinned inputs missing or changed (run bench/setup.sh): {bad}")
    if bad := check_hashes(paths.BENCH / "v01.sha256", KIT):
        raise SystemExit(f"the frozen kit does not match v01.sha256: {bad}")
    baseline, candidate = paths.binary("WITHSAY_BIN_BASELINE"), paths.binary()

    print("set A: baseline", baseline.name, flush=True)
    base = _run_kit(_made(out / "wave0"), baseline, paths.cache() / "ws-72371f1" / "clients" / "python" / "src")
    reference = json.loads((KIT / "reference.json").read_text())
    equal = base["completed"] and base["summary"] == reference
    _write(out / "baseline.json", {
        "equals_reference": equal, "completed": base["completed"], "exit": base["exit"], "log_tail": base["log_tail"],
        "binary": base["binary"], "client": base["client"],
        "diff": diff_summary(reference, base["summary"], ("reference", "wave0")) if base["completed"] else None,
        "rows": diff_rows(KIT / "results", base["results"], ("reference", "wave0")),
    })  # fmt: skip
    if not equal:
        return "baseline_not_reproduced"

    print("set A: candidate", candidate.name, flush=True)
    cand = _run_kit(_made(out / "wave2"), candidate, paths.REPO / "clients" / "python" / "src")
    _write(out / "diff.json", {
        "completed": cand["completed"], "exit": cand["exit"], "log_tail": cand["log_tail"],
        "binaries": {"wave0": base["binary"], "wave2": cand["binary"]},
        "changed": diff_summary(base["summary"], cand["summary"]) if cand["completed"] else None,
        "rows": diff_rows(base["results"], cand["results"]),
    })  # fmt: skip
    _write(out / "requirement.json", {
        "binaries": {"wave0": base["binary"], "wave2": cand["binary"]},
        "requirements": requirement(cand["results"]), "baseline": requirement(base["results"]),
    })  # fmt: skip
    print("set A: regressions", flush=True)
    _write(out / "regressions.json", {
        "wave0": _regressions(out / "wave0" / "regressions", baseline),
        "wave2": _regressions(out / "wave2" / "regressions", candidate),
    })  # fmt: skip
    return None


def _made(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path
