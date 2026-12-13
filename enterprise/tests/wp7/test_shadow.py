import json

from wsbench.run import shadow
from wsbench.store import RunStore

WINDOW = "1800000000..1900000000"


def test_the_fixture_runs_and_the_sample_is_frozen_first(case_sets, tmp_path, capsys):
    export, run = case_sets["D-fixture"], tmp_path / "run"
    ids = tmp_path / "ids.txt"
    ids.write_text("".join((export / "ids.txt").read_text().splitlines(keepends=True)[:6]))
    before = {p: p.stat().st_mtime_ns for p in export.rglob("*")}

    assert shadow.run(export, ids, WINDOW, run, ("B", "C_strict")) == 0
    out = capsys.readouterr().out
    assert "insufficient evidence" in out and "synthetic fixture" in out and "2995" in out
    frozen, outcomes = run / "sample_frozen.json", run / "outcomes.jsonl"
    assert frozen.stat().st_mtime_ns <= outcomes.stat().st_mtime_ns
    lines = [json.loads(x) for x in outcomes.read_text().splitlines()]
    units = json.loads(frozen.read_text())["n_units"]
    assert len(lines) == units * 2 and [x["error"] for x in lines if x["error"]] == []
    assert all(r["error"] is None for r in RunStore(run / "run.sqlite").rows("arm_runs"))
    assert {p: p.stat().st_mtime_ns for p in export.rglob("*")} == before
    assert not [p for p in tmp_path.iterdir() if p.name not in ("run", "ids.txt")]

    assert shadow.run(export, export / "ids.txt", WINDOW, run, ("B",)) == 2  # no extension after an outcome
    assert json.loads(frozen.read_text())["n_units"] == units
    assert len(outcomes.read_text().splitlines()) == len(lines)
