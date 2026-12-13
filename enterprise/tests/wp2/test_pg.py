import os
import tempfile
from pathlib import Path

import pytest

from wsbench.sandbox import pg


def test_cluster_is_private_and_removed(tmp_path, monkeypatch):
    monkeypatch.setattr(pg, "_active", None)
    if pg.initdb() is None:
        pytest.skip("initdb is not installed")
    import psycopg

    with pg.cluster(tmp_path) as conninfo:
        parts = psycopg.conninfo.conninfo_to_dict(conninfo)
        sock = Path(parts["host"])
        assert sock.parent == Path(tempfile.gettempdir()) and sock.name.startswith("wsbpg-")
        assert int(parts["port"]) != 5432
        assert len(os.fsencode(str(sock / f".s.PGSQL.{parts['port']}"))) < 104
        with psycopg.connect(conninfo) as conn:
            assert conn.execute("show listen_addresses").fetchone()[0] == ""
            conn.execute("create extension if not exists vector")
        with pg.cluster(tmp_path) as again:
            assert again == conninfo, "a cluster inside a cluster reuses it"
        assert sock.is_dir()
    assert not sock.exists() and pg._active is None


def test_without_initdb_there_is_no_cluster(tmp_path, monkeypatch):
    monkeypatch.setattr(pg, "initdb", lambda: None)
    monkeypatch.setattr(pg, "_active", None)
    with pg.cluster(tmp_path) as conninfo:
        assert conninfo is None
