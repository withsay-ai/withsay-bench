import argparse
import subprocess
import sys
from pathlib import Path

from . import ROOT
from .inputs import fetch, sha
from .runner import execute, verify


def main():
    cli = argparse.ArgumentParser(prog="python -m withsay_bench")
    cmd = cli.add_subparsers(dest="cmd", required=True)
    for name in ["fetch", "run"]:
        p = cmd.add_parser(name)
        p.add_argument("--inputs", type=Path, default=ROOT / ".cache/inputs")
    p.add_argument(
        "--core",
        type=Path,
        default=ROOT.parent if (ROOT.parent / "crates").exists() else ROOT.parent / "withsay",
    )
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--profile", choices=["smoke", "full"], default="smoke")
    p.add_argument("--timeout", type=int, default=900, help="seconds per workload")
    p.add_argument("--enforce", action="store_true", help="return 2 for a blocked scorecard")
    v = cmd.add_parser("verify")
    v.add_argument("path", type=Path)
    v.add_argument("--sha256", help="trusted external fingerprint of manifest.json")
    v.add_argument("--enforce", action="store_true")
    compare = cmd.add_parser("compare")
    compare.add_argument("before", type=Path)
    compare.add_argument("after", type=Path)
    compare.add_argument("--fail-on-regression", action="store_true")
    a = cli.parse_args()
    if a.cmd == "fetch":
        fetch(a.inputs)
        print("Pinned inputs verified")
        return 0
    if a.cmd == "compare":
        old, new = verify(a.before), verify(a.after)
        if old["profile"] != new["profile"]:
            raise ValueError("Profiles differ")

        def failed(card):
            return {(r["gate"], r["case"]) for r in card["failures"]}

        introduced = failed(new) - failed(old)
        fixed = failed(old) - failed(new)
        print(f"{len(introduced)} new failures, {len(fixed)} resolved")
        for g, k in sorted(introduced):
            print("+", g, k)
        for g, k in sorted(fixed):
            print("-", g, k)
        return 2 if introduced and a.fail_on_regression else 0
    if a.cmd == "run":
        if a.timeout < 1:
            raise ValueError("Timeout must be positive")
        path = a.out
        card = execute(a.core, path, a.profile, a.inputs, a.timeout)
    else:
        path = a.path
        card = verify(path, a.sha256)
    print(card["decision"], path / "index.html")
    for g in card["gates"]:
        print(f"{g['passed']:>4}/{g['total']:<4} {g['name']}")
    print("Manifest SHA-256", sha(path / "manifest.json"))
    return 2 if card["decision"] == "blocked" and (a.enforce or card["profile"] == "smoke") else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(f"Benchmark incomplete: {exc}", file=sys.stderr)
        sys.exit(1)
