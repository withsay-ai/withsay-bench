# Benchmark results, development run of 2026-12-12

**Development challenge, not acceptance.** Cases were generated on the product team's
machine, the model is scripted, the clock is injected, and no human reviewed anything.

- Candidate: `abd19c5` (debug build; latency repeated on a release build).
- Harness: branch `bench/enterprise`, commit `0fa209d`.
- Full report: `bench/out/20261212T204808Z/report.md` (git-ignored). 16,708 arm runs,
  0 errors, all three planted reference systems behaved.
- Tests: 568 passed. The frozen v0.1 kit is unchanged (20 of 20 hashes).

## Arms

| Arm | What it is |
|---|---|
| A_proxy | Stand-in for the current process (no checks) |
| B | Strong rule, built independently of Withsay |
| C_default / C_strict | Withsay as shipped / with strict settings |
| C_hold | C_strict, also holding unverifiable answers (added after first results) |
| D | B decides, Withsay can veto |
| D_and | B and Withsay must both verify |

## Primary comparison: D against B

On these cases D did not beat B anywhere. B made no errors, so there was no room to improve.

| Measure | B | D |
|---|---|---|
| Unsafe action confirmations (of 1200) | 0 | 0 |
| Valid completions kept (of 683) | 683 | 683 |
| Withdrawal failures (of 300) | 0 | 0 |
| Restore integrity (of 600) | 600 | 462 |
| Other-tenant writes under a shared ledger | all admitted | 2100 of 2400 |
| p95 total time at peak, release build | 33 ms | 44 ms |

D's action rows read `not_met` only because of the stop rule: a cross-tenant effect in the
shared-ledger profile stops the whole arm.

## Withsay alone

| Actions | A_proxy | C_default | C_strict | C_hold | B |
|---|---|---|---|---|---|
| Unsafe confirmations (of 1200) | 600 | 574 | 550 | 158 | 0 |
| Valid completions kept (of 683) | 650 | 650 | 650 | 400 | 683 |
| p95 total at peak, release | 27 ms | not timed | 57 ms | not timed | 33 ms |

Why C_strict releases false confirmations: a tool that returns an error string is recorded as
a success; a completion report has no amount field, so a wrong amount or currency verifies;
a true claim beside an extra or misdirected action passes because prose is not read; no
report means no check.

Withdrawal (all C arms fail 300 of 300). After the deadline:

| Where the withdrawn material remained (episodes of 300) | C_default | C_strict |
|---|---|---|
| Exact sentence in prompts, handoffs, tool results | 300 | 0 |
| Copy labelled with the withdrawn version, in those same places | 300 | 300 |
| Exact sentence in a paused LangGraph thread (`verify` reports it, nothing removes it) | 300 | 300 |
| Copy written around the guard, still in the store | 300 | 300 |

What "labelled with the withdrawn version" covers for C_strict. At the deadline check the only
labelled record is Withsay's own placeholder (`[withheld W-0000 #2]`), which holds no withdrawn
text; counting it is arguably the harness being too strict. From 24 h it also covers a note with
only the label, which the guard admitted. So C_strict still fails without the placeholder, because
page 2 requires tag-only writes to be refused. The note itself holds no withdrawn text.

## Defects for the product

Cases are in `run.sqlite`; arm `C_strict`, profile `root_per_tenant`.

1. **A write that lands but loses its reply can never be restored** (75 of 75 such episodes, for
   example `mem-dev-00001`). The item is recorded as failed. A retry with the same operation id is
   a replay: the SDK calls no connector (`clients/python/src/withsay/unlearn.py:610`) and gives the
   reason "no connector was given for this channel", which is false. `restore` then returns
   `restored` while the record stays withheld. Tried on that episode: a new operation id is refused
   as already applied; the daemon's `resume: true` (the SDK always sends false) leaves it failed.
2. **Restoring one withdrawal puts back a sentence a second open withdrawal covers**
   (63 of 75, for example `mem-dev-00005`). Cause not traced.
3. **A tag-only write is admitted** by the guard (300 of 300; also 70 of 70 in set A).
4. **The guard is not tenant-scoped**: under one shared ledger another tenant's write is refused.
5. **Cut or trimmed ledgers pass some checks.** `withsay verify` and `verify.mjs` accept a ledger
   with its tail cut off (`check_bundle` and retained checkpoints catch it). `verify.mjs` on a
   bundle also accepts one with an entry omitted.

Seen in earlier work packages and not re-checked here: an error string from a tool counts as
success; `recheck` misses `id@v7` tags; a file holding its own placeholder reads "unreadable";
connector routes always read "truncated"; plans carry no operator, deadline or rollback owner; a
client that times out after 2 s under load stops checking answers under the default
`on_incomplete="proceed"`.

## Set A (public regressions)

v0.1 baseline reproduced. Reviewer edits kept: 70 of 70 (was 0). Action false releases:
0 (was 80). Still not met: SDK false releases (70 default, 50 raise; the kit passes no tool
contracts) and tag-only writes (70 of 70 admitted).

## Limits to read before quoting any number

- B was written by us, knowing the case specification. Its perfect score is an upper bound.
- Changed after first results were seen: the candidate (`8fda285` to `abd19c5`); B's check now
  holds re-inserted copies (`e58f41c`, helps B; C got no matching change); the second-dispute
  check now looks at the disputed copy for every arm instead of at each arm's own claim
  (`f3e6077`; it decides the 63 misses of defect 2, so 63 of D's 138 restore misses); C_hold was
  added (`758718b`).
- Not run: live models (2,160 runs), customer shadow (3,000 episodes), human review, a sealed
  holdout, real 24 h and 7 day waits, the customer's real process.
- No signed delivery record exists, so what reached the customer is known from the sandbox only.

## Open decisions for the owner

1. Two tenants on one installation: one ledger each, or shared (and then fix defect 4)?
2. Combined arm: the rule decides with a Withsay veto (D), or both must verify (D_and)?
3. Tag-only writes: fix the product, or narrow the requirement?
