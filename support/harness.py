"""A real daemon per row, and what its ledger holds."""

import json
from contextlib import contextmanager
from pathlib import Path

from withsay import Client
from withsay.testing import Daemon


@contextmanager
def daemon(client_type=Client):
    with Daemon(tcp=True) as server, client_type(server.endpoint, timeout=30) as client:
        yield server, client


def exported(server):
    """Every receipt and erratum of the daemon's root, as `withsay export` writes them."""
    out = Path(server.root).parent / "export.jsonl"
    out.unlink(missing_ok=True)  # export never overwrites
    server.run("export", "--out", str(out), check=True)
    return out.read_text(encoding="utf8")


def receipts(server, rule=None):
    lines = [json.loads(line) for line in exported(server).splitlines()]
    return [r for r in lines if r["kind"] == "verdict" and rule in (None, r["rule"])]
