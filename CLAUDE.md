# withsay-bench

Usually checked out as `tools/` inside the core workspace (github.com/withsay-ai/withsay). It builds
and drives real Withsay binaries, so run it from the workspace. Core's CLAUDE.md has the safety rules
and the cross-repo flow.

## Setup and runs (Linux, Python 3.12, Rust 1.95, uv)

```sh
cd tools
python3.12 -m withsay_bench run --out runs/smoke --enforce      # smoke profile, no downloads

uv sync --frozen
.venv/bin/python -m withsay_bench fetch                          # the only step that downloads inputs
.venv/bin/python -m withsay_bench run --profile full --out runs/community
.venv/bin/python -m withsay_bench verify runs/community
```

- Every run needs a fresh output directory; keep the whole directory to verify it later.
- No model API key is used. Set `CARGO_NET_OFFLINE=true` to force Cargo offline once caches are warm.
- Lint with ruff (line length 105, see pyproject.toml).
- Results and protocol live in `docs/RESULTS.md` and `docs/PROTOCOL.md`; update them when a change
  moves a measured number.
