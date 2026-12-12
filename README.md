# Withsay benchmarks

[Extraction evaluation](extract-eval/) contains the annotation format, agreement checks, project-level splits and a synthetic set. [Live stores](live-stores/) contains the local provider setup and result collection tools. The Rust evaluator stays with the [extractor](https://github.com/withsay-ai/withsay/tree/main/crates/withsay-extract) so it compiles against the exact implementation under test.

## Reproduce the offline checks

Use Python 3, Rust 1.95 or newer and the [full workspace](https://github.com/withsay-ai/withsay/blob/main/REPOSITORIES.md). Tests read the core implementation and documentation.

```sh
git clone --recurse-submodules https://github.com/withsay-ai/withsay.git
cd withsay
python3 -m unittest discover -s tools/extract-eval
python3 -m unittest discover -s tools/live-stores
cargo run --locked -p withsay-extract --example eval -- tools/extract-eval/seed/seed.jsonl --out target/seed-report.json
```

The seed report checks the evaluation software. It cannot establish accuracy on real agent messages. Keep live results separate from test doubles. For each published run, record the core and benchmark revisions (`git rev-parse HEAD` and `git -C tools rev-parse HEAD`), provider versions, dataset provenance, split seed, command, failures and limitations. Exclude credentials and private transcripts.
