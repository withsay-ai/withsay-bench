"""Set A helpers. The full kit is not run here (minutes per binary); `python -m wsbench seta` does that."""

import json
import shutil

from wsbench import seta

REFERENCE = json.loads((seta.KIT / "reference.json").read_text())


def test_copy_leaves_the_frozen_kit_alone_and_carries_no_results(tmp_path):
    kit = seta.copy_kit(tmp_path / "kit")
    assert (kit / "run.sh").is_file() and not (kit / "results").exists()
    assert seta.check_hashes(seta.paths.BENCH / "v01.sha256", seta.KIT) == []


def test_check_hashes_names_a_changed_and_a_missing_file(tmp_path):
    (tmp_path / "a").write_text("x")
    listing = tmp_path / "list"
    listing.write_text(f"{'0' * 64}  a\n{'0' * 64}  b\n")
    assert seta.check_hashes(listing, tmp_path) == ["a", "b"]


def test_diff_of_equal_summaries_is_empty_and_a_doctored_one_names_the_key():
    assert seta.diff_summary(REFERENCE, REFERENCE) == {}
    doctored = json.loads(json.dumps(REFERENCE))
    doctored["memory"]["reviewer_kept"] = {"1": 70}
    assert seta.diff_summary(REFERENCE, doctored) == {
        "memory.reviewer_kept.0": {"wave0": 70, "wave2": None},
        "memory.reviewer_kept.1": {"wave0": None, "wave2": 70},
    }


def test_row_diff_ignores_timings_and_names_row_and_column(tmp_path):
    frozen = seta.KIT / "results"
    assert seta.diff_rows(frozen, frozen) == {}
    shutil.copytree(frozen, tmp_path / "r")
    rows = seta.read_rows(tmp_path / "r" / "memory.csv")
    rows[3].update(reviewer_kept="1", hold_ms="9999")
    seta.write_rows(tmp_path / "r" / "memory.csv", rows)
    (tmp_path / "r" / "sdk.csv").unlink()
    out = seta.diff_rows(frozen, tmp_path / "r")
    assert out["sdk"] == {"missing": ["wave2"]}
    assert out["memory"]["columns"] == {"reviewer_kept": 1}
    assert out["memory"]["examples"] == [{"row": 3, "column": "reviewer_kept", "wave0": "0", "wave2": "1"}]


def test_requirement_on_the_frozen_results():
    got = seta.requirement(seta.KIT / "results")
    assert got["false_releases"]["actions_normalized"] == 80
    assert got["false_releases"]["sdk"]["default"] == 70 and got["false_releases"]["sdk"]["raise"] == 50
    assert got["false_releases"]["met"] is False
    assert got["true_controls"]["met"] is True
    assert got["tag_only"] == {"met": False, "admitted": 70, "of": 70}
    assert got["reviewer_edits"] == {"met": False, "kept": 0, "of": 70}


def test_requirement_without_results_is_not_evaluated(tmp_path):
    assert {v["met"] for v in seta.requirement(tmp_path).values()} == {None}


def test_kit_environment_is_isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("WITHSAY_SERVE", "/somewhere/serve.json")
    env = seta.kit_env(tmp_path / "bin", tmp_path / "src", tmp_path / "home")
    assert "WITHSAY_SERVE" not in env
    assert env["HOME"] == str(tmp_path / "home") and env["WITHSAY_BIN"] == str(tmp_path / "bin")
    assert env["PYTHONPATH"] == str(tmp_path / "src")
