import os
import shutil
import tempfile

import pytest

# R3: the whole session runs with a throwaway HOME, set before any test module is imported.
_HOME = tempfile.mkdtemp(prefix="wsb-home-")
os.environ["HOME"] = _HOME


def pytest_unconfigure(config):
    shutil.rmtree(_HOME, ignore_errors=True)


@pytest.fixture
def daemon(tmp_path):
    from wsbench.daemon import BenchDaemon

    with BenchDaemon(tmp_path) as d:
        yield d


@pytest.fixture
def run_store(tmp_path):
    from wsbench.store import RunStore

    return RunStore(tmp_path / "run.sqlite")


@pytest.fixture
def sim_clock():
    from wsbench.clock import SimClock

    return SimClock()
