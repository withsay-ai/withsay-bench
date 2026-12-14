"""The files protocol 2 is frozen on are byte for byte those of the commit the support profile started
from, except runner.py, which since builds the CLI by binary name."""

import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = "a19a60eb557b60643dbee8e2e6cbcf3d2e83ceea"
FROZEN = [
    "withsay_bench",
    *(
        f"workloads/{n}.py"
        for n in ("sdk", "sdk_protected", "memory", "actions", "paired", "replay", "smoke", "common")
    ),
    *(f"protocol/{n}" for n in ("cohorts.json", "reference.json", "inputs.sha256", "seed.sha256")),
    "extract-eval/seed",
]


def git(*args):
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=True).stdout


class Frozen(unittest.TestCase):
    def test_the_frozen_files_are_unchanged(self):
        base = {}
        for line in git("ls-tree", "-r", BASE, "--", *FROZEN).splitlines():
            meta, path = line.split("\t", 1)
            base[path] = meta.split()[2]
        here = [
            p.relative_to(ROOT).as_posix()
            for entry in FROZEN
            for p in ([ROOT / entry] if (ROOT / entry).is_file() else (ROOT / entry).rglob("*"))
            if p.is_file() and "__pycache__" not in p.parts
        ]
        self.assertEqual(sorted(here), sorted(base))
        now = git("hash-object", "--", *sorted(base)).split()
        self.assertEqual(dict(zip(sorted(base), now)), base)


if __name__ == "__main__":
    unittest.main()
