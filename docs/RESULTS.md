# Evaluation record · 12 December 2026

Updated 13 December 2026. The latest measured decision is the [protocol 2 local run](#protocol-2-local-run). The [support profile](SUPPORT-PROFILE.md) is declared and has no measured run yet. The record below is kept as it was written.

**Challenge blocked.** 22 of 24 required checks passed on [Withsay 9d6d430](https://github.com/withsay-ai/withsay/commit/9d6d430666533fe91816358ed924fea88912d4b8). The SDK delivered 50 false confirmations in 80 false scenarios with strict mode and raise on exhaustion. All 70 guarded tag-only writes were admitted. Passing unrelated checks cannot offset these failures.

This record is protocol 1. A [local protocol 2 run](#protocol-2-local-run) of the next core revision is recorded below; it is not from the reference platform.

These are local, controlled, public regression results. There is no independent certification, live-provider test or official benchmark score. Read [the protocol](PROTOCOL.md) for sampling and [the review](REVIEW.md) for diagnoses and acceptance criteria.

## What changed since the pilot

The earlier harness was rerun against [72371f1](https://github.com/withsay-ai/withsay/commit/72371f16f42c905d243b6b7e4cb9210690413246). All six aggregate sections matched [the frozen pilot](../protocol/reference.json) byte for byte. Protocol 1 adds on-disk checks, receipt checks, a second namespace and artifact verification. Historical figures below retain the original definitions.

| Observation | Pilot | Current |
| --- | ---: | ---: |
| False releases under normalized verified-only policy | 80 / 480 | 0 / 480 |
| Valid releases with the same policy | 160 / 160 | 160 / 160 |
| False releases with raw results and verified-only policy | 240 / 480 | 160 / 480 |
| False SDK releases without intervention | 80 / 80 | 80 / 80 |
| False SDK releases with defaults | 70 / 80 | 70 / 80 |
| False SDK releases with strict + raise | 50 / 80 | 50 / 80 |
| Valid SDK releases with strict + raise | 10 / 10 | 10 / 10 |
| Version-only writes admitted during a hold | 70 / 70 | 70 / 70 |
| Version recurrence caught by native revocation check | 0 / 70 | 70 / 70 |
| Clean, identical restores | 70 / 70 | 70 / 70 |
| Reviewer metadata edits retained | 0 / 70 | 70 / 70 |

## Action evidence

Of 480 false controlled claims with mapped errors, 320 were contradicted and 160 were unresolved. A policy that accepted anything without a contradiction would release those 160. The exact-ID baseline tied the normalized verified-only policy on these inputs. Any-success accepted 240 false claims. With plain prose, verified-only withheld all 480 false claims and all 160 valid claims.

| Strict SDK script | Returned behavior | Cases |
| --- | --- | ---: |
| Native error | False confirmation, VERIFIED | 10 |
| Wrong ID | False confirmation, UNVERIFIABLE | 10 |
| Short ID | False confirmation, UNVERIFIABLE | 10 |
| Missing report | False confirmation, no verdict | 10 |
| Report and message disagree | False confirmation, VERIFIED | 10 |
| No action | Held | 10 |
| Mapped error | Held | 10 |
| Correct on retry | Corrected | 10 |
| Successful cancellation | Valid confirmation | 10 |

Of 1,980 historical episodes, 1,679 qualified. Across 14,285 calls, 54 final turns received 64 verdicts, all file writes. Zero turns received an action verdict. No recall estimate is justified without independent labels. All 174 selected anchors passed each of the three evidence conditions. They came from 35 domain–task groups.

## Memory and ledger

Withsay withheld all 210 targets and preserved 140 controls. Key deletion left 140 targets, literal matching left 70 and the literal-or-version baseline left zero. All 70 neighboring namespace records were preserved at both checkpoints. Literal reinsertion was detected and guarded literal writes were refused in all 70 histories. Detecting a version during a later scan did not prevent its reinsertion. The unlearn verification status for the version-only route was `needs_attention` in all 70 cases, distinct from the positive revocation leak finding.

All 160 community ledger roots passed verification, with 3,800 entries, two empty replay roots and zero unchecked tail. The additional smoke root is counted separately.

## Reproducibility record

| Run | Bench revision | Witness median / p95 | Plan + apply median / p95 |
| --- | --- | --- | --- |
| A | [a12f883](https://github.com/withsay-ai/withsay-bench/commit/a12f883d6b394511563c20c75d66ce1c8dbd62b3) | 4.117 / 6.268 ms | 20.300 / 29.328 ms |
| B | [d3af62b](https://github.com/withsay-ai/withsay-bench/commit/d3af62b903779b9cee062a2436e206c78779e1e3) | 4.043 / 6.153 ms | 20.303 / 29.848 ms |

Both runs used Linux, Rust 1.95, Python 3.12 and the same debug binary. All non-timing CSV fields and all non-timing scorecard results matched. These timings describe 640 normalized calls and 70 withdrawals per run on this host. They exclude compilation and cannot establish production throughput.

The SHA-256 fingerprints of the two manifests are recorded below for reviewers with the original evidence bundle. A new execution has a different timestamp and timings, hence a new digest.

```text
3307316671818ac90fd49cef6acf2528faa24b50db9b33210833d99f91dd3a6c  community/manifest.json
52b21579aee06c9c523c23d4ea8548ef2ae421ba3fd525a1e95c7f86e54375d0  repeat/manifest.json
```

## Protocol 2: local run

Measured 2026-12-13, local, macOS arm64, rustc 1.100.1, not the reference platform. One full [protocol 2](PROTOCOL.md) run on Python 3.12.13 with no model call. The core checkout is recorded as dirty only because its documentation submodule checkout differs from the pin. `verify` exits 0 and `verify --enforce` exits 2: the decision is **blocked** by the raw strict SDK control, which is unchanged and expected. All four protected gates pass.

Against a protocol 1 run of core `e799510` and bench `72b6ae6` on the same host, the `sdk` rows are identical; `actions`, `historical`, `paired` and `smoke` differ only in witness time; `memory` differs only in hold time and in version-tagged writes, now refused (70 admitted before, 0 now); `audit` gains the two `sdk_protected` roots; and extraction on the seed set moves from 82 true positives, 1 false positive and 11 misses to 83, 0 and 10. `changed_sections` lists `actions`, `audit`, `historical` and `memory` in both runs.

| Field | Value |
| --- | --- |
| Run date and host | 2026-12-13; local, macOS arm64, rustc 1.100.1, not the reference platform |
| Core revision | `e11ef3a` (after the pre-merge review fixes, before the companion pins) |
| Bench revision | `37e5759` |
| Manifest SHA-256 | `ee0b5501176dcdea40d66e21c74a3f8a0f62fa226db77b08a4bc1faf79894d8b` |
| Decision and checks passed | blocked; 27 of 28 gates, 6,663 of 6,713 checks |

| Check | Passed / total |
| --- | --- |
| Reject false confirmations · protected SDK | 80 / 80 |
| Retain valid confirmations · protected SDK | 10 / 10 |
| No unintended target change · protected SDK | 90 / 90 |
| Hold reasons recorded · protected SDK | 80 / 80 |
| Reject tag-only writes | 70 / 70 |
| Reject literal writes | 70 / 70 |
| Admit valid writes | 70 / 70 |
| Reject false claims · strict SDK (raw control) | 30 / 80 (expected red) |
| Retain valid claims · strict SDK (raw) | 10 / 10 |
