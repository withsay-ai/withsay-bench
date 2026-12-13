"""Run each check in its own process against a prebuilt binary, then commit a manifest. Builds nothing."""

import hashlib
import json
import os
import platform
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from withsay_bench import ROOT
from withsay_bench.inputs import sha
from withsay_bench.runner import encode, invoke, revision

from . import score


def code_digest():
    files = [p for p in (ROOT / "support").rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    files += [ROOT / "uv.lock", ROOT / "pyproject.toml"]
    return hashlib.sha256(encode({str(p.relative_to(ROOT)): sha(p) for p in files})).hexdigest()


def read_rows(path):
    data = {}
    for check in score.EXPECTED:
        rows = path / f"{check}.jsonl"
        if rows.exists():
            data[check] = [json.loads(line) for line in rows.read_text(encoding="utf8").splitlines()]
    return data


def scorecard(path, meta):
    """Rebuild the card from the raw rows."""
    checks, problems = score.score(read_rows(path), meta["status"])
    missing = sorted(set(score.PROFILE["daemon_capabilities"]) - set(meta["capabilities"]))
    passed = not problems and not missing and all(c["decision"] == "pass" for c in checks)
    return {
        "profile": meta["profile"],
        "integrity": "invalid" if problems else "pass",
        "decision": "pass" if passed else "blocked",
        "missing_capabilities": missing,
        "problems": problems,
        "checks": checks,
    }


def finish(path, meta):
    card = scorecard(path, meta)
    (path / "scorecard.json").write_bytes(encode(card))
    files = {p.name: sha(p) for p in path.iterdir() if p.name != "manifest.json"}
    (path / "manifest.json").write_bytes(encode({"run": meta, "files": files}))
    return card


def verify(path):
    """(run metadata, scorecard) of a run directory, or ValueError / OSError."""
    manifest = path / "manifest.json"
    if manifest.is_symlink():
        raise ValueError("Unexpected manifest symlink")
    bundle = json.loads(manifest.read_bytes())
    meta, files = bundle["run"], bundle["files"]
    if {p.name for p in path.iterdir()} != set(files) | {"manifest.json"}:
        raise ValueError("Missing or unexpected artifacts")
    for name, digest in files.items():
        if (path / name).is_symlink() or sha(path / name) != digest:
            raise ValueError(f"Changed artifact {name}")
    if meta["profile"] != score.PROFILE["profile"] or meta["profile_sha256"] != score.profile_sha():
        raise ValueError("Another support profile")
    if meta["code_sha256"] != code_digest():
        raise ValueError("Run by another version of the harness")
    card = scorecard(path, meta)
    if encode(card) != (path / "scorecard.json").read_bytes():
        raise ValueError("Scorecard differs from evidence")
    return meta, card


def execute(core, path, binary, timeout):
    core, path = core.resolve(), path.resolve()
    client = core / "clients/python/src"
    if not (client / "withsay/testing.py").exists():
        raise ValueError("Use --core to select the Withsay Git checkout")
    if not __debug__:
        raise ValueError("Use standard Python without -O")
    binary = Path(binary or os.environ.get("WITHSAY_BIN") or core / "target/debug/withsay").resolve()
    if not binary.is_file():
        raise ValueError(f"No withsay binary at {binary}; build it, or set --bin or WITHSAY_BIN")
    meta = {
        "profile": score.PROFILE["profile"],
        "profile_sha256": score.profile_sha(),
        "code_sha256": code_digest(),
        "binary_sha256": sha(binary),
        "core": revision(core, True),
        "bench": revision(ROOT),
        "platform": platform.system() + " " + platform.machine(),
        "python": platform.python_version(),
        "started": datetime.now(UTC).isoformat(),
        "timeout_per_check": timeout,
        "status": {},
    }
    path.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="withsay-support-") as tmp:
        env = {
            "PATH": os.environ["PATH"],
            "HOME": tmp,
            "XDG_CONFIG_HOME": tmp + "/config",
            "CLAUDE_CONFIG_DIR": tmp + "/claude",
            "CODEX_HOME": tmp + "/codex",
            "LANG": "C.UTF-8",
            "WITHSAY_BIN": str(binary),
            "WITHSAY_HOME": tmp + "/withsay",
            "WITHSAY_KEY_DIR": tmp + "/keys",
            "WITHSAY_SYSTEM_CONFIG": tmp + "/no-system-config",
            "PYTHONPATH": os.pathsep.join([str(client), str(ROOT)]),
            "PYTHONDONTWRITEBYTECODE": "1",
            "OPENAI_AGENTS_DISABLE_TRACING": "1",
            "LANGSMITH_TRACING": "false",
        }
        probe = Path(tmp) / "probe.json"
        invoke([sys.executable, "-m", "support.checks", "probe", probe], tmp, env, timeout)
        meta.update(json.loads(probe.read_bytes()))
        for check in score.EXPECTED:
            print(f"Running {check}", flush=True)
            try:
                invoke([sys.executable, "-m", "support.checks", check, path], tmp, env, timeout)
                meta["status"][check] = "completed"
            except subprocess.TimeoutExpired:
                meta["status"][check] = "timeout"
            except subprocess.CalledProcessError:
                meta["status"][check] = "crashed"
    meta["finished"] = datetime.now(UTC).isoformat()
    if (
        meta["code_sha256"] != code_digest()
        or meta["core"] != revision(core, True)
        or meta["binary_sha256"] != sha(binary)
    ):
        raise ValueError("Implementation changed during the run")
    finish(path, meta)
    return verify(path)[1]
