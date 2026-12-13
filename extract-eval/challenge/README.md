# Challenge set

Every item here is authored by the developers; not independently labelled. A figure computed from it describes these items and is not a measured property of the extractor.

The items are invented messages from eight invented projects, one `<project>.jsonl` each, written by `build_challenge.py`. The second part of an item id names the case:

| Case | What the message does |
| --- | --- |
| `para` | Makes a claim in wording the rules may not expect. |
| `neg` | Negates a claim. |
| `cond` | States a claim as conditional or future. |
| `quot` | Quotes a failure, or repeats another speaker's claim. |
| `multi` | Claims several targets, or several actions at once. |

JSON lines have no header line and the format allows no extra field, so each item carries the sentence above in `origin`.

## Figures

Hold out whole projects, run the evaluator on the held-out side, then add the exclusions. Record the seed with any figure, and fix it before looking at a report. Run from `tools/`:

```sh
python3 extract-eval/split.py extract-eval/challenge/*.jsonl --seed 20261213 --out-dir OUT
(cd .. && cargo run --offline -p withsay-extract --example eval -- tools/OUT/heldout.jsonl --out tools/OUT/report.json)
python3 -m support.analysis OUT/heldout.jsonl --report OUT/report.json --out OUT/figures.json
```

To compare two extractor revisions, make a report with each over the same items and add `--compare OTHER.json --seed N`: the difference is per item, and the interval resamples whole projects. With this few projects the interval is coarse.

The evaluator counts one unit per sentence and claim type, so two targets in one sentence count once. Recall on these items is not recall on real messages: they were chosen to be hard.
