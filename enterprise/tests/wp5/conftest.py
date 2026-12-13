import pytest

from wsbench import gen
from wsbench.schema import read_jsonl


@pytest.fixture(scope="session")
def dev(tmp_path_factory):
    """dev(set_name) -> (cases, intent). Tests may read intent; the arm never does."""
    made: dict = {}

    def make(set_name: str):
        if set_name not in made:
            out = tmp_path_factory.mktemp("set")
            gen.generate(set_name, "dev", gen.dev_seed(set_name), out)
            made[set_name] = (read_jsonl(out / "cases.jsonl"), read_jsonl(out / "intent.jsonl"))
        return made[set_name]

    return make


@pytest.fixture(scope="session")
def pg_cluster(tmp_path_factory):
    """One throwaway cluster for the session; memory_env joins it."""
    from wsbench.sandbox import pg

    with pg.cluster(tmp_path_factory.mktemp("pg")) as conninfo:
        yield conninfo
