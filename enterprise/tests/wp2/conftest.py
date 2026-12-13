from pathlib import Path

import pytest

from wsbench import gen, paths
from wsbench.schema import read_jsonl

MANIFEST = paths.BENCH / "cases" / "dev.manifest.json"


@pytest.fixture(scope="session")
def made(tmp_path_factory):
    """made(set_name, split="dev", seed=None) -> (dir, set.json, cases, intent), generated once per session."""
    cache: dict = {}

    def make(set_name: str, split: str = "dev", seed: str | None = None):
        seed = seed or gen.dev_seed(set_name)
        key = (set_name, split, seed)
        if key not in cache:
            out: Path = tmp_path_factory.mktemp("set")
            info = gen.generate(set_name, split, seed, out)
            cache[key] = (out, info, read_jsonl(out / "cases.jsonl"), read_jsonl(out / "intent.jsonl"))
        return cache[key]

    return make


@pytest.fixture(scope="session")
def pg_conninfo(tmp_path_factory):
    """One throwaway cluster for the whole session (initdb per test would cost disk and time)."""
    from wsbench.sandbox import pg

    with pg.cluster(tmp_path_factory.mktemp("pg")) as conninfo:
        yield conninfo
