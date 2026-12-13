#!/usr/bin/env bash
set -eu
: "${TAU:?Set TAU to the pinned tau-bench checkout}"
: "${LME:?Set LME to longmemeval_oracle.json}"
: "${WITHSAY_BIN:?Set WITHSAY_BIN to a built binary}"
cd "$(dirname "$0")"
mkdir -p results
rm -f results/audit.csv
for suite in paired replay actions memory sdk; do
    python "$suite.py"
done
python summarize.py
