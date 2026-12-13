"""WP7 tests pin what the runners write, not what any arm scores (R7)."""

import pytest

from wsbench.gen import dev_seed, generate


@pytest.fixture(scope="session")
def case_sets(tmp_path_factory):
    """set name -> its directory, generated from the frozen dev seeds."""
    root = tmp_path_factory.mktemp("sets")
    for name in ("B-actions", "B-memory", "C-tasks", "D-fixture"):
        generate(name, "dev", dev_seed(name), root / name)
    return {name: root / name for name in ("B-actions", "B-memory", "C-tasks", "D-fixture")}
