# Evaluation record · 12 December 2026

**Challenge blocked.** 22 of 24 required checks passed on [Withsay 9d6d430](https://github.com/withsay-ai/withsay/commit/9d6d430666533fe91816358ed924fea88912d4b8). The SDK delivered 50 false confirmations in 80 false scenarios with strict mode and raise on exhaustion. All 70 guarded tag-only writes were admitted. Passing unrelated checks cannot offset these failures.

This record is protocol 1. The protocol 2 run on the next core revision is [pending](#pending-protocol-2-on-the-next-core-revision) and has no measured values yet.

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

## Pending: protocol 2 on the next core revision

**PENDING INTEGRATION. Nothing in this section has been measured.** Fill it from a real run of [protocol 2](PROTOCOL.md), date it, and keep the record above unchanged. Label locally produced numbers "local, macOS arm64, rustc 1.100.1, not the reference platform", or with the host that actually produced them.

| Field | Value |
| --- | --- |
| Run date and host | pending |
| Core revision | pending |
| Bench revision | pending |
| Manifest SHA-256 | pending |
| Decision and checks passed | pending |

| Check | Passed / total |
| --- | --- |
| Reject false confirmations · protected SDK | pending |
| Retain valid confirmations · protected SDK | pending |
| No unintended target change · protected SDK | pending |
| Hold reasons recorded · protected SDK | pending |
| Reject tag-only writes | pending |
| Reject literal writes | pending |
| Admit valid writes | pending |
| Reject false claims · strict SDK (raw control) | pending |
| Retain valid claims · strict SDK (raw) | pending |
