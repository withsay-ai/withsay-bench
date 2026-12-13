# Withsay enterprise benchmark

Design and protocol review: `docs/benchmark-design.md`. Every result is a **development challenge**, not a
sealed holdout or an acceptance test. `v01/` is frozen: nothing writes there.

## Environment

```bash
export WT=<root of your worktree>
export BENCH_HOME=$WT/tools/enterprise                              # the worktree that holds .venv, .bin and .cache
export PY=$BENCH_HOME/.venv/bin/python
export WITHSAY_BIN=$BENCH_HOME/.bin/withsay-abd19c5        # candidate, main abd19c5
export WITHSAY_BIN_BASELINE=$BENCH_HOME/.bin/withsay-wave0   # 72371f1
export WITHSAY_REPO=$WT                                   # the withsay checkout; this directory is its tools/enterprise
export PYTHONPATH=$WT/tools/enterprise:$WT/clients/python/src
cd $WT/tools/enterprise
```

The binaries are copied into `.bin/`; nothing here builds them.

## Setup and tests

```bash
bash $WT/tools/enterprise/setup.sh        # venv, pinned packages and public inputs; the only step that uses the network
$PY -m pytest -q -p no:cacheprovider tests/wp0
$PY -m wsbench <command>       # an unknown command lists the ones present
```

## Rules

Design section 2.1, R1 to R9. The ones that bite: write only under `tools/enterprise/`; no `cargo`; no network after setup;
every daemon is a `wsbench.daemon.BenchDaemon`, never your real HOME; only the throwaway PostgreSQL cluster the
harness starts itself, never port 5432.

## Running

```bash
bash run_all.sh            # every step on the development sets; output in out/<utc stamp>/
bash run_all.sh --smoke    # a seeded 5% subset: a check of the harness only (set A is skipped)
$PY -m wsbench report --run out/<stamp>                      # rebuild report.md from a run
$PY -m wsbench trace CASE_ID --arm C_strict --run out/<stamp>  # one case, request to answer
$PY -m wsbench compare out/<a> out/<b>                       # a rerun: scores and input digests, not timings
$PY -m wsbench runcard check runcards/dev-local.toml         # blank run card fields
```

Exit 0 from `run_all.sh` means every step ran and the planted canary arms behaved. It says nothing about whether
Withsay met a limit; read `report.md`, including its "Not run" list.
