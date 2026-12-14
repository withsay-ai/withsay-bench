import argparse
import json
import subprocess
import sys
from pathlib import Path

from withsay_bench import ROOT
from withsay_bench.runner import encode

from .decide import decide
from .runner import execute, verify


def main():
    cli = argparse.ArgumentParser(prog="python -m support")
    cmd = cli.add_subparsers(dest="cmd", required=True)
    run = cmd.add_parser("run", help="run every declared check")
    run.add_argument("--out", type=Path, required=True)
    run.add_argument(
        "--core",
        type=Path,
        default=ROOT.parent if (ROOT.parent / "crates").exists() else ROOT.parent / "withsay",
    )
    run.add_argument("--bin", type=Path, help="default: WITHSAY_BIN, else CORE/target/debug/withsay")
    run.add_argument("--timeout", type=int, default=900, help="seconds per check")
    check = cmd.add_parser("verify", help="rescore a run directory")
    check.add_argument("path", type=Path)
    release = cmd.add_parser("decide", help="write the release decision for a candidate")
    release.add_argument("--bench-run", type=Path, required=True)
    release.add_argument("--support-run", type=Path, required=True)
    release.add_argument("--candidate", type=Path, required=True)
    release.add_argument("--artifact", type=Path, required=True, help="the release archive the support run drove")
    release.add_argument("--out", type=Path, required=True)
    for p in (run, check, release):
        p.add_argument("--enforce", action="store_true", help="return 2 unless the decision is pass")
    a = cli.parse_args()

    if a.cmd == "decide":
        candidate = json.loads(a.candidate.read_bytes())
        result = decide(a.bench_run, a.support_run, candidate, a.artifact)
        a.out.write_bytes(encode(result))
        decision = result["supported_use"]["decision"]
        print("integrity", result["integrity"])
        print("compatibility", result["compatibility"]["decision"],
              "unchanged" if result["compatibility"]["unchanged"] else "changed or unknown")  # fmt: skip
        print("supported use", decision)
        for problem in result["problems"]:
            print(" ", problem)
    else:
        if a.cmd == "run" and a.timeout < 1:
            raise ValueError("Timeout must be positive")
        card = execute(a.core, a.out, a.bin, a.timeout) if a.cmd == "run" else verify(a.path)[1]
        decision = card["decision"]
        print(decision, "integrity", card["integrity"])
        for c in card["checks"]:
            print(f"{c['passed']:>4}/{c['total']:<4} {c['id']}")
        for name in card["missing_capabilities"]:
            print("  daemon lacks", name)
    return 2 if a.enforce and decision != "pass" else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(f"Support run incomplete: {exc}", file=sys.stderr)
        sys.exit(1)
