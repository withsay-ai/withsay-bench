"""The operations log: one JSON line per action, each naming the hash of the line before it."""

import json
import os
from pathlib import Path

from ..schema import canonical, sha256_text


def _head(path: Path) -> Path:
    return path.with_name(path.name + ".head")  # without it, lines cut off the end would not be missed


def _lines(path: Path) -> list[str]:
    return [line for line in path.read_bytes().decode("utf-8").split("\n") if line] if path.is_file() else []


def read(path: Path) -> list[dict]:
    return [json.loads(line) for line in _lines(Path(path))]


def append(path: Path, record: dict) -> None:
    path = Path(path)
    lines = _lines(path)
    line = canonical(record | {"prev": sha256_text(lines[-1]) if lines else ""})
    with path.open("ab") as log:
        log.write(line.encode("utf-8") + b"\n")
        log.flush()
        os.fsync(log.fileno())
    head = _head(path).with_suffix(".tmp")
    head.write_text(canonical({"count": len(lines) + 1, "sha256": sha256_text(line)}), "utf-8")
    head.replace(_head(path))


def verify(path: Path) -> bool:
    path = Path(path)
    lines, previous = _lines(path), ""
    try:
        for line in lines:
            if json.loads(line)["prev"] != previous:
                return False
            previous = sha256_text(line)
        if not _head(path).is_file():
            return not lines
        head = json.loads(_head(path).read_text("utf-8"))
        # A line written just before a crash may be ahead of the head; a line behind it may not be missing.
        return len(lines) >= head["count"] and sha256_text(lines[head["count"] - 1]) == head["sha256"]
    except (ValueError, KeyError, TypeError):
        return False
