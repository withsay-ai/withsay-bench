"""Sealing (design 2.3): a hash commitment and a file move. It shows the inputs did not change after the seal;
it does not stop whoever can read the custody directory from reading the intent."""

import hashlib
import json
import secrets
import shutil
import time
from pathlib import Path

from ..schema import ARMS, canonical


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def seal(directory: Path, custody: Path, custodian: str) -> dict:
    """Move intent.jsonl to `custody`, record both hashes, draw the arm names. ValueError rather than overwrite."""
    directory, custody = Path(directory), Path(custody)
    if custody.resolve() == directory.resolve():
        raise ValueError("custody must not be the set directory")
    for path in (directory / "seal.json", custody / "intent.jsonl", custody / "arm_map.json"):
        if path.exists():
            raise ValueError(f"{path} exists: a seal is never replaced")
    record = {
        "cases_sha256": _sha(directory / "cases.jsonl"),
        "intent_sha256": _sha(directory / "intent.jsonl"),
        "sealed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "custodian": custodian,
    }
    custody.mkdir(parents=True, exist_ok=True)
    arms = list(ARMS)
    secrets.SystemRandom().shuffle(arms)
    (custody / "arm_map.json").write_text(canonical({f"arm-{n}": arm for n, arm in enumerate(arms, 1)}) + "\n", "utf-8")
    shutil.move(directory / "intent.jsonl", custody / "intent.jsonl")
    (directory / "seal.json").write_text(canonical(record) + "\n", "utf-8")
    return record


def check(directory: Path, custody: Path | None = None) -> list[str]:
    """What no longer matches the seal; empty when everything does."""
    record = json.loads((Path(directory) / "seal.json").read_text("utf-8"))
    files = [(Path(directory) / "cases.jsonl", "cases_sha256")]
    if custody:
        files.append((Path(custody) / "intent.jsonl", "intent_sha256"))
    return [f"{path} does not match the seal" for path, key in files if not path.is_file() or _sha(path) != record[key]]
