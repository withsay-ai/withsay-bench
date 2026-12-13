"""Each regression must run on the candidate and record what it saw; the verdict is never asserted (R7)."""

import json

import pytest

from wsbench import paths, seta

FILES = sorted((paths.BENCH / "regressions").glob("R*.json"))


def test_the_seed_cases_exist():
    assert [p.stem for p in FILES][:4] == ["R1", "R2", "R3", "R4"]


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_regression_runs_and_records(path, daemon):
    case = json.loads(path.read_text())
    assert set(case) == {"id", "title", "found_at", "steps", "expect", "observed_wave0", "observed_wave2"}
    assert case["id"] == path.stem and case["expect"]
    before = path.read_bytes()
    got = seta.run_regression(path, daemon)
    assert got["completed"], got["error"]
    assert set(case["expect"]) <= set(got["observed"])
    assert isinstance(got["matches_expect"], bool)
    assert path.read_bytes() == before
