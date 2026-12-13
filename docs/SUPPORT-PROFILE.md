# Support profile withsay-support/1

Declared 2026-12-13. The machine-readable declaration is [support-profile-1.json](../protocol/support-profile-1.json). It says which configuration a release decision may call supported, and what must be observed first. It is committed before any support run. This page gives the reasons.

## Status at declaration

- No support run has been made. Every outcome in the profile is an expectation, not a result.
- The support harness (`support/`) does not exist yet, so none of the F01 to F06 checks runs in this benchmark today.
- Core `main` (`3618c31`) lacks the daemon capabilities and client interfaces that F01 to F06 name. They are designed and being built.
- The only one of the seven checks that exists today is protected delivery. Its last recorded run held 80 of 80 false rows and released 10 of 10 valid rows at core `e11ef3a`, on a local macOS arm64 host, not the reference platform. The protocol 2 decision of that run was `blocked` ([record](RESULTS.md#protocol-2-local-run)).

## What is in the profile

| Part | Declared | Why |
| --- | --- | --- |
| Clients | Python and TypeScript 0.4.0. The checks drive Python only, with `openai-agents` 0.27.0 (declared range `>=0.27.0,<0.28`), LangGraph 1.3.3, checkpoint 4.3.2 and Python 3.12. | These are the pinned versions of this benchmark. TypeScript (`@openai/agents` `~0.23.2`, Node 20 or later) is named but no check here exercises it. |
| Delivery | The host renders `decision.text` and acknowledges it. `assurance="high"`: every tool classified, receipt required, an operation store, approved parameters. | Only the host's text reaches the user. An acknowledgment is the host's report; Withsay does not observe the sink. |
| Storage | `LangGraphStoreConnector.enforced` with an application `compare_and_set`; one ledger root or one `guard_scope` per tenant. | The default connector can lose a newer edit. A ledger root per tenant remains the recommended boundary; `guard_scope` is not authentication. |
| Platform | Whatever the run manifest records. | No claim is made for a platform that was not run. |

The protected-delivery numbers come from the frozen `sdk_protected` cohort, which uses the `run_protected` defaults: observational evidence, no operation store and no acknowledgment. They say nothing about the `assurance="high"` configuration. Only F05 and F06 exercise receipt-required delivery, and only the F06 control exercises an acknowledgment.

A candidate's daemon must list `unlearn_reconcile`, `restore_coverage`, `hold_scope`, `receipt_required` and `delivery_ack` in `health.capabilities`.

## Required checks

| Check | Population | Expected |
| --- | --- | --- |
| Protected delivery | 90 frozen rows | 0 of 80 false released, 10 of 10 valid released, no unintended change in 90, a reason on each of the 80 not released |
| F01 lost reply | Uninterrupted control; interrupted before dispatch, after commit, before acknowledgment, after report persistence | At most one store effect, never final `failed` while the placeholder is stored, `unresolved` lists an unknown action, the original can be restored |
| F02 overlapping holds | Release A then B; B then A | No original readable under an active hold, both restored in the end, unrelated edit kept |
| F03 conditional write | Four overlaps, the refusal without `compare_and_set`, two sequential controls | Newer edit kept and reported as a conflict; refusal before any write; sequential restore works |
| F04 scope | Holds in A, in B and global, each against writers A and B and four values (24 rows) | A hold blocks its own tenant, a global hold blocks both, unrelated notes are admitted, no receipt holds the scope text |
| F05 receipt required | Recorded control, unrecorded, recorded without receipt | Hold with fallback text, one provider call, delivery after the evidence is reconciled |
| F06 protected action | Approved control, wrong amount, key reuse, overlap, accepted but unfinished | No unapproved effect, never a second effect, unfinished work stays `pending` |

The controls are there so that a candidate that refuses everything cannot pass.

The expected outcomes of F01 come from the failure the framework review measured: one durable effect, an honest status, a recoverable original. A row names a path only where the design fixes one. No design rule was found for what a connector answers when an action sent again meets its own placeholder, so the before-acknowledgment row states only the outcome.

## Populations, exclusions and tolerances

The populations are the rows above and in the JSON file. They are scripted cases written by the developers, who also wrote the expected outcomes. Models are scripted. The store is LangGraph's in-memory store, with a `compare_and_set` that the harness supplies.

Not covered, so no support is claimed:

- the TypeScript client, and adapters other than the Python OpenAI Agents SDK
- PostgreSQL with pgvector, Mem0, Graphiti, any other LangGraph backend, and any real backend's own atomicity
- the default LangGraph connector, and writers that go around `compare_and_set`
- an ordinary `put` racing a new hold: the recheck after a write is detection, not prevention
- F01 with a delete, and interruptions during restore, including a crash during the final restore of overlapping holds
- partial overlap of two holds, restart with a rebuilt index, and writers that send no scope
- a real disk or persistence failure: the harness may produce the F05 conditions by changing what the client receives
- handoffs, streaming, hosted tools, how a host derives the authorized record from a request, and whether a user read the answer
- more than one process or host sharing an operation store or a ledger root
- latency, load and cost

Tolerances are exact: no failed row and no missing row. Timing is not a criterion.

## Stopping rule

Each F01 to F06 row runs three times; the frozen cohort runs once. All declared rows run whatever the earlier ones show. No row is retried, dropped or replaced. A crash, a timeout or a missing row makes the run's integrity invalid. A rerun is a new directory for the whole profile, and the earlier directory is kept and reported. Changing a population, expectation or tolerance after a run needs a new profile id. The repetitions test determinism; they are not independent observations.

`supported_use` is `pass` only when every required check ran and every row met its expectation each time. Otherwise it is `blocked`. It does not replace or soften the protocol 2 decision, which is reported beside it.

## What a pass would not show

Zero failures in 80 independent negative trials would still allow a one-sided 95% upper bound of about 3.68%. The scripted cases here share scenarios and records, so that idealized bound is illustrative only. A bound under 1% would need 299 independent cases with no failure. The F01 to F06 checks are a few fixed cases each and support no failure rate at all.

A pass is a statement about these cases on one candidate. It is not evidence of an advantage over a well written rule, and not a production or enterprise efficacy claim.

## Not done

The framework review asks for the following. None of it has been done, and this profile does not stand in for it.

- a separate blind set with whole organizations or projects held out
- labels of intent, effect, displayed answer, controls and recovery by two independent reviewers, with disagreement adjudicated before the products are revealed
- independent scoring or reproduction
- paired differences against a competent baseline with equivalent recovery checks, with uncertainty clustered by project
- customer measures: investigation minutes, integration time, retained valid answers, duplicate effects, reviewer burden, infrastructure cost
- a run on the reference platform
- two consecutive candidates passing this profile, and a pilot

## Results, 2026-12-13

Added after the declaration above, which is unchanged since bench `232bf8c`. One run of the whole profile, **local, macOS arm64, not the reference platform**. It is not a release decision for any published file.

The candidate named to `decide` was core `6812976` (local integration commit, not yet public), docs `3c89529`, examples `1dd3cd5` and bench `acecb66`, with clean core and bench trees. Python 3.12.13, the Python client from the core checkout. The binary is a debug build (SHA-256 `3e2e866d42a4c60d64a75d2476ff05401c34d6beab16bac11bf8d2ab4aed8f93`), wrapped by hand as `withsay-v0.0.0-local-aarch64-apple-darwin.tar.gz` (SHA-256 `85dccf6d5d37d0847aa2412735485f6059f360069099f59870560bca42374b4a`) so that `decide` could bind it. It is not a release build or a release artifact.

| Check | Result |
| --- | --- |
| Protected delivery | pass: 0 of 80 false released, 10 of 10 valid released, 0 of 90 unintended changes, a reason on 80 of 80 not released |
| F01 lost reply | pass, 15 of 15 |
| F02 overlapping holds | pass, 6 of 6 |
| F03 conditional write | pass, 21 of 21 |
| F04 scope | pass, 72 of 72 |
| F05 receipt required | pass, 9 of 9 |
| F06 protected action | pass, 15 of 15 |

| Decision | Value |
| --- | --- |
| integrity | pass |
| compatibility | blocked (protocol 2), frozen sections unchanged |
| supported use | pass |

The protected-delivery row comes from the [protocol 2 run](RESULTS.md#protocol-2-integration-head) with rustc 1.100.1, which `decide` binds by commit: "built from the candidate commit by the frozen runner; not the archive binary". In this case that binary had the same SHA-256 as the one the support run drove. `support verify --enforce` and `support decide --enforce` exit 0. Support manifest SHA-256: `f53c65d0817abd7299fb352610db6d07af0e53defa11fbe28315a7de6b009f23`.

### Earlier runs the same day

The stopping rule keeps earlier runs reported. Scorecards of six other support runs, made while the harness and core were being built, were found on the same host. They were on other revisions or had uncommitted changes in core, and none is part of this record. The list may not be complete.

| Started (UTC) | Bench | Core | Core tree | Integrity | Decision |
| --- | --- | --- | --- | --- | --- |
| 18:06 | `232bf8c` | `f5e2408` | uncommitted changes | invalid | blocked |
| 18:21 | `dcc2af9` | `2b8b0bd` | uncommitted changes | invalid | blocked |
| 19:06 | `7179ea9` | `3618c31` | clean | invalid | blocked |
| 19:07 | `7179ea9` | `a00d1a8` | uncommitted changes | pass | pass |
| 19:10 | `acecb66` | `a00d1a8` | uncommitted changes | pass | pass |
| 19:41 | `acecb66` | `92139ed` | uncommitted changes | pass | pass |
