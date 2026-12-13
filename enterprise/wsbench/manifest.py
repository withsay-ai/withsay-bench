"""manifest.json (design 2.13): what was run, on what, with which inputs. `manifest.sha256` sits beside it; signing
it is the evaluator's act, and the file has the slot."""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import platform
import sqlite3
import subprocess
import tempfile
from pathlib import Path

from . import paths, score
from .store import RunStore


def file_sha(path: Path) -> str | None:
    path = Path(path)
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def _output(command: list[str], **kwargs) -> str | None:
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL, **kwargs)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def _binary(path: Path | None) -> dict:
    if path is None or not Path(path).is_file():
        return {"sha256": None, "version": None}
    with tempfile.TemporaryDirectory() as home:  # never the invoking user's HOME (R3)
        env = {k: v for k, v in os.environ.items() if not k.startswith("WITHSAY_")} | {"HOME": home, "WITHSAY_HOME": home}
        version = _output([str(Path(path).absolute()), "--version"], env=env)
    return {"name": Path(path).name, "sha256": file_sha(path), "version": version}


def _sets(run: Path) -> dict:
    found = {}
    for info in sorted(run.glob("sets/*/set.json")):
        data = json.loads(info.read_text("utf-8"))
        directory = info.parent
        found[directory.name] = {
            "set": data.get("set"), "split": data.get("split"), "seed": data.get("seed"), "n": data.get("n"),
            "subset": data.get("subset"), "cases_sha256": file_sha(directory / "cases.jsonl"),
            "seal": json.loads((directory / "seal.json").read_text("utf-8")) if (directory / "seal.json").is_file() else None,
        }  # fmt: skip
    return found


def _git() -> dict:
    commit = _output(["git", "rev-parse", "HEAD"], cwd=paths.BENCH)
    dirty = _output(["git", "status", "--porcelain", "--", "."], cwd=paths.BENCH)
    return {"commit": commit, "uncommitted_changes_under_bench": bool(dirty) if dirty is not None else None}


def build(run: Path, card: dict, *, binary: Path | None, thresholds: Path = score.THRESHOLDS, bench: Path = paths.BENCH,
          steps: list[dict] = (), deviations: list[str] = (), clock: str = "sim", smoke: bool = False,
          started_at: str | None = None, not_run: list[str] | None = None) -> dict:  # fmt: skip
    run = Path(run)
    meta = {}
    if (run / "run.sqlite").is_file():
        meta = {r["key"]: r["value"] for r in RunStore(run / "run.sqlite").rows("meta")}
    design = bench.parent / "docs" / "design" / "benchmark-design.md"
    packages = sorted(f"{d.metadata['Name']}=={d.version}" for d in importlib.metadata.distributions())
    postgres = None
    try:
        from .sandbox import pg

        if exe := pg.initdb():
            postgres = _output([str(exe), "--version"])
    except ImportError:
        pass
    return {
        "run_id": run.name, "label": "development challenge", "smoke": smoke, "started_at": started_at,
        "protocol": {"pdf": card.get("release", {}).get("protocol_digest"), "design_sha256": file_sha(design)},
        "binary": _binary(binary),
        "git": _git(),
        "requirements_sha256": file_sha(bench / "requirements.txt"),
        "pip_freeze": packages,
        "sets": _sets(run),
        "dev_manifest_sha256": file_sha(bench / "cases" / "dev.manifest.json"),
        "thresholds_sha256": file_sha(thresholds),
        "scoring_version": score.scoring_version(),
        "arm_configs": {k.removeprefix("config:"): v for k, v in sorted(meta.items()) if k.startswith("config:")},
        "model": "scripted (no model API was called)",
        "stores": {"sqlite": sqlite3.sqlite_version, "langgraph": _version("langgraph"), "postgres": postgres},
        "machine": {"platform": platform.platform(), "arch": platform.machine(), "cpus": os.cpu_count(),
                    "python": platform.python_version()},
        "clock": clock,
        "runcard": card,
        "steps": list(steps),
        "deviations": list(deviations),
        "not_run": not_run,  # filled once the report has worked it out
        "signature": None,
    }  # fmt: skip


def _version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def write(run: Path, data: dict) -> Path:
    path = Path(run) / "manifest.json"
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", "utf-8")
    (Path(run) / "manifest.sha256").write_text(f"{file_sha(path)}  manifest.json\n", "utf-8")
    return path
