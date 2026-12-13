"""The run database, and the reader for ddl.sql."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .schema import canonical

DDL = Path(__file__).with_name("ddl.sql")


def ddl_section(name: str) -> str:
    """The SQL between `-- section <name>` and the next marker."""
    parts = re.split(r"^-- section (\w+)\n", DDL.read_text("utf-8"), flags=re.M)
    sections = dict(zip(parts[1::2], parts[2::2]))
    if name not in sections:
        raise ValueError(f"ddl.sql has no section {name!r}")
    return sections[name]


class RunStore:
    def __init__(self, path: Path) -> None:
        # One connection, autocommit; LangGraph and the agents SDK call in from worker threads.
        self.db = sqlite3.connect(path, isolation_level=None, timeout=30, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("pragma journal_mode=wal")
        self.db.executescript(ddl_section("run").replace("create table ", "create table if not exists "))
        tables = self.db.execute("select name from sqlite_master where type='table'").fetchall()
        self._columns = {t[0]: {c[1] for c in self.db.execute(f"pragma table_info({t[0]})")} for t in tables}

    def _check(self, table: str, names: Mapping[str, Any]) -> None:
        # Table and column names go into the SQL text, so only known ones pass.
        if table not in self._columns:
            raise ValueError(f"no table {table!r}")
        if unknown := set(names) - self._columns[table]:
            raise ValueError(f"table {table} has no column {sorted(unknown)[0]!r}")

    def put(self, table: str, row: Mapping[str, Any]) -> None:
        """Insert or replace the whole row; dict and list values are stored as canonical JSON."""
        self._check(table, row)
        values = [canonical(v) if isinstance(v, (dict, list, tuple)) else v for v in row.values()]
        marks = ",".join("?" * len(values))
        self.db.execute(f"insert or replace into {table}({','.join(row)}) values ({marks})", values)

    def rows(self, table: str, **where: Any) -> list[dict[str, Any]]:
        """Matching rows in insertion order, as stored: JSON columns come back as strings."""
        self._check(table, where)
        clause = " and ".join(f"{k} is ?" for k in where)
        sql = f"select * from {table}" + (f" where {clause}" if clause else "") + " order by rowid"
        return [dict(r) for r in self.db.execute(sql, list(where.values()))]

    def meta(self, key: str, value: str | None = None) -> str | None:
        """Read `key`, setting it first when a value is given."""
        if value is not None:
            self.put("meta", {"key": key, "value": value})
        found = self.rows("meta", key=key)
        return found[0]["value"] if found else None
