"""Build once, isolate each workload, and commit a manifest only after scoring succeeds."""

import hashlib
import importlib.metadata
import json
import os
import platform
import signal
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from . import PROTOCOL, ROOT
from .inputs import HASHES, sha, stage
from .score import KEYS, score


def encode(obj):
    return (json.dumps(obj, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()


def git(path, *args):
    return subprocess.check_output(["git", "-C", str(path), *args], text=True).strip()


def revision(path, core=False):
    # Ignore the workspace's tools pin when evaluating an unmerged benchmark change.
    args = ["--", ".", ":(exclude)tools"] if core else []
    return {
        "commit": git(path, "rev-parse", "HEAD"),
        "dirty": bool(git(path, "status", "--porcelain", *args)),
    }


def source_digest():
    files = [
        p
        for name in ("protocol", "workloads", "withsay_bench")
        for p in (ROOT / name).rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    ]
    files += [ROOT / "uv.lock", ROOT / "pyproject.toml", ROOT / "extract-eval/seed/seed.jsonl"]
    return hashlib.sha256(encode({str(p.relative_to(ROOT)): sha(p) for p in files})).hexdigest()


def invoke(args, cwd, env, timeout):
    proc = subprocess.Popen(args, cwd=cwd, env=env, start_new_session=True)
    try:
        status = proc.wait(timeout=timeout)
    except BaseException:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()
        raise
    if status:
        raise subprocess.CalledProcessError(status, args)


def build(core):
    target = core / "target"
    for args in (["-p", "withsay-cli"], ["-p", "withsay-extract", "--example", "eval"]):
        subprocess.run(
            ["cargo", "build", "--locked", "--target-dir", target, *args], cwd=core, check=True
        )
    return target / "debug/withsay", target / "debug/examples/eval"


def execute(core, path, profile, inputs, timeout):
    core = core.resolve()
    path = path.resolve()
    if not (core / "clients/python/src/withsay/testing.py").exists():
        raise ValueError("Use --core to select the Withsay Git checkout")
    if not __debug__:
        raise ValueError("Use standard Python without -O")
    bins = build(core)
    meta = {
        "protocol": PROTOCOL,
        "profile": profile,
        "core": revision(core, True),
        "bench": revision(ROOT),
        "code_sha256": source_digest(),
        "binary_sha256": sha(bins[0]),
        "evaluator_sha256": sha(bins[1]),
        "platform": platform.system() + " " + platform.machine(),
        "python": platform.python_version(),
        "rust": subprocess.check_output(["rustc", "-V"], text=True).strip(),
        "lock_sha256": sha(ROOT / "uv.lock"),
        "started": datetime.now(UTC).isoformat(),
        "timeout_per_suite": timeout,
    }
    path.mkdir(parents=True, exist_ok=False)
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="withsay-bench-") as tmp:
        work = Path(tmp)
        jobs = ["smoke"]
        if profile == "full":
            stage(inputs, work)
            meta["inputs"] = HASHES
            meta["versions"] = {
                n: importlib.metadata.version(n)
                for n in (
                    "openai-agents",
                    "openai",
                    "langgraph",
                    "langchain-core",
                    "langgraph-checkpoint",
                )
            }
            jobs += ["paired", "replay", "actions", "memory", "sdk", "sdk_protected"]
        env = {
            "PATH": os.environ["PATH"],
            "HOME": tmp,
            "LANG": "C.UTF-8",
            "WITHSAY_BIN": str(bins[0]),
            "PYTHONPATH": str(core / "clients/python/src"),
            "BENCH_OUT": str(path),
            "TAU": str(work / "tau"),
            "LME": str(work / "lm.json"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "OPENAI_AGENTS_DISABLE_TRACING": "1",
            "LANGSMITH_TRACING": "false",
        }
        seed = ROOT / "extract-eval/seed/seed.jsonl"
        if sha(seed) != (ROOT / "protocol/seed.sha256").read_text().strip():
            raise ValueError("Changed seed set")
        (work / "seed.jsonl").write_bytes(seed.read_bytes())
        invoke([bins[1], "seed.jsonl", "--out", path / "extract.json"], work, env, timeout)
        for job in jobs:
            print(f"Running {job}", flush=True)
            invoke([sys.executable, ROOT / "workloads" / (job + ".py")], work, env, timeout)
    meta["elapsed_seconds"] = round(time.monotonic() - start, 3)
    if (
        meta["code_sha256"] != source_digest()
        or meta["core"] != revision(core, True)
        or meta["binary_sha256"] != sha(bins[0])
        or meta["evaluator_sha256"] != sha(bins[1])
    ):
        raise ValueError("Implementation changed during the run")
    return finish(path, meta)


def evidence(profile):
    files = {"smoke.csv", "file.json", "extract.json"}
    if profile == "full":
        files.update(k + ".csv" for k in (*KEYS, "audit"))
    return files


def finish(path, meta):
    from .report import render

    card = score(path, meta["profile"])
    (path / "scorecard.json").write_bytes(encode(card))
    (path / "index.html").write_text(render(meta, card), encoding="utf8")
    names = evidence(meta["profile"]) | {"index.html", "scorecard.json"}
    manifest = {"run": meta, "files": {n: sha(path / n) for n in names}}
    (path / "manifest.json").write_bytes(encode(manifest))
    return verify(path)


def verify(path, expected=None):
    from .report import render

    manifest = path / "manifest.json"
    if manifest.is_symlink():
        raise ValueError("Unexpected manifest symlink")
    if expected and sha(manifest) != expected:
        raise ValueError("Manifest fingerprint differs")
    bundle = json.loads(manifest.read_bytes())
    info = bundle["run"]
    if info["protocol"] != PROTOCOL or info["profile"] not in ("smoke", "full"):
        raise ValueError("Incompatible protocol")
    files = evidence(info["profile"]) | {"index.html", "scorecard.json"}
    if set(bundle["files"]) != files or {p.name for p in path.iterdir()} != files | {"manifest.json"}:
        raise ValueError("Missing or unexpected artifacts")
    if info["profile"] == "full" and info.get("inputs") != HASHES:
        raise ValueError("Input manifest differs")
    for n in files:
        if (path / n).is_symlink() or bundle["files"][n] != sha(path / n):
            raise ValueError(f"Changed artifact {n}")
    card = score(path, info["profile"])
    if encode(card) != (path / "scorecard.json").read_bytes():
        raise ValueError("Scorecard differs from evidence")
    if render(info, card).encode() != (path / "index.html").read_bytes():
        raise ValueError("HTML differs from evidence")
    return card
