"""Acquire only the protocol's immutable files. Recheck before each execution."""

import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

from . import ROOT

TAU = "59a200c6d575d595120f1cb70fea53cef0632f6b"
LME = "98d7416c24c778c2fee6e6f3006e7a073259d48f"
HASHES = {
    name: digest
    for digest, name in (
        line.split() for line in (ROOT / "protocol/inputs.sha256").read_text().splitlines()
    )
}


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fetch(root: Path):
    def download(name):
        dest = root / name
        if dest.exists():
            if sha(dest) != HASHES[name]:
                raise ValueError(f"Unexpected digest at {dest}. Use a fresh input directory.")
            return
        url = (
            f"https://raw.githubusercontent.com/sierra-research/tau-bench/{TAU}/{name[4:]}"
            if name.startswith("tau/")
            else f"https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/{LME}/longmemeval_oracle.json"
        )
        dest.parent.mkdir(exist_ok=True, parents=True)
        with NamedTemporaryFile(dir=dest.parent, delete=False) as f:
            tmp = Path(f.name)
        try:
            with urlopen(url, timeout=90) as response, tmp.open("wb") as out:
                while chunk := response.read(1024 * 1024):
                    out.write(chunk)
                    if out.tell() > 50_000_000:
                        raise ValueError(f"Oversized input {name}")
            if sha(tmp) != HASHES[name]:
                raise ValueError(f"Digest mismatch {name}")
            os.replace(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(download, HASHES))


def stage(root, working):
    # Ignore any extra files in user-supplied checkouts, including stale .pyc.
    for name, digest in HASHES.items():
        data = (root / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Bad input {name}")
        dest = working / name
        dest.parent.mkdir(exist_ok=True, parents=True)
        dest.write_bytes(data)
