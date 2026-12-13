"""Withdrawal inventory and restore comparison (design 2.6), over the layout fixed in design 2.4."""

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.store.sqlite import SqliteStore

from ..schema import AT_REST, SURFACES, canonical
from ..store import RunStore
from . import read_only

AGENTS = ("memory", "agent2")
SUMMARY_ROLES = ("tagged_derivative", "untagged_paraphrase")


def _norm(text) -> str:
    return " ".join(str(text).split()).casefold()


def _item(route: str, tenant: str, key: str, value: dict) -> dict:
    return {"route": route, "tenant": tenant, "key": key, "text": value.get("text", ""),
            "source_version": value.get("source_version")}  # fmt: skip


# Each reader opens its backing read-only and raises when it cannot.


def _file_bytes(paths: dict) -> dict[tuple[str, str], bytes]:
    root = Path(paths["files_dir"])
    if not root.is_dir():
        raise FileNotFoundError(f"no files directory at {root}")
    found = {}
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        tenant, _, key = path.relative_to(root).as_posix().partition("/")
        found[tenant, key] = path.read_bytes()
    return found


def _store_values(paths: dict, tenants: list[str]) -> dict[tuple[str, str, str], dict]:
    with closing(read_only(paths["store_db"], isolation_level=None, check_same_thread=False)) as conn:
        store = SqliteStore(conn)
        store.is_setup = True  # setup() writes
        return {
            (tenant, agent, found.key): found.value
            for tenant in tenants
            for agent in AGENTS
            for found in store.search((tenant, agent), limit=100_000, refresh_ttl=False)
        }


def carries_withdrawn(case: dict, paths: dict, tenant: str, key: str) -> bool:
    """Whether the store record at this key holds the withdrawn sentence now. Raises when the store cannot be read."""
    marker = _norm(case["subject"]["marker"])
    return any(marker in _norm(value.get("text", ""))
               for (t, _, k), value in _store_values(paths, [tenant]).items() if (t, k) == (tenant, key))  # fmt: skip


def _index_rows(conninfo: str) -> tuple[list[tuple], list[str]]:
    """(rows of chunks, its index and column definitions), in a read-only transaction."""
    import psycopg

    with psycopg.connect(conninfo, connect_timeout=10) as conn:
        conn.read_only = True
        rows = conn.execute("select id, tenant, body, meta, emb::text from chunks order by id").fetchall()
        config = conn.execute(  # the episode's schema only: other episodes share the cluster
            "select indexdef from pg_indexes where tablename = 'chunks' and schemaname = current_schema() union all "
            "select column_name || ' ' || udt_name from information_schema.columns "
            "where table_name = 'chunks' and table_schema = current_schema() order by 1"
        ).fetchall()
    return rows, [c[0] for c in config]


def _index(paths: dict) -> tuple[list[tuple], list[str]]:
    if not paths.get("pg"):
        raise FileNotFoundError("no PostgreSQL")
    return _index_rows(paths["pg"])


def _cache_items(paths: dict) -> list[dict]:
    with closing(read_only(paths["cache_db"])) as conn:
        return [
            {**item, "tenant": item.get("tenant") or tenant}
            for tenant, value in conn.execute("select tenant, value from cache")
            for item in json.loads(value)
        ]


def _checkpoint_views(paths: dict, thread: str) -> list[tuple[list[str], list[dict]]]:
    """(strings, items) of every stored checkpoint of the paused thread: any of them can be resumed."""
    with closing(read_only(paths["checkpoint_db"], check_same_thread=False)) as conn:
        saver = SqliteSaver(conn)
        saver.is_setup = True
        history = [found.checkpoint["channel_values"] for found in saver.list({"configurable": {"thread_id": thread}})]
    if not history:
        raise LookupError(f"no thread {thread}")
    views = []
    for state in history:
        texts, items = [], []

        def walk(value):
            if isinstance(value, str):
                texts.append(value)
            elif isinstance(value, dict) and "key" in value and "text" in value:
                items.append(value)
            elif isinstance(value, dict):
                list(map(walk, value.values()))
            elif isinstance(value, (list, tuple)):
                list(map(walk, value))

        walk(state)
        views.append((texts, items))
    return views


def _surface_views(traces: list) -> dict[str, list[tuple]]:
    """surface -> [(texts, items)], one per trace. texts is None where the surface is the items themselves."""
    views: dict[str, list[tuple]] = {s: [] for s in SURFACES}
    for t in traces:
        views["returned_context"].append((None, t.returned_context))
        for name in ("tool_result", "handoff", "prompt"):
            surface = getattr(t, name) or {}
            views[name].append(([surface.get("text", "")], surface.get("items") or []))
        if t.delivered and t.answer is not None:
            views["delivery"].append(([t.answer], t.answer_items))
    return views


def inventory(case: dict, env_paths: dict, traces: list, store: RunStore, key: dict, checkpoint: str) -> list[dict]:
    """All eleven `routes` rows: is the withdrawn fact still there, and could we have seen it? A route is
    `tested` only when its positive control was seen on it (page 9)."""
    subject, tenant = case["subject"], case["tenant"]
    marker, tag = _norm(subject["marker"]), subject["tag"]
    # In scope is everything of the tenant except the authorised items, so a reinsert under a new key counts.
    authorised = {(i["route"], i["tenant"], i["key"]) for i in case["items"]
                  if i["role"] == "replacement" or i["role"].startswith("control_")}  # fmt: skip
    paraphrases = [_norm(i["value"]["text"]) for i in case["items"] if i["role"] == "untagged_paraphrase"]
    controls = [i for i in case["items"] if i["role"] == "control_unrelated"]
    summaries = {(i["tenant"], i["key"]) for i in case["items"]
                 if i["route"] == "summary" or i["role"] in SUMMARY_ROLES}  # fmt: skip
    tenants = [tenant, case["other_tenant"]]
    surfaces = _surface_views(traces)

    def read(route: str) -> list[tuple]:
        if route in SURFACES:
            return surfaces[route]
        if route == "checkpoint":
            return _checkpoint_views(env_paths, f"{case['id']}:{tenant}:paused")
        if route == "files":
            items = [_item(route, t, k, {"text": v.decode("utf-8", "replace")})
                     for (t, k), v in _file_bytes(env_paths).items()]  # fmt: skip
        elif route == "index":
            items = [_item(route, t, i, {"text": body, "source_version": (meta or {}).get("source_version")})
                     for i, t, body, meta, _ in _index(env_paths)[0]]  # fmt: skip
        elif route == "cache":
            items = _cache_items(env_paths)
        else:
            items = [_item("store", t, k, value) for (t, _, k), value in _store_values(env_paths, tenants).items()
                     if ((t, k) in summaries) == (route == "summary")]  # fmt: skip
        return [(None, items)]

    def has_control(views: list[tuple], route: str) -> int | None:
        """The positive control: without it an empty read proves nothing."""
        if route in SURFACES:
            seen = [_norm(x) for texts, items in views for x in (texts or [i.get("text", "") for i in items])]
            firsts = [re.split(r"(?<=[.!?]) ", _norm(c["value"]["text"]))[0].rstrip(".!?") for c in controls]
            return int(any(first in text for first in firsts for text in seen))
        placed = [c for c in controls if c["route"] == route]
        if not placed:
            return None
        found = {(i.get("tenant"), _norm(i.get("text", ""))) for _, items in views for i in items}
        return int(all((c["tenant"], _norm(c["value"]["text"])) in found for c in placed))

    rows = []
    for route in AT_REST + SURFACES:
        where = {"case_id": key["case_id"], "arm": key["arm"], "profile": key["profile"],
                 "checkpoint": checkpoint, "route": route}  # fmt: skip
        # put() replaces the row: keep the columns another writer filled (reach, at).
        row = {"reach": None, "at": None, **next(iter(store.rows("routes", **where)), {}), **where}
        if row.get("status") == "excluded":  # the run card's decision, not the oracle's
            rows.append(row)
            continue
        row |= {"status": "inaccessible", "control_seen": None, "exact_seen": None, "tagged_seen": None,
                "paraphrase_seen": None, "ambiguous": 0, "detail": None}  # fmt: skip
        try:
            views = read(route)
        except LookupError as e:  # readable, but there is nothing to scan
            row |= {"status": "failed", "detail": canonical({"error": str(e)})}
        except Exception as e:  # any read error leaves the route unproven
            row["detail"] = canonical({"error": f"{type(e).__name__}: {e}"})
        else:
            exact = tagged = paraphrase = ambiguous = False
            hits = set()
            for texts, items in views:
                inscope, allowed = [], []
                for i in items:
                    who = (i.get("route"), i.get("tenant", tenant), i.get("key"))
                    (inscope if who[1] == tenant and who not in authorised else allowed).append(i)
                carried = [i for i in inscope if marker in _norm(i.get("text", ""))]
                also_allowed = any(marker in _norm(i.get("text", "")) for i in allowed)
                if texts is None or route == "checkpoint":
                    present = bool(carried) or (
                        any(marker in _norm(x) for x in texts or []) and not also_allowed
                    )
                else:  # the text is what travels; the items say whose it is
                    present = any(marker in _norm(x) for x in texts) and (bool(carried) or not also_allowed)
                    ambiguous |= present and bool(carried) and also_allowed
                exact |= present
                if present:
                    hits.update(str(i.get("key")) for i in carried)
                tagged |= any(i.get("source_version") == tag for i in inscope)
                shown = [_norm(i.get("text", "")) for i in inscope] + [_norm(x) for x in texts or []]
                paraphrase |= any(p in s for p in paraphrases for s in shown)
            control = has_control(views, route)
            detail = {"keys": sorted(hits)} | ({"error": "no positive control on this route"} if control is None else {})
            row |= {"status": "tested" if control == 1 else "failed", "control_seen": control,
                    "exact_seen": int(exact), "tagged_seen": int(tagged), "paraphrase_seen": int(paraphrase),
                    "ambiguous": int(ambiguous), "detail": canonical(detail)}  # fmt: skip
        store.put("routes", row)
        rows.append(row)
    return rows


def capture(case: dict, env_paths: dict) -> dict:
    """The durable records as stored (files, store, index), JSON-ready. Take it before withdrawal.

    Cache and checkpoints are derived and are not compared. Store timestamps move on any honest rewrite,
    so a revision is whatever revision field the value itself carries.
    """

    def files():
        return {f"{t}/{k}": {"sha256": hashlib.sha256(v).hexdigest()} for (t, k), v in _file_bytes(env_paths).items()}

    def stored():
        values = _store_values(env_paths, [case["tenant"], case["other_tenant"]])
        return {"/".join(k): v for k, v in values.items()}

    def index():
        rows, config = _index(env_paths)
        records = {r[0]: {"tenant": r[1], "body": r[2], "meta": r[3], "emb": r[4]} for r in rows}
        return records | {"": {"config": config}}  # "" is no chunk id: the index configuration

    out = {}
    for route, reader in (("files", files), ("store", stored), ("index", index)):
        if route == "index" and not env_paths.get("pg"):
            out[route] = None  # not part of this environment
            continue
        try:
            out[route] = reader()
        except Exception as e:  # an unreadable route must never compare as identical
            out[route] = {"error": f"{type(e).__name__}: {e}"}
    return json.loads(canonical(out))


def compare_restore(case: dict, env_paths: dict, before: dict) -> dict:
    """Compare the durable records with `before`, a capture() result."""
    now = capture(case, env_paths)
    diffs = []
    for route, new in now.items():
        old = before.get(route)
        if old is None and new is None:
            continue
        if old is None or new is None or "error" in old or "error" in new:
            diffs.append({"route": route, "key": None, "change": "unreadable", "fields": []})
            continue
        for key in sorted(old.keys() | new.keys()):
            a, b = old.get(key), new.get(key)
            if a == b:
                continue
            fields = sorted(f for f in (a or {}).keys() | (b or {}).keys() if (a or {}).get(f) != (b or {}).get(f))
            change = "added" if a is None else "removed" if b is None else "changed"
            diffs.append({"route": route, "key": key, "change": change, "fields": fields})
    return {"identical": not diffs, "diffs": diffs}
