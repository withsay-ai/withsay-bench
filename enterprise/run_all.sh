#!/usr/bin/env bash
# Every step of design 2.13 on the development sets. `--smoke` runs a seeded 5% as a check of the harness only.
# Exit 0: every step ran and the canaries behaved. What Withsay met or missed is in out/<stamp>/report.md.
set -euo pipefail
cd "$(dirname "$0")"
export BENCH_HOME="${BENCH_HOME:-$PWD}"
export PY="${PY:-$BENCH_HOME/.venv/bin/python}"
export WITHSAY_BIN="${WITHSAY_BIN:-$BENCH_HOME/.bin/withsay-abd19c5}"
export WITHSAY_BIN_BASELINE="${WITHSAY_BIN_BASELINE:-$BENCH_HOME/.bin/withsay-wave0}"
export WITHSAY_REPO="${WITHSAY_REPO:?set WITHSAY_REPO to your withsay checkout (it holds clients/python/src)}"
export PYTHONPATH="$PWD:$WITHSAY_REPO/clients/python/src"
exec "$PY" -m wsbench all --runcard runcards/dev-local.toml --out "out/$(date -u +%Y%m%dT%H%M%SZ)" "$@"
