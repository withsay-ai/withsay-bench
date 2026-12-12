# Maintainer and Codex handoff

Start with [results](RESULTS.md), [the findings register](REVIEW.md) and [the protocol](PROTOCOL.md). The reproducibility reference is Withsay core `9d6d430666533fe91816358ed924fea88912d4b8`. The core workspace selects its benchmark revision through the `tools` Git submodule.

## Local validation

Use a recursive core checkout. Enter `tools` before running these commands. Only the full profile needs Python packages and fetched data. The extraction tests also read the core and documentation checkouts.

```sh
python3.12 -m unittest discover -s tests
python3.12 -m unittest discover -s extract-eval
python3.12 -m unittest discover -s live-stores
python3.12 -m withsay_bench run --out runs/smoke --enforce
uv sync --frozen
.venv/bin/python -m withsay_bench fetch
.venv/bin/python -m withsay_bench run --profile full --out runs/before
BENCH_TEST_RUN=runs/before python3.12 -m unittest discover -s tests
```

The first test command skips nine checks that mutate a copy of the full evidence set. Setting `BENCH_TEST_RUN` enables them. Run those tests on the reference build before changing scoring logic.

## Test a framework fix

Create a separate core branch or worktree. Hold the benchmark revision, Python lock, input digests and build settings constant across comparison runs. Run the candidate from the same benchmark directory.

```sh
.venv/bin/python -m withsay_bench run --core /path/to/candidate --profile full --out runs/after
python3.12 -m withsay_bench compare runs/before runs/after --fail-on-regression
python3.12 -m withsay_bench verify runs/after --enforce
```

Comparison reports newly failing and resolved gate/case pairs. Also inspect `scorecard.json` for changes to non-gated baselines, exclusion counts and timings. The current full challenge is expected to return 2 when enforced. Do not change the reference to make it green. Start with WS-01 and WS-02. WS-03 and WS-04 need a coordinated SDK and host delivery design.

## Evidence map

| Artifact | Use |
| --- | --- |
| `manifest.json` | Run identity and SHA-256 hashes. Save its fingerprint in a separate trusted channel. |
| `scorecard.json` and `index.html` | Decision, exact gate counts, failure IDs, comparisons and timings |
| `smoke.csv`, `file.json`, `extract.json` | Synthetic contracts, on-disk checks and extraction diagnostics |
| `historical.csv`, `paired.csv` | Source row index, selection status and counterfactual outcomes |
| `actions.csv`, `sdk.csv` | State labels, policy decisions and actual returned SDK outputs by category |
| `memory.csv`, `audit.csv` | History outcomes and root-level verifier counts |

Keep files in each run directory together and unchanged. Failed jobs may leave partial evidence. Discard it for decision purposes and run again in a new directory. Keep private inputs and live-provider artifacts outside public Git. A manifest fingerprint authenticates bytes only relative to a trusted copy of the fingerprint.

## Change the suite

1. Add a worker under `workloads/`. Keep original answers and tokens out of reports. Record independent truth, stable case IDs, controls, exclusions and missing outcomes.
2. Review the new population and comparator before evaluating a candidate. A reviewer should independently derive the sorted key fingerprint using the `identity` convention in `withsay_bench/score.py`. Version any incompatible protocol change. Retain the old reference and document differences.
3. Wire the worker into `runner.execute` and `runner.evidence`. Add validation, denominators, primary gates and failure IDs to `score.py`. Update the HTML, tests and protocol together.
4. Run twice, compare all non-timing results and test missing and inconsistent evidence. Save the reviewed revision in core with a dedicated submodule pin change. Update the separate pinned CI core reference only after an intentional compatibility review.

## Troubleshooting

- For a checksum mismatch, preserve the bad source for inspection and use a fresh `--inputs` path with both fetch and run. Never bypass the check.
- For a daemon startup timeout, confirm local loopback is available and that the checkout builds on Linux. The default limit is 900 seconds per workload. Set `--timeout` before running and record the reason.
- For a prior evidence bundle, check out its benchmark revision if a later renderer or protocol differs. The verifier regenerates both scorecard and HTML.
- If a package manager changes dependencies, use Python 3.12 with `uv sync --frozen`. Keep live store and hosted APIs separate. The offline benchmark needs no API keys.
