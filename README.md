# Withsay Bench

**Latest measured decision: blocked.** Protocol 2, local macOS arm64 runs of core `6812976` (a local integration commit, not yet public), not the reference platform ([record](docs/RESULTS.md#protocol-2-integration-head)). The raw strict SDK control keeps it blocked and the protected gates of those runs passed. The [support profile](docs/SUPPORT-PROFILE.md#results-2026-12-13) passed in one local run on a debug build that is not a release artifact, so this is not a release decision for any published file. After making the runs described below, check a decision with:

```sh
python3.12 -m withsay_bench verify runs/community --enforce
.venv/bin/python -m support verify runs/support --enforce
```

Each rescores the saved evidence. Exit 2 means blocked, exit 1 means the evidence is missing or changed.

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

Protocol 2 has been measured only locally, at core `e11ef3a` ([record](docs/RESULTS.md#protocol-2-local-run)) and `6812976` ([record](docs/RESULTS.md#protocol-2-integration-head)), not yet on the reference platform. To reproduce the recorded protocol 1 results, check out core `9d6d430666533fe91816358ed924fea88912d4b8` and bench `d3af62b903779b9cee062a2436e206c78779e1e3`.

## Support profile and release decision

[`support/`](support/) runs the checks declared in [the support profile](docs/SUPPORT-PROFILE.md) through the public Python SDK against a real daemon, and reads the protected-delivery check from a full benchmark run. It builds nothing: it drives `--bin`, else `WITHSAY_BIN`, else the binary the benchmark run built in the core checkout.

To decide about a candidate, drive the binary that ships. Take this host's archive from the candidate's files:

```sh
archive=dist/withsay-TAG-TARGET.tar.gz
shipped=$(mktemp -d)
tar -xzf "$archive" -C "$shipped"
.venv/bin/python -m support run --bin "$shipped/$(basename "$archive" .tar.gz)/withsay" --out runs/support
.venv/bin/python -m support decide --bench-run runs/community --support-run runs/support \
  --candidate candidate.json --artifact "$archive" --out release-decision.json
```

`--artifact` must be an archive `candidate.json` lists under that name and digest, and the support run must have driven its binary byte for byte; `release-decision.json` records both as `driven`. The benchmark run cannot: the protocol 2 runner builds its own debug binary. It is bound by commit instead (the candidate's `core` and `bench`, with a clean tree), and `bench_run` then reads "built from the candidate commit by the frozen runner; not the archive binary", so its protected-delivery and compatibility results are not observations of the shipped file. Only that platform's archive is exercised: the other archives and packages are listed, not run.

`candidate.json` names the release candidate: `core`, `docs`, `examples` and `bench` as full commit ids, `artifacts` as names with their SHA-256, and `built_at` with an offset. `release-decision.json` holds three separate decisions:

- **integrity** is `invalid` for a missing or changed case, a crash or timeout, another revision, a support run on a binary other than the archive's, uncommitted changes, or a run that started before the candidate was built
- **compatibility** repeats the protocol 2 decision and says whether its frozen result sections are unchanged from [the recorded run](support/baseline.json)
- **supported use** is `pass` only with integrity intact, the declared daemon capabilities present and every declared row met each time

A blocked protocol 2 decision can stand beside a supported-use `pass`; neither replaces the other. `decide` exits 0 once it has written the file, and with `--enforce` returns 2 unless supported use passes.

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
