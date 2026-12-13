#!/usr/bin/env bash
# One-time setup: the Python environment and the pinned public inputs. The only step that uses the network.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
BENCH_HOME=${BENCH_HOME:-$HERE}
INPUTS=$BENCH_HOME/.cache/inputs
PY=$BENCH_HOME/.venv/bin/python

TAU_SHA=59a200c6d575d595120f1cb70fea53cef0632f6b
LME_URL=https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/98d7416c24c778c2fee6e6f3006e7a073259d48f/longmemeval_oracle.json
LME_SHA=821a2034d219ab45846873dd14c14f12cfe7776e73527a483f9dac095d38620c
OLD_REV=72371f16f42c905d243b6b7e4cb9210690413246
OLD=$BENCH_HOME/.cache/ws-72371f1

if [ ! -x "$PY" ]; then
    uv venv -p 3.12 "$BENCH_HOME/.venv"
    echo "created: $BENCH_HOME/.venv"
fi
uv pip install --python "$PY" -r "$HERE/requirements.txt"

mkdir -p "$INPUTS"

# --git-dir, so a half-made tau/ is never mistaken for the repository around it.
if [ "$(git --git-dir="$INPUTS/tau/.git" rev-parse HEAD 2>/dev/null || true)" != "$TAU_SHA" ]; then
    rm -rf "$INPUTS/tau" "$INPUTS/tau.partial"
    git -c core.autocrlf=false clone --quiet https://github.com/sierra-research/tau-bench.git "$INPUTS/tau.partial"
    git -C "$INPUTS/tau.partial" -c core.autocrlf=false checkout --quiet --detach "$TAU_SHA"
    mv "$INPUTS/tau.partial" "$INPUTS/tau"
    echo "fetched: tau-bench $TAU_SHA"
fi

if ! echo "$LME_SHA  $INPUTS/lm.json" | shasum -a 256 -c - >/dev/null 2>&1; then
    curl -fsSL --retry 3 -o "$INPUTS/lm.json.partial" "$LME_URL"
    echo "$LME_SHA  $INPUTS/lm.json.partial" | shasum -a 256 -c - >/dev/null
    mv "$INPUTS/lm.json.partial" "$INPUTS/lm.json"
    echo "fetched: lm.json (LongMemEval Oracle)"
fi

(cd "$INPUTS" && shasum -a 256 -c "$HERE/v01/inputs.sha256" >/dev/null)
echo "inputs: hashes match"

if [ ! -f "$OLD/.complete" ]; then
    rm -rf "$OLD"
    mkdir -p "$OLD"
    git -C "${WITHSAY_REPO:?set WITHSAY_REPO to your withsay checkout}" archive "$OLD_REV" clients/python/src | tar -x -C "$OLD"
    touch "$OLD/.complete"
    echo "extracted: the 72371f1 client into $OLD"
fi
