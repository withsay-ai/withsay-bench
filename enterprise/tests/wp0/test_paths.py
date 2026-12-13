import os
from pathlib import Path

import pytest

from wsbench import paths
from wsbench.clock import SimClock, WallClock


def test_locations(monkeypatch, tmp_path):
    assert paths.BENCH == Path(__file__).parents[2] and paths.REPO == paths._repo()
    monkeypatch.delenv("BENCH_HOME", raising=False)
    assert paths.bench_home() == paths.BENCH
    monkeypatch.setenv("BENCH_HOME", str(tmp_path))
    assert paths.bench_home() == tmp_path and paths.cache() == tmp_path / ".cache"


@pytest.mark.parametrize("var, name", [("WITHSAY_BIN", "withsay-abd19c5"), ("WITHSAY_BIN_BASELINE", "withsay-wave0")])
def test_binary(monkeypatch, tmp_path, var, name):
    monkeypatch.setenv("BENCH_HOME", str(tmp_path))
    export = f"export {var}={tmp_path}/.bin/{name}"
    for value in (None, str(tmp_path / "absent")):
        if value is None:
            monkeypatch.delenv(var, raising=False)
        else:
            monkeypatch.setenv(var, value)
        with pytest.raises(SystemExit) as e:
            paths.binary(var)
        assert export in str(e.value)
    monkeypatch.setenv(var, __file__)
    assert paths.binary(var) == Path(__file__)


def test_new_run_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("BENCH_HOME", str(tmp_path))
    one, two = paths.new_run_dir(), paths.new_run_dir()
    assert one != two and one.parent == tmp_path / "out"
    given = paths.new_run_dir(tmp_path / "mine")
    assert given == paths.new_run_dir(tmp_path / "mine") == tmp_path / "mine"
    for d in (one, given):
        assert all(os.path.isdir(d / sub) for sub in ("work", "roots", "custody"))


def test_clocks(sim_clock):
    assert isinstance(sim_clock, SimClock) and sim_clock.now() == 1_800_000_000.0
    sim_clock.sleep(86_400)
    sim_clock.advance(0.5)
    assert sim_clock.now() == 1_800_086_400.5
    for move in (sim_clock.sleep, sim_clock.advance):
        with pytest.raises(ValueError):
            move(-1)
    wall = WallClock()
    before = wall.now()
    wall.sleep(0.01)
    assert wall.now() > before
