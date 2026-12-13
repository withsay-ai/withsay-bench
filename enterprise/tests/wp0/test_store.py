import re
import sqlite3

import pytest

from wsbench.store import RunStore, ddl_section

RUN_TABLES = {"meta", "cases", "arm_runs", "deliveries", "snapshots", "labels", "routes", "episode_events", "schedule", "ops"}


def test_every_run_table_exists(run_store, tmp_path):
    assert set(re.findall(r"create table (\w+)", ddl_section("run"))) == RUN_TABLES
    db = sqlite3.connect(tmp_path / "run.sqlite")
    assert RUN_TABLES <= {r[0] for r in db.execute("select name from sqlite_master where type='table'")}
    assert db.execute("pragma journal_mode").fetchone()[0] == "wal"
    for table in RUN_TABLES:
        assert run_store.rows(table) == []


@pytest.mark.parametrize("section, tables", [("sor", {"orders", "payments", "audit"}), ("cache", {"cache"})])
def test_sqlite_sections_execute(section, tables):
    db = sqlite3.connect(":memory:")
    db.executescript(ddl_section(section))
    assert tables <= {r[0] for r in db.execute("select name from sqlite_master where type='table'")}


def test_index_section_and_unknown_section():
    assert "create table chunks(" in ddl_section("index") and "vector(8)" in ddl_section("index")
    assert "create table orders" not in ddl_section("index")
    with pytest.raises(ValueError, match="nope"):
        ddl_section("nope")


def test_put_rows_round_trip(run_store):
    key = {"case_id": "act-dev-000123", "arm": "B"}
    run_store.put("arm_runs", {**key, "decision": "released", "extra": {"b": 1, "a": "é"}})
    [row] = run_store.rows("arm_runs", **key)
    assert (row["rep"], row["model"], row["profile"]) == (0, "scripted", "")
    assert row["extra"] == '{"a":"é","b":1}' and row["error"] is None
    run_store.put("arm_runs", {**key, "decision": "held"})
    assert [r["decision"] for r in run_store.rows("arm_runs")] == ["held"]
    assert run_store.rows("arm_runs", error=None, decision="held")
    assert run_store.rows("arm_runs", arm="C_default") == []
    for n in (1, 2):
        run_store.put("deliveries", {**key, "text": str(n)})
    assert [(r["seq"], r["text"]) for r in run_store.rows("deliveries")] == [(1, "1"), (2, "2")]


def test_unknown_names_are_refused(run_store):
    for bad in (lambda: run_store.rows("nope"), lambda: run_store.put("meta; drop table ops", {"key": "k"}),
                lambda: run_store.rows("meta", **{"1=1 or key": "x"}), lambda: run_store.put("meta", {"kee": "k"})):  # fmt: skip
        with pytest.raises(ValueError):
            bad()


def test_meta_and_reopen(run_store, tmp_path):
    assert run_store.meta("label") is None
    run_store.meta("label", "development challenge")
    assert RunStore(tmp_path / "run.sqlite").meta("label") == "development challenge"
