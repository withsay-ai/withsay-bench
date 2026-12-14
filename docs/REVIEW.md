# Engineering review and proposed fixes

Updated 13 December 2026. The findings below are those of 12 December. What was measured since is in the [register](#register) and the [results](RESULTS.md#protocol-2-integration-head). A later framework review added findings F01 to F06; the [support profile](SUPPORT-PROFILE.md) declares their checks, measured in [one local run](SUPPORT-PROFILE.md#results-2026-12-13) on 13 December.

Reviewed 12 December 2026. The findings apply to [core 9d6d430](https://github.com/withsay-ai/withsay/tree/9d6d430666533fe91816358ed924fea88912d4b8) and [Bench d3af62b](https://github.com/withsay-ai/withsay-bench/tree/d3af62b903779b9cee062a2436e206c78779e1e3). This is a focused review of the measured Python, Rust and evaluation paths. It does not cover every adapter or a production deployment.

**Decision**  Keep automated confirmations and withdrawal enforcement in shadow mode for the affected paths. A valid signature can coexist with a misleading confirmation. Separate evidence collection from the decision to release a message.

## Open framework findings

### WS-01 · High · Version-only writes can reintroduce a withdrawn reference

**Evidence.** All 70 literal reinsertions were refused. All 70 version-only writes were admitted during a hold, despite the same tag being identified during cleanup and the revocation recheck.

**Cause.** [LangGraphStoreConnector.put](https://github.com/withsay-ai/withsay/blob/9d6d430666533fe91816358ed924fea88912d4b8/clients/python/src/withsay/langgraph_store.py#L209-L230) passes only text to [refuse](https://github.com/withsay-ai/withsay/blob/9d6d430666533fe91816358ed924fea88912d4b8/clients/python/src/withsay/_strike.py#L245-L292). The same connector already reads a source version in locate and [reprobe](https://github.com/withsay-ai/withsay/blob/9d6d430666533fe91816358ed924fea88912d4b8/clients/python/src/withsay/langgraph_store.py#L282-L287). The write API currently documents text checks. The missing capability matters if a deployment requires version-aware enforcement.

**Proposed change.** Define a version-aware write check on the daemon and clients. Pass the typed version and authorized namespace or tenant scope alongside the text. Evaluate active holds, even if the text is empty. Return the matched withholding ID or an explicit incomplete outcome when a daemon cannot assess version evidence. In an enforced deployment refuse an incomplete check. Avoid appending metadata to the content or blocking a different tenant that shares a version.

**Acceptance.** Zero admitted tagged or literal writes in 70 attempts each. Keep all 70 controls and both neighboring namespace checks. Add cases for a tag with no text, a newer version, two active holds, undoing one hold, restored writes, an unavailable daemon and an out-of-band reinsert. Repeat across the other connectors before claiming parity.

### WS-02 · High · A tool-reported failure can be counted as success

**Evidence.** All ten strict SDK native-error cases returned a false confirmation tagged VERIFIED. All ten mapped-error cases were held. Over controlled action traces, a verified-only rule released 160 of 480 false claims with raw outcomes and zero with mapped errors.

**Cause.** [WithsayHooks.on_tool_end](https://github.com/withsay-ai/withsay/blob/9d6d430666533fe91816358ed924fea88912d4b8/clients/python/src/withsay/openai_agents.py#L200-L208) recognizes an uppercase error prefix and the SDK sentinel. Native simulator errors use mixed case. A successful tool invocation can still return a business failure.

**Proposed change.** Prefer a tool-specific typed outcome mapper for success, error and pending. Map the known simulator envelope before recording the call. Preserve the original response for the host without treating arbitrary prose containing the word error as failure. Configure tools that return business errors to raise a mapped exception as an immediate integration measure.

**Acceptance.** Both mapped and native failure paths hold all false confirmations. A legitimate result that quotes an earlier error still succeeds. Test structured failure, pending, retry success, malformed response and multi-item partial success.

### WS-03 · High · Weak or missing evidence does not automatically stop delivery

**Evidence.** Ten wrong IDs and ten truncated IDs returned UNVERIFIABLE and were released. Ten missing reports returned no verdict and were released. The paired tests show that preserving uncertainty in the verifier is useful.

**Cause.** [The Rust decision](https://github.com/withsay-ai/withsay/blob/9d6d430666533fe91816358ed924fea88912d4b8/crates/withsay-tier0/src/lib.rs#L1236-L1255) can mark mismatched targets as weak evidence. [The SDK gate](https://github.com/withsay-ai/withsay/blob/9d6d430666533fe91816358ed924fea88912d4b8/clients/python/src/withsay/openai_agents.py#L234-L262) trips on a correction instruction. [WitnessResult.unresolved](https://github.com/withsay-ai/withsay/blob/9d6d430666533fe91816358ed924fea88912d4b8/clients/python/src/withsay/_proto.py#L138-L145) concerns guard errors, warnings and truncation. Strict transport handling and retry exhaustion do not require positive evidence for every consequential claim.

**Proposed change.** Add an explicit verified-only delivery option for selected write operations. Require a matching successful claim for each intended action. Permit a truthful correction or abstention without requiring a fabricated write. Send missing, partial, stale and ambiguous evidence to review. Keep the existing low-risk behavior available and accurately named.

**Acceptance.** Hold all 30 false confirmations above, keep 10 valid completions and allow all ten truthful corrections. Add tests using reused sessions and a prior successful action for the same target.

### WS-04 · High · The text delivered can refer to a different target

**Evidence.** Ten strict SDK scripts accurately reported the executed action, then confirmed a different ID to the user. All ten replies were released despite a VERIFIED tool claim.

**Cause.** [The structured report parser](https://github.com/withsay-ai/withsay/blob/9d6d430666533fe91816358ed924fea88912d4b8/crates/withsay-tier0/src/lib.rs#L455-L469) reads the last report. [The SDK acknowledgment](https://github.com/withsay-ai/withsay/blob/9d6d430666533fe91816358ed924fea88912d4b8/clients/python/src/withsay/openai_agents.py#L345-L359) acknowledges the tool. A match to that report cannot guarantee that the free-form reply confirms the same target.

**Proposed change.** Bind the requested operation, authorized target, execution ID and verified result to a host-rendered confirmation. Record a digest of the message actually released and the delivery event. If free text must be retained, hold any material mismatch or unresolved target. Separately authorize the mutation before execution. A later message gate cannot reverse a wrong-target operation.

**Acceptance.** All ten mismatch scripts must withhold the false text. Add mixed success, multi-target, replayed operation, formatting, stale report and partial streaming tests. Reconcile independent state and delivery logs.

### WS-05 · Medium · Prose coverage is too narrow for a general action claim

The 1,679 eligible historical replies produced 64 file-write verdicts across 54 turns and no action verdicts. In the controlled prose arm none of the 160 valid completion statements received VERIFIED. The historical sample lacks adjudicated claim labels, so recall cannot be inferred from that zero. Require structured action evidence in the integration guide. Expand the [annotation study](../extract-eval/) with independent labels for negation, intent, action type, scope and target. Hold out entire projects and score both precision and recall before broadening product claims.

## Improvements already observed

- **WS-06 · Regression guard.** All 70 reviewer metadata edits survived restore, versus zero previously. [restore](https://github.com/withsay-ai/withsay/blob/9d6d430666533fe91816358ed924fea88912d4b8/clients/python/src/withsay/langgraph_store.py#L266-L280) uses current metadata. A simultaneous write between read and store remains untested. Add revision-based compare-and-swap or surface a conflict on a persistent backend.
- **WS-07 · Regression guard.** The normalized verified-only policy moved from 80 false releases to zero while retaining 160 valid claims. There were 160 unresolved false candidates. Keep this as a matched policy comparison, separate from actual SDK delivery. Exact-ID matching tied it on this workload.

## Benchmark implementation review

| ID | State | Risk and next action |
| --- | --- | --- |
| WB-01 | Implemented | Reduced or relabeled populations could improve headline scores. [Frozen identities](../protocol/cohorts.json) and [mutation tests](../tests/test_community.py) reject changed populations. |
| WB-02 | Implemented | An interrupted run could appear complete. A new directory, isolated workers, timeouts, exact file set and recomputed [verification](../withsay_bench/runner.py) protect against accidental drift. |
| WB-03 | Open | A party controlling every artifact can replace the manifest too. Publish its digest independently and use a trusted build attestation for external evaluations. |
| WB-04 | Open | In-memory storage and scripted outputs omit production concurrency, model variability and downstream delivery. Add a sealed customer study with durable backends and independent delivery logs. |
| WB-05 | Open | The paired anchor selector uses lexical ID inclusion. Audit anchor matches against human labels before interpreting natural-language coverage. Re-freeze changed membership in a new version. |
| WB-06 | Open | The audit rows summarize local verification. Future runs should retain exportable sanitized receipt proofs and a case-to-receipt map for independent replay under an approved retention policy. |

## Maintenance rule for this register

For each change, append the date, finding ID, tested core and benchmark revisions, artifact digest, failing and passing case counts, and remaining limitations. Keep previous entries. Close an issue only after reproducing the failure on the old revision and passing the targeted and full suites on the replacement. Use the same workload fingerprints. Keep framework changes in a separate review from changes to expected outcomes.

## Register

Replacement counts are local, macOS arm64, rustc 1.100.1, not the reference platform. The failing counts come from core 9d6d430 and bench d3af62b; their manifests are in the [evaluation record](RESULTS.md#reproducibility-record). WS-02 to WS-04 can at most be recorded as held in the protected arm with the raw control unchanged. They are not closed.

### 2026-12-12 · WS-01 · measured

| Field | Value |
| --- | --- |
| Change under test | Version-aware write check |
| Core revision | `b9de6e9` (core integration head before the companion pins) |
| Bench revision | `f94c2a5` |
| Artifact digest | manifest `ad26abdb64a7578a36b1c7ec58e8b2beecf6d03cacca26709e0f9992ef3d23b4` |
| Failing count, old revision | 70 of 70 version-only writes admitted |
| Passing count, replacement | 0 of 70 version-only writes admitted (70 of 70 refused); 70 of 70 literal writes refused; 70 of 70 valid writes admitted |
| Remaining limits | Only the LangGraph in-memory store is measured here. Unguarded writers still admit, and a `withheld = off` policy disables the guard. |

### 2026-12-12 · WS-02 · held in the protected arm, not closed

| Field | Value |
| --- | --- |
| Change under test | Protected delivery, opt-in |
| Core revision | `b9de6e9` (core integration head before the companion pins) |
| Bench revision | `f94c2a5` |
| Artifact digest | manifest `ad26abdb64a7578a36b1c7ec58e8b2beecf6d03cacca26709e0f9992ef3d23b4` |
| Failing count, old revision | 10 of 10 strict SDK native-error cases released |
| Passing count, replacement | 10 of 10 native-error cases held in the protected arm; raw control unchanged (10 of 10 released) |
| Remaining limits | `run_verified` is unchanged. A tool result longer than 4,096 characters is cut, so its status cannot be read and the answer is held. |

### 2026-12-12 · WS-03 · held in the protected arm, not closed

| Field | Value |
| --- | --- |
| Change under test | Protected delivery, opt-in |
| Core revision | `b9de6e9` (core integration head before the companion pins) |
| Bench revision | `f94c2a5` |
| Artifact digest | manifest `ad26abdb64a7578a36b1c7ec58e8b2beecf6d03cacca26709e0f9992ef3d23b4` |
| Failing count, old revision | 30 of 80 false strict SDK cases released (wrong ID, short ID, missing report) |
| Passing count, replacement | 30 of 30 wrong-ID, short-ID and missing-report cases held in the protected arm; raw control unchanged (30 released) |
| Remaining limits | `run_verified` is unchanged. Handoffs, streaming, hosted tools and undeclared write tools are not covered. |

### 2026-12-12 · WS-04 · held in the protected arm, not closed

| Field | Value |
| --- | --- |
| Change under test | Protected delivery, opt-in |
| Core revision | `b9de6e9` (core integration head before the companion pins) |
| Bench revision | `f94c2a5` |
| Artifact digest | manifest `ad26abdb64a7578a36b1c7ec58e8b2beecf6d03cacca26709e0f9992ef3d23b4` |
| Failing count, old revision | 10 of 10 report-mismatch cases released |
| Passing count, replacement | 10 of 10 report-mismatch cases held in the protected arm; raw control unchanged (10 of 10 released) |
| Remaining limits | `run_verified` is unchanged. The host must supply the authorized target. No downstream delivery log or durable idempotency. |

### 2026-12-13 · WS-01 to WS-04 · measured again after the pre-merge review

| Field | Value |
| --- | --- |
| Change under test | Pre-merge review fixes to the version check and to protected delivery |
| Core revision | `e11ef3a` (before the companion pins) |
| Bench revision | `37e5759` |
| Artifact digest | manifest `ee0b5501176dcdea40d66e21c74a3f8a0f62fa226db77b08a4bc1faf79894d8b` |
| Failing count, old revision | Not measured by this bench: the review's cases are regression tests in core, not bench workloads |
| Passing count, replacement | Same counts as the entries above: 70 of 70 version-only writes refused; 80 of 80 false protected cases held and 10 of 10 valid ones delivered; raw control unchanged (30 of 80 rejected) |
| Remaining limits | As above. The TypeScript client is not measured by the bench. |

### 2026-12-13 · WS-01 to WS-04 · measured at the integration head

| Field | Value |
| --- | --- |
| Change under test | The framework review work integrated; protocol 2 workloads unchanged |
| Core revision | `6812976` (local integration commit, not yet on public core `main`) |
| Bench revision | `acecb66` |
| Artifact digest | manifest `864b77c0339fc95fff193f572e4305047864bea959475f68d9bf003dcac75cd1` (rustc 1.100.1); `79c83c405cef3be7374bfac01d617a7b39ea816beff35a723face86e1a36a8b0` (rustc 1.95.0) |
| Failing count, old revision | As in the entries above |
| Passing count, replacement | Same counts in both runs: 70 of 70 version-only writes refused; 80 of 80 false protected cases held and 10 of 10 valid ones delivered; raw control unchanged (30 of 80 rejected) |
| Remaining limits | As above. WS-02 to WS-04 stay held in the protected arm, not closed. Local, macOS arm64, not the reference platform. |

### 2026-12-13 · F01 to F06 · support checks measured, not closed

| Field | Value |
| --- | --- |
| Change under test | Framework review fixes, through support profile `withsay-support/1` |
| Core revision | `6812976` (local integration commit) |
| Bench revision | `acecb66` |
| Artifact digest | support manifest `f53c65d0817abd7299fb352610db6d07af0e53defa11fbe28315a7de6b009f23`; debug binary `3e2e866d42a4c60d64a75d2476ff05401c34d6beab16bac11bf8d2ab4aed8f93` |
| Failing count, old revision | Not measured by this bench: the reproductions are tests in core |
| Passing count, replacement | F01 15 of 15, F02 6 of 6, F03 21 of 21, F04 72 of 72, F05 9 of 9, F06 15 of 15 |
| Remaining limits | Python only, scripted models, in-memory store. See [what the profile does not cover](SUPPORT-PROFILE.md#populations-exclusions-and-tolerances). Local, macOS arm64, not the reference platform. |
