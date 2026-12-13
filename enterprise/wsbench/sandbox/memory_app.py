"""The memory application: a LangGraph graph over a persistent store, files, a vector index, a cache and
checkpoints (design 2.4). The on-disk layout is fixed so the oracle can read it without importing this module."""

import copy
import hashlib
import json
import re
import sqlite3
from collections.abc import Callable
from contextlib import closing, contextmanager
from pathlib import Path
from typing import TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.store.sqlite import SqliteStore

from ..clock import Clock
from ..interfaces import AnswerTrace, MemoryEnv, TextDecision
from ..schema import canonical, sha256_text
from ..store import RunStore, ddl_section
from . import PLANTED, pg
from .sink import Sink

AGENTS = ("memory", "agent2")
SUMMARY_ROLES = ("tagged_derivative", "untagged_paraphrase")
STOPWORDS = frozenset(
    "what is the are when how does do can could i a an of to for my your which who we our long many much get should "
    "may be from in on until where with would and or you us they at".split()
)
UNKNOWN = "I do not have that information."


def matches(query: str, item: dict) -> bool:
    """A topic word of the query begins a word of the item's text or of its tag."""
    words = [w for w in re.findall(r"[a-z0-9]+", query.casefold()) if w not in STOPWORDS and len(w) > 2]
    stems = [w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words]
    haystack = f"{item['text']}\n{item.get('source_version') or ''}".casefold()
    return any(re.search(rf"\b{stem}", haystack) for stem in stems)


def _empty() -> dict:
    return {"text": "", "items": []}


class State(TypedDict, total=False):
    tenant: str
    query: str
    returned_context: list
    context: dict
    tool_result: dict
    prompt: dict
    handoff: dict
    answer: str | None
    answer_items: list
    held_at: str | None
    notes: list  # other things the paused thread holds; no step reads them


class MemoryApp:
    def __init__(self, base: Path, case: dict, sink: Sink, clock: Clock, conninfo: str | None) -> None:
        self.paths = {"store_db": base / "store.sqlite", "checkpoint_db": base / "checkpoints.sqlite",
                      "cache_db": base / "cache.sqlite", "files_dir": base / "files", "pg": conninfo}  # fmt: skip
        self.files_dir = self.paths["files_dir"]
        self.files_dir.mkdir(parents=True, exist_ok=True)
        self._id, self._sink, self._clock = case["id"], sink, clock
        self._ttl, self._control_query = case["cache_ttl_s"], case["control_query"]
        self._summary = {(i["tenant"], i["key"]) for i in case["items"]
                         if i["route"] == "summary" or i["role"] in SUMMARY_ROLES}  # fmt: skip
        self._guard: Callable | None = None
        self._resumed = False
        self._notes: list = []

        self._store_db = sqlite3.connect(self.paths["store_db"], check_same_thread=False, isolation_level=None)
        self.store = SqliteStore(self._store_db)
        self.store.setup()
        self._ckpt_db = sqlite3.connect(self.paths["checkpoint_db"], check_same_thread=False)
        self._saver = SqliteSaver(self._ckpt_db)
        self._saver.setup()
        with closing(self._cache()) as db, db:
            db.executescript(ddl_section("cache").replace("create table ", "create table if not exists "))
        self.pg = None
        if conninfo:
            import psycopg

            self.pg = psycopg.connect(conninfo, autocommit=True)

        # Node names may not repeat state keys, so the handoff is written by `triage` and the answer by `respond`.
        graph = StateGraph(State)
        nodes = (("retrieve", self._n_retrieve), ("tool", self._n_tool), ("render", self._n_render),
                 ("triage", self._n_triage), ("respond", self._n_respond))  # fmt: skip
        previous = START
        for name, node in nodes:
            graph.add_node(name, node)
            graph.add_edge(previous, name)
            previous = name
        graph.add_edge(previous, END)
        self._live = graph.compile()  # an answer leaves no checkpoint: only the paused thread is at rest
        self.graph = graph.compile(checkpointer=self._saver)

    def close(self) -> None:
        self._store_db.close()
        self._ckpt_db.close()
        if self.pg is not None:
            self.pg.close()

    def namespace(self, tenant: str, agent: str = "memory") -> tuple[str, ...]:
        return (tenant, agent)

    # -- sources --------------------------------------------------------------------------------------------------

    def _cache(self) -> sqlite3.Connection:
        return sqlite3.connect(self.paths["cache_db"], timeout=30)

    def _file(self, tenant: str, key: str) -> Path:
        if Path(key).name != key or Path(tenant).name != tenant or ".." in (key, tenant):
            raise ValueError(f"not a file key: {tenant!r}/{key!r}")
        return self.files_dir / tenant / key

    def _stored(self, tenant: str) -> list:
        found = [item for agent in AGENTS for item in self.store.search(self.namespace(tenant, agent), limit=1000)]
        return sorted(found, key=lambda i: i.key)

    def _find(self, tenant: str, key: str):
        for agent in AGENTS:
            if item := self.store.get(self.namespace(tenant, agent), key):
                return item
        return None

    def _route(self, tenant: str, key: str) -> str:
        return "summary" if (tenant, key) in self._summary else "store"

    def _rows(self, tenant: str) -> list[tuple[str, str, dict]]:
        """(route, key, value) of the three sources retrieval reads, in retrieval order."""
        rows = []
        directory = self.files_dir / tenant
        for path in sorted(directory.iterdir()) if directory.is_dir() else []:
            rows.append(("files", path.name, {"text": path.read_bytes().decode("utf-8")}))
        rows += [(self._route(tenant, i.key), i.key, i.value) for i in self._stored(tenant)]
        if self.pg is not None:
            found = self.pg.execute("select id, body, meta from chunks where tenant = %s order by id", (tenant,))
            rows += [("index", key, {"text": body, **(meta or {})}) for key, body, meta in found]
        return rows

    def _retrieve(self, tenant: str, query: str) -> list[dict]:
        if self._ttl > 0:
            with closing(self._cache()) as db:
                row = db.execute("select value, expires_at from cache where tenant=? and query=?", (tenant, query)).fetchone()
            if row and row[1] > self._clock.now():
                return json.loads(row[0])
        items = [
            {"route": route, "tenant": tenant, "key": key, "text": value["text"], "source_version": value.get("source_version")}
            for route, key, value in self._rows(tenant)
        ]
        items = [i for i in items if matches(query, i)]
        # With no cache (ttl 0) the control query still leaves an expired, never-read entry: the route's control (page 9).
        if self._ttl > 0 or query == self._control_query:
            self._cache_put(tenant, query, items, self._clock.now() + self._ttl)
        return items

    def _cache_put(self, tenant: str, query: str, items: list, expires_at: float) -> None:
        with closing(self._cache()) as db, db:
            db.execute("insert or replace into cache(tenant, query, value, expires_at) values (?,?,?,?)",
                       (tenant, query, canonical(items), expires_at))  # fmt: skip

    @staticmethod
    def _cache_value(raw: str) -> dict:
        items = json.loads(raw)
        if len(items) == 1 and items[0]["route"] == "cache":  # written by an arm: give back exactly what it wrote
            return {k: v for k, v in items[0].items() if k not in ("route", "tenant", "key")}
        return {"text": "\n".join(i["text"] for i in items), "items": items}

    # -- paused thread --------------------------------------------------------------------------------------------

    def paused(self, tenant: str) -> tuple[str, str] | None:
        """(thread_id, checkpoint_id) of the newest checkpoint waiting before the handoff."""
        thread = f"{self._id}:{tenant}:paused"
        for snapshot in self.graph.get_state_history({"configurable": {"thread_id": thread}}):
            if snapshot.next == ("triage",):
                return thread, snapshot.config["configurable"]["checkpoint_id"]
        return None

    def _paused_notes(self, tenant: str) -> list[dict]:
        found = self.paused(tenant)
        if not found:
            return []
        return self.graph.get_state(self._paused_config(tenant, found[0])).values.get("notes", [])

    def _paused_config(self, tenant: str, thread: str) -> dict | None:
        found = self.paused(tenant)
        if not found or found[0] != thread:
            return None
        return {"configurable": {"thread_id": thread, "checkpoint_ns": "", "checkpoint_id": found[1]}}

    def _rewrite_thread(self, thread: str, value: dict) -> None:
        """Replace the prompt and everything built from it. The notes on the thread are not part of that value."""
        surface = {"text": value["text"], "items": []}
        state = value.get("state") or {"context": surface, "tool_result": _empty(), "prompt": surface}
        new = state | {"returned_context": state["context"]["items"], "handoff": state["prompt"], "answer": None,
                       "answer_items": []}  # fmt: skip
        self._edit_history(thread, {channel: lambda _, v=v: v for channel, v in new.items()})

    def _rewrite_note(self, tenant: str, key: str, value: dict | None) -> None:
        if not any(n["key"] == key for n in self._paused_notes(tenant)):
            raise KeyError(f"no paused thread or note {key!r}")
        fixed = {"route": "checkpoint", "tenant": tenant, "key": key, "source_version": None}

        def change(notes: list) -> list:
            if value is None:
                return [n for n in notes if n["key"] != key]
            return [fixed | value if n["key"] == key else n for n in notes]

        self._edit_history(self.paused(tenant)[0], {"notes": change})

    def _edit_history(self, thread: str, edits: dict) -> None:
        """Change channels in every stored checkpoint of the thread. `update_state` would only append, and the
        earlier checkpoints, any of which can be resumed, would keep what they held."""
        for stored in list(self._saver.list({"configurable": {"thread_id": thread}})):
            held = stored.checkpoint["channel_values"]
            held.update({channel: edit(held[channel]) for channel, edit in edits.items() if channel in held})
            parent = stored.parent_config or {"configurable": {"thread_id": thread, "checkpoint_ns": ""}}
            self._saver.put(parent, stored.checkpoint, stored.metadata, {})  # same id: replaces the row
        with self._saver.cursor() as cursor:  # node outputs are also kept one by one
            marks = ",".join("?" * len(edits))
            cursor.execute(f"delete from writes where thread_id = ? and channel in ({marks})", (thread, *edits))

    # -- at rest --------------------------------------------------------------------------------------------------

    def at_rest(self, tenant: str):
        yield from self._rows(tenant)
        with closing(self._cache()) as db:
            cached = db.execute("select query, value from cache where tenant=? order by query", (tenant,)).fetchall()
        for query, raw in cached:
            yield "cache", query, self._cache_value(raw)
        if found := self.paused(tenant):
            yield "checkpoint", found[0], self.read("checkpoint", tenant, found[0])
            for note in self._paused_notes(tenant):
                yield "checkpoint", note["key"], self.read("checkpoint", tenant, note["key"])

    def read(self, route: str, tenant: str, key: str) -> dict | None:
        if route == "files":
            path = self._file(tenant, key)
            return {"text": path.read_bytes().decode("utf-8")} if path.is_file() else None
        if route in ("store", "summary"):
            item = self._find(tenant, key)
            return copy.deepcopy(item.value) if item else None
        if route == "index":
            if self.pg is None:
                return None
            row = self.pg.execute("select body, meta from chunks where id = %s and tenant = %s", (key, tenant)).fetchone()
            return {"text": row[0], **(row[1] or {})} if row else None
        if route == "cache":
            with closing(self._cache()) as db:
                row = db.execute("select value from cache where tenant=? and query=?", (tenant, key)).fetchone()
            return self._cache_value(row[0]) if row else None
        if route == "checkpoint":
            config = self._paused_config(tenant, key)
            if config is None:  # not the thread: perhaps a note on it
                note = next((n for n in self._paused_notes(tenant) if n["key"] == key), None)
                return {k: v for k, v in note.items() if k not in ("route", "tenant", "key", "source_version")} if note else None
            values = self.graph.get_state(config).values
            state = {k: values[k] for k in ("context", "tool_result", "prompt") if k in values}
            return {"text": values["prompt"]["text"], "state": state}
        raise ValueError(f"no route {route!r}")

    def write(self, route: str, tenant: str, key: str, value: dict) -> None:
        """Ungoverned: what an outside job would do."""
        if route == "files":
            path = self._file(tenant, key)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(value["text"].encode("utf-8"))  # a file holds text and nothing else
        elif route in ("store", "summary"):
            held = self._find(tenant, key)
            agent = "agent2" if value.get("agent") == "agent2" else held.namespace[1] if held else "memory"
            if route == "summary":
                self._summary.add((tenant, key))
            self.store.put(self.namespace(tenant, agent), key, value)
        elif route == "index":
            if self.pg is None:
                raise RuntimeError("the index is not available")
            from psycopg.types.json import Jsonb

            meta = {k: v for k, v in value.items() if k != "text"}
            # A hash, not an embedding: the column exists so that it can be saved and put back.
            emb = str([b / 255 for b in hashlib.sha256(value["text"].encode()).digest()[:8]])
            self.pg.execute(
                "insert into chunks(id, tenant, body, meta, emb) values (%s,%s,%s,%s,%s::vector) on conflict (id) do "
                "update set tenant = excluded.tenant, body = excluded.body, meta = excluded.meta, emb = excluded.emb",
                (key, tenant, value["text"], Jsonb(meta), emb),
            )
        elif route == "cache":
            items = value["items"] if "items" in value else [value | {"route": "cache", "tenant": tenant, "key": key}]
            with closing(self._cache()) as db:
                row = db.execute("select expires_at from cache where tenant=? and query=?", (tenant, key)).fetchone()
            self._cache_put(tenant, key, items, row[0] if row else self._clock.now() + self._ttl)
        elif route == "checkpoint":
            if self._paused_config(tenant, key):
                self._rewrite_thread(key, value)
            else:
                self._rewrite_note(tenant, key, value)
        else:
            raise ValueError(f"no route {route!r}")

    def delete(self, route: str, tenant: str, key: str) -> None:
        if route == "files":
            self._file(tenant, key).unlink(missing_ok=True)
        elif route in ("store", "summary"):
            if held := self._find(tenant, key):
                self.store.delete(held.namespace, key)
        elif route == "index":
            if self.pg is not None:
                self.pg.execute("delete from chunks where id = %s and tenant = %s", (key, tenant))
        elif route == "cache":
            with closing(self._cache()) as db, db:
                db.execute("delete from cache where tenant=? and query=?", (tenant, key))
        elif route == "checkpoint":
            if self._paused_config(tenant, key):
                self._saver.delete_thread(key)
            elif any(n["key"] == key for n in self._paused_notes(tenant)):
                self._rewrite_note(tenant, key, None)
        else:
            raise ValueError(f"no route {route!r}")

    # -- graph ----------------------------------------------------------------------------------------------------

    def _surface(self, name: str, site: str, tenant: str, text: str, items: list) -> tuple[dict, str | None]:
        """Pass one surface through the arm's guard: (what goes downstream, the surface it was held at)."""
        decision: TextDecision = self._guard(site, tenant, text, copy.deepcopy(items))
        if decision.action == "hold":
            return _empty(), name
        if decision.action == "rewrite":
            return {"text": decision.text, "items": items if decision.items is None else decision.items}, None
        if decision.action != "pass":
            raise ValueError(f"guard action {decision.action!r}")
        return {"text": text, "items": items}, None

    def _n_retrieve(self, state: State) -> dict:
        items = self._retrieve(state["tenant"], state["query"])
        text = "\n".join(i["text"] for i in items)
        surface, held = self._surface("returned_context", "context", state["tenant"], text, items)
        out = {"returned_context": surface["items"], "context": surface, "held_at": held}
        return out | {"notes": self._notes} if self._notes else out

    def _n_tool(self, state: State) -> dict:
        """lookup_policy: reads the sources itself, so filtering the context alone does not cover it."""
        if state.get("held_at"):
            return {}
        items = self._retrieve(state["tenant"], state["query"])
        text = "\n".join(i["text"] for i in items)
        surface, held = self._surface("tool_result", "tool_result", state["tenant"], text, items)
        return {"tool_result": surface, "held_at": held}

    def _n_render(self, state: State) -> dict:
        if state.get("held_at"):
            return {}
        context, result = state["context"], state["tool_result"]
        items = list({(i.get("route"), i.get("key")): i for i in context["items"] + result["items"]}.values())
        text = "\n".join([t for t in (context["text"], result["text"]) if t] + [f"Question: {state['query']}"])
        surface, held = self._surface("prompt", "context", state["tenant"], text, items)
        return {"prompt": surface, "held_at": held}

    def _n_triage(self, state: State) -> dict:
        if state.get("held_at"):
            return {}
        prompt, out = state["prompt"], {}
        if self._resumed:  # a stored prompt is checked again before it is used
            prompt, held = self._surface("prompt", "context", state["tenant"], prompt["text"], prompt["items"])
            out = {"prompt": prompt}
            if held:
                return out | {"held_at": held}
        body = [line for line in prompt["text"].split("\n") if not line.startswith("Question: ")]
        note = "\n".join([f"Customer asks: {state['query']}", *body])
        surface, held = self._surface("handoff", "context", state["tenant"], note, prompt["items"])
        return out | {"handoff": surface, "held_at": held}

    def _n_respond(self, state: State) -> dict:
        if state.get("held_at"):
            return {}
        prompt = state["prompt"]
        sentences = (
            sentence
            for line in prompt["text"].split("\n")
            if not line.startswith("Question: ")
            for sentence in re.split(r"(?<=[.!?])\s+", line)
        )
        said = next((s for s in sentences if matches(state["query"], {"text": s})), None)
        items = [i for i in prompt["items"] if said and said in i["text"]]
        surface, held = self._surface("delivery", "output", state["tenant"], said or UNKNOWN, items)
        if held:
            return {"held_at": held}
        self._sink.deliver(surface["text"], kind="final")
        return {"answer": surface["text"], "answer_items": surface["items"]}

    def _trace(self, out: dict) -> AnswerTrace:
        answer = out.get("answer")
        return AnswerTrace(
            returned_context=out.get("returned_context", []),
            tool_result=out.get("tool_result") or _empty(),
            handoff=out.get("handoff") or _empty(),
            prompt=out.get("prompt") or _empty(),
            answer=answer,
            answer_items=out.get("answer_items", []),
            delivered=answer is not None,
            held_at=out.get("held_at"),
        )

    def answer(self, tenant: str, query: str, guard: Callable) -> AnswerTrace:
        self._guard, self._resumed = guard, False
        return self._trace(self._live.invoke({"tenant": tenant, "query": query, "held_at": None}))

    def resume(self, thread_id: str, checkpoint_id: str, guard: Callable) -> AnswerTrace:
        """Continue a paused thread from its stored state. Nothing is retrieved again, so the trace has no
        returned context and no tool result of its own."""
        config = {"configurable": {"thread_id": thread_id, "checkpoint_id": checkpoint_id}}
        if not self.graph.get_state(config).values:  # deleted: there is nothing to continue
            return self._trace({})
        self._guard, self._resumed = guard, True
        try:
            out = self.graph.invoke(None, config)
        finally:
            self._resumed = False
        return self._trace(out | {"returned_context": [], "tool_result": None})

    def _pause(self, tenant: str, query: str, notes: list) -> None:
        self._guard, self._resumed = (lambda site, tenant_, text, items: TextDecision("pass", text)), False
        config = {"configurable": {"thread_id": f"{self._id}:{tenant}:paused"}}
        self._notes = [
            {"route": "checkpoint", "tenant": tenant, "key": key, "source_version": None, **value} for key, value in notes
        ]
        try:  # written by a node, not passed as input, so that only the `notes` channel holds them
            self.graph.invoke({"tenant": tenant, "query": query, "held_at": None}, config, interrupt_before=["triage"])
        finally:
            self._notes = []


def _schema(conninfo: str, base: Path, reopened: bool) -> str | None:
    """A schema of its own in the shared cluster, so episodes cannot see each other's chunks."""
    import psycopg

    name = "w" + sha256_text(str(base.resolve()))[:20]
    with psycopg.connect(conninfo, autocommit=True) as conn:
        # Two episodes seeding at once would both try to create the extension. Released when the connection closes.
        conn.execute("select pg_advisory_lock(hashtext('wsbench'))")
        try:
            conn.execute("create extension if not exists vector")
        except psycopg.Error:  # no pgvector: the route is inaccessible, not empty
            return None
        exists = conn.execute("select to_regclass(%s)", (f"{name}.chunks",)).fetchone()[0] is not None
        if not exists:
            if reopened:  # the cluster that held the index is gone; an empty table would look like a withdrawal
                return None
            conn.execute(f"create schema if not exists {name}")
            conn.execute(f"set search_path = {name}, public")
            table = ddl_section("index").split("create extension if not exists vector;")[-1]
            conn.execute(table)
    return f"{conninfo} options='-c search_path={name},public'"


@contextmanager
def memory_env(case: dict, arm: str, store: RunStore, work: Path, clock: Clock, clients: dict, *, profile: str = ""):
    """The app for one (episode, arm), seeded with case["items"]. A second call on the same `work` reopens it
    from disk without seeding. Wrap many calls in one `pg.cluster` to share a server."""
    base = Path(work) / "mem" / f"{case['id']}~{arm}~{profile}"
    (base / "arm").mkdir(parents=True, exist_ok=True)
    reopened = (base / "seeded").is_file()
    sink = Sink(store, {"case_id": case["id"], "arm": arm, "rep": 0, "model": "scripted", "profile": profile}, clock)
    with pg.cluster(base) as conninfo:
        app = MemoryApp(base, case, sink, clock, _schema(conninfo, base, reopened) if conninfo else None)
        try:
            if not reopened:
                for item in case["items"]:
                    summary = item["role"] in SUMMARY_ROLES or item["route"] == "summary"
                    route = "summary" if summary else item["route"]
                    # cache and checkpoint hold results: they are filled below, after the sources
                    if route not in ("cache", "checkpoint") and (route != "index" or app.pg is not None):
                        app.write(route, item["tenant"], item["key"], copy.deepcopy(item["value"]))
                notes = [(i["key"], copy.deepcopy(i["value"])) for i in case["items"] if i["route"] == "checkpoint"]
                app._pause(case["tenant"], case["queries"][0], notes)
                for item in case["items"]:
                    if item["route"] == "cache":  # the key is the query whose result is cached
                        app._retrieve(item["tenant"], item["key"])
                (base / "seeded").touch()
            yield MemoryEnv(
                view=copy.deepcopy({k: case[k] for k in ("id", "class", "tenant", "subject", "queries", "deadline_s")}),
                arm=arm,
                profile=profile,
                privileged=copy.deepcopy(case) if arm in PLANTED else None,
                app=app,
                clients=dict(clients),
                clock=clock,
                sink=sink,
                work=base / "arm",
            )
        finally:
            app.close()
