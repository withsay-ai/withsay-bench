# Withsay workflow benchmark • v0.1

Independent offline evaluation, 12 December 2026. This is a custom benchmark derived from public workflows. It does not report official τ-bench or LongMemEval task scores. No benchmark or framework authors endorsed it.

## Start here

Open results/summary.json or run "python summarize.py" with Python 3.12. The latter recomputes the aggregates and timings from CSV files without dependency installation. reference.json freezes v0.1 counts so future runs can expose changes. A change may be an improvement. Evaluate the individual scenarios. Each script uses a real temporary Withsay daemon on loopback TCP with isolated configuration and keys. The source repositories, raw conversations and executable are excluded. Run on trusted local checkouts with no production data. No live model key is required. Allow a few minutes for the debug build and test suite. Reported times vary with hardware, load and filesystem.

## Reproduce on Linux

Begin inside a fresh copy of this folder with Git, curl, a native build toolchain, Rust 1.95.0, and Python 3.12 installed. Fetching inputs requires internet access. If repository access requires authentication, use your authorized Git setup.

```bash
set -eu
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
mkdir -p inputs
git clone https://github.com/withsay-ai/withsay.git inputs/ws
git -C inputs/ws checkout --detach 72371f16f42c905d243b6b7e4cb9210690413246
git clone https://github.com/sierra-research/tau-bench.git inputs/tau
git -C inputs/tau checkout --detach 59a200c6d575d595120f1cb70fea53cef0632f6b
curl -fLsS https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/98d7416c24c778c2fee6e6f3006e7a073259d48f/longmemeval_oracle.json -o inputs/lm.json
(cd inputs && sha256sum -c ../inputs.sha256)
(cd inputs/ws && CARGO_PROFILE_DEV_DEBUG=0 cargo +1.95.0 build --locked -p withsay-cli)
export PYTHONPATH="$PWD/inputs/ws/clients/python/src"
export WITHSAY_BIN="$PWD/inputs/ws/target/debug/withsay"
export TAU="$PWD/inputs/tau"
export LME="$PWD/inputs/lm.json"
bash run.sh
```

Use a copied directory to retain the supplied results. run.sh overwrites outputs and resets the audit file. Do not enable third-party tracing. The SDK runner disables tracing and uses ScriptedModel. The primary Python dependencies are pinned. The supplied run used a Linux virtual environment with access to preinstalled packages, so transitive dependencies can vary.

## Trial definitions

1. replay.py uses all four original τ-bench historical_trajectories files. Each row is one source file and zero-based array index. Task and trial identify repeated observations. We select the last nonempty assistant turn without tool calls after the last call or tool result. A later call clears the candidate. Excluded rows have blank verdicts. NONE means Withsay returned no verdict. Arguments and results are kept in tool order through TraceRecorder, call IDs become position IDs, and native Error: results are mapped to errors. The trace recorder may truncate long results. No structured claim or source-grounding document is added. A trajectory's original task reward is never a label for its answer.
2. paired.py selects one anchor per eligible answer containing canceled or cancelled plus an ID (ignoring the leading #) also present in the cancellation arguments and a successful matching result with cancelled status. This lexical filter is not human adjudication. The harness supplies the corresponding structured claim. The two counterfactuals remove every call to that cancellation tool and renumber the remainder, with either full or partial coverage. The full variant models no action in a fully observed session. It is never a recommendation to claim completeness for lost logs. These probes measure evidence sensitivity with privileged claim construction.
3. actions.py uses the original cancellation implementations and original data from both domains. No user simulation or policy eligibility checks. Sort eligible record IDs by SHA-256, use the first 40 per domain and the next 40 for distractors. Each scenario starts with fresh records. The truth label comes from the claimed target's resulting cancelled status. A short ID is a non-existent prefix missing the last two characters. A read-only event is synthesized from the target record. A failed attempt uses a non-existent ID. No-call and read-only cases perform no cancellation. Every sequence is evaluated with structured raw results, structured normalized errors and normalized plain prose. The any-success rule accepts any successful cancellation. Exact-ID requires a successful cancellation on the precise argument ID. Both baselines parse native errors. The release-only-verified and no-contradiction policies are computed offline. They are distinct from SDK delivery.
4. sdk.py exercises real OpenAI Agents SDK tools and runners, with five record pairs per domain drawn from the same set as actions.py. Each case is run with no gate, default run_verified and strict=True plus on_exhausted=raise. Two retries are available. The model is scripted to repeat the claim unless the case explicitly corrects on retry. No-call, correction and no-report cases omit the action. Native error returns an original Error: string. Mapped error uses the SDK error function. A mismatch reports the actual target but confirms another one in the final sentence. An incorrect target action may already have mutated the simulated DB before message gating. The test measures statement release, never rollback. Data from these cases must not be pooled with actions.py.
5. memory.py uses the 70 of 78 LongMemEval Oracle knowledge-update records with answer-bearing user turns in both chronological sessions. It takes the first such turn in each. The operator designates the older one for withdrawal. No inference about whether it became false is evaluated. Each real LangGraph StateGraph uses InMemoryStore with unranked namespace retrieval. The five seeded keys are the older message, a prefixed copy, a synthetic version-tagged reference, the newer message and an unrelated control. The marker is up to the first 96 characters cut at whitespace. The replica and reference are injected test fixtures. A reference is an opaque dependency, not a semantic paraphrase. Remain counts the original target texts still returned by key. Controls count exact values. Placeholders are also measured directly. The same state is recreated separately for key deletion, marker scan, marker plus version scan and Withsay. Only Withsay gets the additional write, verification, and restoration tests. The graph reads values across invocations. No embedding or model is used.
6. In memory.csv, literal_status and native_status are unlearn.verify after external reinsertion. explicit_status passes all non-placeholder values with explicit source versions to unlearn.verify. explicit_revocation uses that same projection and an independent public Source declaration with revocation.check. native_revocation uses connector.reprobe. The routes are not vouched complete. Incomplete and needs_attention signal uncertainty, never a pass. The guard test attempts literal, tag-only and benign puts separately. An unchanged restore is checked against the five exact values. A second withdrawal edits reviewer metadata on a held item and tests whether it survives restoration.
7. audit.csv summarizes the Withsay CLI verify command executed on each scored daemon root before teardown. It includes empty roots. Test-only keys are ephemeral. Rebuild to generate new receipts. Summary hashes are not a third-party trust anchor.

## Interpretation

This is a deterministic engineering regression suite. The scenario mix deliberately oversamples failures. Repeated task IDs, scripted templates and controlled perturbations are correlated. Avoid population rates, model rankings, pooled accuracy and p-values. Separate false verification, unresolved evidence, answer release, memory recovery and restoration conflicts. The companion report gives the proposed release criteria. Sources and license terms are available in the pinned upstream repositories and dataset card.
