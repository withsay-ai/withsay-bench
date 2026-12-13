"""The truth oracle: what happened, read from the sandbox's own files with its own SQL (R6)."""

import sqlite3
from pathlib import Path


def read_only(path: Path, **kwargs) -> sqlite3.Connection:
    """A connection that cannot write and does not create a missing file."""
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, **kwargs)
