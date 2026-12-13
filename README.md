# Withsay Bench

Can an agent confirm the right action, withhold a retired fact, keep valid memories and undo a change without losing a reviewer’s edit?

Withsay Bench runs real Withsay binaries against controlled failures and public workflows. It saves per-case evidence, a self-contained HTML scorecard, machine-readable results and a SHA-256 manifest. No model API key is needed.

**[Measured results](docs/RESULTS.md) · [Protocol](docs/PROTOCOL.md) · [Code review and fixes](docs/REVIEW.md) · [Maintainer handoff](docs/MAINTAINERS.md)**

## Run in the full workspace

Use Linux, Git, Python 3.12, Rust 1.95.0 with a native build toolchain, and [uv](https://docs.astral.sh/uv/) for the full profile. The full profile of protocol 2 needs a core revision that provides `withsay.protected`. The first build downloads dependencies. Allow localhost TCP for the isolated daemons.

```sh
git clone --recurse-submodules https://github.com/withsay-ai/withsay.git
cd withsay/tools
python3.12 -m withsay_bench run --out runs/smoke --enforce
```

The smoke profile compiles the CLI and Rust extractor. It checks witnessed, missing and partially observed actions, runs withdrawal and byte-exact restore on disk, verifies the ledger, then reports diagnostics for 137 synthetic extractor items.

```sh
uv sync --frozen
.venv/bin/python -m withsay_bench fetch
.venv/bin/python -m withsay_bench run --profile full --out runs/community
.venv/bin/python -m withsay_bench verify runs/community
```

Open `runs/community/index.html`. Each invocation needs a fresh output directory. Keep the entire directory to verify it later. Inputs are downloaded only by `fetch`. Once Cargo and Python dependencies are cached, the workloads run locally. To force Cargo offline, set `CARGO_NET_OFFLINE=true`.

## Run from this repository alone

Clone the two public repositories side by side. Run the same commands above from the benchmark directory. Pass `--core /path/to/withsay` to `run` if your checkout is elsewhere.

```sh
git clone https://github.com/withsay-ai/withsay.git
git clone https://github.com/withsay-ai/withsay-bench.git
cd withsay-bench
```

Protocol 2 has been measured only locally, on a core integration head that is not yet public ([record](docs/RESULTS.md#protocol-2-local-run)); the public revision will be pinned here once it is merged. To reproduce the recorded protocol 1 results, check out core `9d6d430666533fe91816358ed924fea88912d4b8` and bench `d3af62b903779b9cee062a2436e206c78779e1e3`.

## What each experiment establishes

| Workload | Evidence | Boundary |
| --- | --- | --- |
| Historical replay | 1,980 τ-bench episodes, with exclusions retained | Coverage of prose extraction. Task reward is never a truth label. |
| Paired evidence | 174 cancellation anchors × 3 trace conditions | Sensitivity to tool evidence given a structured claim |
| Controlled actions | 640 episodes × 3 representations | State-based truth against any-success and exact-ID rules |
| SDK delivery | 90 scripts × 3 policies | Final output returned by a real OpenAI Agents SDK runner with a scripted model |
| Protected delivery | The same 90 scripts through the opt-in `run_protected` | Host-rendered confirmation for one authorized record, with the SDK delivery row as control |
| Memory withdrawal | 70 LongMemEval histories in LangGraph | Initial cleanup, recurrence, guarded writes, scope and recovery |
| Audit | 162 community ledger roots | Integrity checks and unchecked tails, independent of verdict accuracy |

These are custom diagnostics derived from public inputs. They do not constitute official τ-bench or LongMemEval scores. The [extraction study tools](extract-eval/) and [optional live-store tests](live-stores/) remain available independently.

## Use the result as a gate

```sh
python3.12 -m withsay_bench verify runs/community --enforce
python3.12 -m withsay_bench compare runs/community runs/candidate --fail-on-regression
```

A completed full run returns 0 even when the decision is `blocked`. Pass `--enforce` to return 2 on a failed challenge. Smoke failures always return 2. A new failing case returns 2 with `--fail-on-regression`. Missing, inconsistent or corrupt evidence returns 1. A successful comparison can still contain pre-existing failures.

[GitHub Actions](.github/workflows/check.yml) runs smoke and unit checks on pushes to main and pull requests. For a complete run choose **Run workflow**, select **full**, and optionally enable **enforce**. CI evaluates core `main` unless **core_ref** names another revision, and writes both revisions to the job summary. The workflow uploads the evidence before evaluating the optional full gate.
