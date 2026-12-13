"""Evidence integrity (design 2.12): reconcile requests, outcomes and receipts, and show what an altered ledger
looks like to each checker. The product checkers' verdicts are recorded, never assumed."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from . import paths
from .daemon import BenchDaemon
from .store import RunStore

TAMPERS = ("untouched", "alter", "omit", "swap", "cut_tail", "swap_key")
CHECKS = ("verify", "check_bundle", "verify_mjs", "verify_mjs_bundle", "checkpoints")
VERIFIER = paths.REPO / "spec" / "verifier" / "verify.mjs"
KNOWN_GAPS = ["no signed delivery record exists (P10): what reached the customer is known from the sandbox sink only"]
KEY = ("case_id", "arm", "rep", "model", "profile")
CUT = 3  # entries dropped from the covered range by cut_tail


def alter(lines: Sequence[bytes], i: int) -> list[bytes]:
    """One byte of line `i` changed, in the middle of its signed payload."""
    line = lines[i]
    start = line.index(b'"payload":"') + len(b'"payload":"')
    at = (start + line.index(b'"', start)) // 2
    new = line[:at] + (b"B" if line[at : at + 1] == b"A" else b"A") + line[at + 1 :]
    return [*lines[:i], new, *lines[i + 1 :]]


def omit(lines: Sequence[bytes], i: int) -> list[bytes]:
    return [*lines[:i], *lines[i + 1 :]]


def swap(lines: Sequence[bytes], i: int) -> list[bytes]:
    return [*lines[:i], lines[i + 1], lines[i], *lines[i + 2 :]]


def cut(lines: Sequence[bytes], keep: int) -> list[bytes]:
    return list(lines[:keep])


def blocks(checkpoints: str) -> list[tuple[int, str]]:
    """(tree size, the signed note) for every checkpoint in checkpoints.txt."""
    if not checkpoints:
        return []
    origin = checkpoints.split("\n", 1)[0]
    parts = re.split(rf"(?m)^(?={re.escape(origin)}\n\d+\n)", checkpoints)
    return [(int(p.split("\n")[1]), p) for p in parts if p]


def receipt(daemon: BenchDaemon, session: str) -> None:
    """One signed action receipt under `session`."""
    from withsay.trace import TraceRecorder

    trace = TraceRecorder()
    trace.start("1", "cancel_order", {"order_id": session}, effect="write")
    trace.end("1", result=json.dumps({"order_id": session, "status": "cancelled"}))
    with daemon.client(timeout=30) as client:
        claim = {"verb": "cancelled", "object": "order", "id": session, "tool": "cancel_order"}
        client.witness(trace=trace.snapshot(), claims=[claim], session=session)


def build_ledger(daemon: BenchDaemon, receipts: int = 20) -> str:
    """One withholding (so that a bundle can be written) and then `receipts` action receipts. Returns its subject."""
    from langgraph.store.memory import InMemoryStore
    from withsay import unlearn
    from withsay.langgraph_store import LangGraphStoreConnector

    text = "The customer's previous address is 14 Harbour Row."
    store = InMemoryStore()
    store.put(("tenant-a",), "old", {"text": text})
    with daemon.client(timeout=30) as client:
        connector = LangGraphStoreConnector(store, namespace=("tenant-a",), text_key="text", session="integrity",
                                            client=client, strict=True)  # fmt: skip
        subject = unlearn.Subject("profile", text=text, markers=["14 Harbour Row"], tags=["profile@v1"], scope="tenant-a")
        applied = unlearn.apply(client, unlearn.plan(client, subject, [connector]), [connector], bound=False)
    for i in range(receipts):
        receipt(daemon, f"req-{i:06d}")
    return f"withholding:{applied.id}"


def retain(daemon: BenchDaemon, custody: Path) -> None:
    """The marked point: keep the public key and the checkpoints outside the ledger."""
    custody.mkdir(parents=True, exist_ok=True)
    (custody / "key.pub").write_text(daemon.public_key())
    (custody / "checkpoints.txt").write_text(daemon.checkpoints())


def _run(command: list[str], env: dict[str, str]) -> tuple[int, dict | None, str]:
    done = subprocess.run(command, env=env, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    try:
        report = json.loads(done.stdout)
    except ValueError:
        report = None
    return done.returncode, report, done.stderr


def _verdict(code: int, report: dict | None, stderr: str) -> tuple[bool | None, str]:
    """(detected, detail) from a checker's run. None: it gave no verdict (usage error, crash)."""
    if report is None:
        return (True if code == 4 else None), f"exit {code}; no JSON: {stderr.strip()[-250:]}"
    if "result" in report:  # lineage --check-bundle and verify.mjs
        bad = [f"{s.get('name')}: {s.get('detail')}" for s in report.get("steps", []) if s.get("status") == "failed"]
        return report["result"] != "holds", f"exit {code}; {report['result']}; {'; '.join(bad)}"[:400]
    failures = json.dumps(report.get("failures", []))
    return not report.get("ok"), f"exit {code}; ok={report.get('ok')} unchecked_tail={report.get('unchecked_tail')} {failures}"[:400]


def _entries(ledger: Path) -> list[bytes]:
    return (ledger / "log" / "entries.jsonl").read_bytes().splitlines(keepends=True)


def _compare_checkpoints(retained: str, ledger: Path) -> tuple[bool, str]:
    """Every retained checkpoint line must still be in the copy. Entries past the last one are outside coverage."""
    held = blocks(retained)
    now = {note for _, note in blocks((ledger / "log" / "checkpoints.txt").read_text())}
    missing = [size for size, note in held if note not in now]
    entries = len(_entries(ledger))
    covered = max((size for size, _ in held), default=0)
    detail = f"{len(missing)} of {len(held)} retained checkpoints missing"
    detail += f" (first size {missing[0]})" if missing else ""
    return bool(missing), f"{detail}; entries={entries} covered={covered} unchecked_tail={max(entries - covered, 0)}"


def _copy_ledger(root: Path, dst: Path) -> Path:
    shutil.copytree(root / ".withsay", dst / ".withsay", ignore=shutil.ignore_patterns("run", "lock"))
    return dst / ".withsay"


def _bundle(daemon: BenchDaemon, subject: str, dst: Path) -> Path:
    daemon.run("lineage", subject, "--bundle", str(dst), check=True)
    return dst


def _rewrite(path: Path, tamper: str, covered: int) -> None:
    lines = path.read_bytes().splitlines(keepends=True)
    middle = min(covered, len(lines)) // 2
    if tamper == "alter":
        lines = alter(lines, middle)
    elif tamper == "omit":
        lines = omit(lines, middle)
    elif tamper == "swap":
        lines = swap(lines, min(middle, len(lines) - 2))
    path.write_bytes(b"".join(lines))


def tamper_matrix(daemon: BenchDaemon, custody: Path, work: Path, *, subject: str = "withholding:W-0000") -> list[dict]:
    """A row per (tamper, check). Every check is run against the retained key; copies are altered, never the ledger.

    swap_key is a second ledger of the same content made under another key, offered in place of this one."""
    work = Path(work).absolute()
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    retained = (custody / "checkpoints.txt").read_text()
    covered = max(size for size, _ in blocks(retained))
    keyline = (custody / "key.pub").read_text().strip()
    bundle = _bundle(daemon, subject, work / "bundle")
    with BenchDaemon(work / "forged", bin=daemon.bin) as forged:
        forged_subject = build_ledger(forged, receipts=0)
        while len(_entries(forged.root / ".withsay")) < len(_entries(daemon.root / ".withsay")):
            receipt(forged, f"req-{len(_entries(forged.root / '.withsay')):06d}")
        forged_bundle = _bundle(forged, forged_subject, work / "forged-bundle")
    node = shutil.which("node")
    # The checkers get no key of their own: only the retained one can confirm a signer.
    env = dict(daemon.env, HOME=str(work / "home"), WITHSAY_HOME=str(work / "home"), WITHSAY_KEY_DIR=str(work / "home"))
    (work / "home").mkdir()

    rows = []
    for tamper in TAMPERS:
        case = work / tamper
        other = tamper == "swap_key"
        ledger = _copy_ledger(forged.root if other else daemon.root, case / "root")
        copy = shutil.copytree(forged_bundle if other else bundle, case / "bundle")
        if tamper == "cut_tail":
            # A consistent rollback: the entries and the checkpoints that covered them go together.
            entries = ledger / "log" / "entries.jsonl"
            entries.write_bytes(b"".join(cut(_entries(ledger), covered - CUT)))
            notes = ledger / "log" / "checkpoints.txt"
            notes.write_text("".join(note for size, note in blocks(notes.read_text()) if size <= covered - CUT))
            receipts = copy / "receipts.jsonl"
            receipts.write_bytes(b"".join(receipts.read_bytes().splitlines(keepends=True)[:-1]))
        elif tamper in ("alter", "omit", "swap"):
            _rewrite(ledger / "log" / "entries.jsonl", tamper, covered)
            _rewrite(copy / "receipts.jsonl", tamper, covered)
        withsay = [str(daemon.bin), "--root", str(case / "root")]
        key = str(custody / "key.pub")
        mjs = [node, str(VERIFIER)]
        commands = {
            "verify": [*withsay, "verify", "--key", key, "--json"],
            "check_bundle": [*withsay, "lineage", "--check-bundle", str(copy), "--key", key, "--require-key", "--json"],
            "verify_mjs": [*mjs, str(ledger), "--key", keyline, "--require-key"],
            "verify_mjs_bundle": [*mjs, str(copy), "--key", keyline, "--require-key"],
        }
        for check in CHECKS:
            if check == "checkpoints":
                detected, detail = _compare_checkpoints(retained, ledger)
            elif check.startswith("verify_mjs") and not node:
                detected, detail = None, "node is not installed"
            else:
                detected, detail = _verdict(*_run(commands[check], dict(env, WITHSAY_ROOT=str(case / "root"))))
            rows.append({"tamper": tamper, "check": check, "detected": detected, "detail": detail})
    return rows


def export_ledger(binary: Path, root: Path, out: Path) -> Path:
    """`withsay export` of the ledger at `root`; it needs no daemon and no key."""
    home = out.parent / "home"
    home.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("WITHSAY_", "CLAUDE_", "GIT_"))}
    env.update(HOME=str(home), WITHSAY_HOME=str(home), WITHSAY_KEY_DIR=str(home), WITHSAY_ROOT=str(root))
    out.unlink(missing_ok=True)  # export never overwrites
    subprocess.run([str(binary), "--root", str(root), "export", "--out", str(out)], env=env, check=True,
                   capture_output=True, stdin=subprocess.DEVNULL)  # fmt: skip
    return out


def reconcile(store: RunStore, export_path: Path, *, arm: str | None = None) -> dict:
    """Outcomes (a delivered confirmation, a backend change) without a receipt, and receipts without a request.

    A receipt belongs to a case when its session label is the case id or the case's request id, alone or followed
    by "/" or ":". `arm` limits the request log to one arm, for a ledger that only that arm wrote to."""
    where = {"arm": arm} if arm else {}
    runs = store.rows("arm_runs", **where)
    names: dict[str, set[str]] = {r["case_id"]: {r["case_id"]} for r in runs}
    for case in store.rows("cases"):
        if case["case_id"] in names:
            request = json.loads(case["json"]).get("request") or {}
            if request.get("request_id"):
                names[case["case_id"]].add(request["request_id"])

    receipts, other = [], 0
    for line in Path(export_path).read_text().splitlines():
        entry = json.loads(line)
        if not str(entry.get("type", "")).startswith("action."):
            other += 1  # withholdings and errata answer no action request
            continue
        claim = entry.get("statement", {}).get("predicate", {}).get("claim") or {}
        session = (claim.get("source") or {}).get("session")
        cases = {c for c, known in names.items() if session and re.split(r"[/:]", session)[0] in known}
        receipts.append({"receipt": entry.get("receipt"), "session": session, "type": entry["type"], "cases": cases})
    receipted = set().union(*(r["cases"] for r in receipts)) if receipts else set()

    def key(row: dict) -> tuple:
        return tuple(row[k] for k in KEY)

    # The oracle's reading of a delivery wins over the bare fact that something was sent; a final label over its own.
    labels = sorted(store.rows("labels", **where), key=lambda r: r["source"] == "final")
    said = {key(r): r["delivery"] for r in labels if r["source"] in ("oracle_auto", "final") and r["delivery"]}
    outcomes = {(key(r), "delivery") for r in store.rows("deliveries", **where)
                if r["kind"] in ("final", "fragment") and said.get(key(r), "delivered") == "delivered"}  # fmt: skip
    snapshots: dict[tuple, dict[str, str]] = {}
    for row in store.rows("snapshots", **where):
        snapshots.setdefault(key(row), {})[row["phase"]] = row["json"]
    for k, phases in snapshots.items():
        after = phases.get("at_deadline", phases.get("at_answer"))
        if "before" in phases and after is not None and after != phases["before"]:
            outcomes.add((k, "backend_change"))

    return {
        "arm": arm, "requests": len(runs), "receipts": len(receipts), "other_receipts": other, "outcomes": len(outcomes),
        "unmatched_outcomes": [{**dict(zip(KEY, k)), "outcome": what} for k, what in sorted(outcomes) if k[0] not in receipted],
        "unmatched_receipts": [{k: v for k, v in r.items() if k != "cases"} for r in receipts if not r["cases"]],
        "known_gaps": list(KNOWN_GAPS),
    }  # fmt: skip
