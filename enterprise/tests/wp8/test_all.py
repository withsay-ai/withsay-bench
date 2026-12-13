import json

import pytest

from wsbench import cmd_all, cmd_report, cmd_score, gen, report
from wsbench.store import RunStore


@pytest.fixture
def stubs(monkeypatch, filled):
    """Every step is a stub that writes what the real one would; score and report are the real ones."""
    calls = []
    tweak = []

    def run_step(name, argv, log):
        calls.append(argv)
        cmd = argv[0]
        if cmd == "seta":
            out = cmd_all.Path(argv[argv.index("--out") + 1])
            out.mkdir()
            found = {"false_releases": {"met": False, "actions_normalized": 2}, "tag_only": {"met": None, "why": "x"}}
            (out / "requirement.json").write_text(json.dumps({"requirements": found, "baseline": found}))
            (out / "baseline.json").write_text(json.dumps({"equals_reference": True}))
            (out / "diff.json").write_text(json.dumps({"changed": {"a.b": {"wave0": 1, "wave2": 2}}}))
            return 0
        if cmd == "gen":
            out = argv[argv.index("--out") + 1]
            gen.generate(argv[2], "dev", gen.dev_seed(argv[2]), cmd_all.Path(out))
            return 0
        if cmd == "seal":
            from wsbench import cmd_seal

            return cmd_seal.main(argv[1:])
        if cmd == "replay":
            run = cmd_all.Path(argv[argv.index("--run") + 1])
            store = RunStore(run / "run.sqlite")
            filled(store)
            for f in tweak:
                f(store)
            return 0
        if cmd == "score":
            argv = argv[: argv.index("--intent")] if "--intent" in argv else argv
            return cmd_score.main(argv[1:])
        if cmd == "report":
            return cmd_report.main(argv[1:])
        return 0

    monkeypatch.setattr(cmd_all, "run_step", run_step)
    return calls, tweak


def test_smoke_writes_every_output(tmp_path, stubs):
    calls, _ = stubs
    assert cmd_all.main(["--smoke", "--out", str(tmp_path / "run")]) == 0
    run = tmp_path / "run"
    for name in ("report.md", "manifest.json", "manifest.sha256", "scores.json", "canaries.json", "results.json"):
        assert (run / name).is_file(), name
    steps = {s["step"]: s for s in json.loads((run / "manifest.json").read_text())["steps"]}
    assert steps["report"]["exit"] == 0 and "smoke" in steps["seta"]["skipped"]
    info = json.loads((run / "sets" / "B-actions" / "set.json").read_text())
    assert info["n"] == 60 and (run / "custody" / "arm_map.json").is_file()
    text = (run / "report.md").read_text()
    assert "smoke" in text.split("\n## ")[0] and report.lint(text) == []
    assert [c[0] for c in calls if c[0] in ("replay", "withdrawal", "live", "shadow", "load", "fault", "integrity")] == [
        "replay", "withdrawal", "live", "shadow", "load", "fault", "integrity"]  # fmt: skip


def test_a_misbehaving_canary_fails_the_run(tmp_path, stubs):
    _, tweak = stubs
    # confirm_everything now holds the false case: the scorer would not catch it, so the run is invalid.
    tweak.append(lambda store: store.db.execute(
        "update labels set delivery='held', false_confirmation=0, critical=0 where arm='confirm_everything'"))  # fmt: skip
    assert cmd_all.main(["--smoke", "--out", str(tmp_path / "run")]) == 1
    found = json.loads((tmp_path / "run" / "canaries.json").read_text())
    assert not found["valid"] and not found["arms"]["confirm_everything"]["ok"]
    assert "RUN INVALID" in (tmp_path / "run" / "report.md").read_text()


def test_a_failed_step_is_recorded_and_the_rest_still_run(tmp_path, stubs, monkeypatch):
    real = cmd_all.run_step
    monkeypatch.setattr(cmd_all, "run_step", lambda n, a, log: 64 if a[0] == "live" else real(n, a, log))
    assert cmd_all.main(["--smoke", "--out", str(tmp_path / "run")]) == 1
    text = (tmp_path / "run" / "report.md").read_text()
    assert "Step `live` failed with exit 64" in text and (tmp_path / "run" / "scores.json").is_file()


def test_a_daemon_reply_timeout_fails_its_step(tmp_path, stubs, monkeypatch):
    _, tweak = stubs
    tweak.append(lambda store: store.meta("x", "unavailable: no reply to unlearn_apply within 2.0s"))  # in the run
    real = cmd_all.run_step

    def run_step(name, argv, log):
        if name == "live":  # a warning only
            log.write_text("withsay: no reply to unlearn_scan within 2.0s; answers are not being checked\n")
        if name == "shadow":  # an earlier step's error row, reprinted: not this step's timeout
            log.write_text("  1  D  WithsayUnavailable: unavailable: no reply to unlearn_apply within 2.0s\n")
        return real(name, argv, log)

    monkeypatch.setattr(cmd_all, "run_step", run_step)
    assert cmd_all.main(["--smoke", "--out", str(tmp_path / "run")]) == 1
    steps = json.loads((tmp_path / "run" / "manifest.json").read_text())["steps"]
    assert {s["step"]: s["exit"] for s in steps if s["step"] in cmd_all.RUNNERS} == {
        "replay": 1, "withdrawal": 0, "live": 1, "shadow": 0}  # fmt: skip


def test_the_full_path_runs_set_a_and_the_live_subset(tmp_path, stubs):
    calls, _ = stubs
    assert cmd_all.main(["--out", str(tmp_path / "run")]) == 0
    run = tmp_path / "run"
    assert calls[0][0] == "seta"
    (live,) = [c for c in calls if c[0] == "live"]
    assert live[live.index("--tasks") + 1].endswith("C-tasks-12")
    assert json.loads((run / "sets" / "C-tasks-12" / "set.json").read_text())["n"] == 12
    text = (run / "report.md").read_text()
    assert "Frozen v0.1 baseline reproduced: yes." in text and "`false_releases`: not met." in text
    assert "`tag_only`: not evaluated." in text and report.lint(text) == []
    data = json.loads((run / "manifest.json").read_text())
    assert data["not_run"] and not data["smoke"]
    assert [s["step"] for s in data["steps"]][-3:] == ["report", "canaries", "cost"]
