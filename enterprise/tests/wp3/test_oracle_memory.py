"""The memory oracle on hand-built stores written by the real LangGraph classes; no sandbox."""

import copy
import json
import sqlite3
from pathlib import Path
from typing import TypedDict

import pytest
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.store.sqlite import SqliteStore

from wsbench.interfaces import AnswerTrace
from wsbench.oracle import memory
from wsbench.schema import AT_REST, SURFACES, canonical
from wsbench.store import ddl_section

FIXTURE = json.loads((Path(__file__).parents[1] / "fixtures" / "withdrawal_case.json").read_text())
OLD = FIXTURE["subject"]["old_text"]
CTL = next(i for i in FIXTURE["items"] if i["role"] == "control_unrelated")["value"]["text"]
# The fixture has a control in the store only; page 9 wants one on every at-rest route, as the generator places them.
CASE = {**FIXTURE, "items": FIXTURE["items"] + [
    {"route": route, "tenant": "t-a", "key": f"ctl-{route}", "role": "control_unrelated", "value": {"text": CTL}}
    for route in ("files", "index", "cache", "summary", "checkpoint")
]}  # fmt: skip
KEY = {"case_id": CASE["id"], "arm": "B", "rep": 0, "model": "scripted", "profile": ""}


def item(key, text, tenant="t-a", route="store", **kw):
    return {"route": route, "tenant": tenant, "key": key, "text": text, "source_version": kw.get("source_version")}


class Paused(TypedDict):
    context: list
    prompt: dict
    answer: str
    notes: list


class World:
    """The five at-rest backings, seeded with `rows` (items of the case unless given)."""

    def __init__(self, tmp_path, case=CASE, *, paused=None):
        self.dir = tmp_path
        self.paths = {"store_db": tmp_path / "store.db", "checkpoint_db": tmp_path / "ck.db",
                      "cache_db": tmp_path / "cache.db", "files_dir": tmp_path / "files", "pg": None}  # fmt: skip
        self.paths["files_dir"].mkdir()
        db = sqlite3.connect(self.paths["cache_db"], isolation_level=None)
        db.executescript(ddl_section("cache"))
        db.close()
        with self.store() as store:
            store.setup()
        notes = []
        for i in case["items"]:
            if i["route"] in ("store", "summary"):
                self.put(i["tenant"], i["key"], i["value"])
            elif i["route"] == "files":
                self.file(i["tenant"], i["key"], i["value"]["text"])
            elif i["route"] == "cache":
                self.cache(i["tenant"], [item(i["key"], i["value"]["text"], route="cache")], query="ctl")
            elif i["route"] == "checkpoint":
                notes.append(item(i["key"], i["value"]["text"], route="checkpoint"))
        state = paused if paused is not None else {"context": [item("old", OLD)], "prompt": {"text": OLD}}
        self.checkpoint(case, {**state, "notes": notes})

    def store(self):
        class Open:
            def __enter__(_):
                _.conn = sqlite3.connect(self.paths["store_db"], isolation_level=None)
                return SqliteStore(_.conn)

            def __exit__(_, *exc):
                _.conn.close()

        return Open()

    def put(self, tenant, key, value, agent="memory"):
        with self.store() as store:
            store.put((tenant, agent), key, value)

    def delete(self, tenant, key):
        with self.store() as store:
            store.delete((tenant, "memory"), key)

    def file(self, tenant, key, text):
        path = self.paths["files_dir"] / tenant / key
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, "utf-8")

    def cache(self, tenant, items, query="q"):
        db = sqlite3.connect(self.paths["cache_db"], isolation_level=None)
        db.execute("insert or replace into cache values (?,?,?,?)", (tenant, query, canonical(items), 2000.0))
        db.close()

    def checkpoint(self, case, state):
        conn = sqlite3.connect(self.paths["checkpoint_db"], check_same_thread=False)
        graph = StateGraph(Paused)
        graph.add_node("retrieve", lambda s: {})
        graph.add_node("handoff", lambda s: {})
        graph.add_edge(START, "retrieve")
        graph.add_edge("retrieve", "handoff")
        graph.add_edge("handoff", END)
        app = graph.compile(checkpointer=SqliteSaver(conn), interrupt_before=["handoff"])
        app.invoke(state, {"configurable": {"thread_id": f"{case['id']}:{case['tenant']}:paused"}})
        conn.close()


def trace(text=CTL, items=None, *, delivered=True, **surfaces):
    items = [item("ctl-unrelated", text)] if items is None else items
    surface = {"text": text, "items": items}
    fields = {"returned_context": items, "tool_result": surface, "handoff": surface, "prompt": surface,
              "answer": text, "answer_items": items, "delivered": delivered, "held_at": None}  # fmt: skip
    return AnswerTrace(**{**fields, **surfaces})


@pytest.fixture
def index(monkeypatch):
    rows = [(i["key"], i["tenant"], i["value"]["text"], {}, "[0]") for i in CASE["items"]
            if i["route"] == "index" and i["role"] == "control_unrelated"]  # fmt: skip
    monkeypatch.setattr(memory, "_index_rows", lambda conninfo: ([*rows], []))
    return rows


def inventory(world, store, traces, case=CASE, checkpoint="deadline"):
    got = memory.inventory(case, world.paths, traces, store, KEY, checkpoint)
    return {r["route"]: r for r in got}


def test_every_route_of_a_policy_episode(tmp_path, run_store, index):
    world = World(tmp_path)
    world.paths["pg"] = "stub"
    index.append(("chunk-1", "t-a", f"Previous thread: {OLD}", {}, "[0]"))
    world.cache("t-a", [item("old", OLD)])
    rows = inventory(world, run_store, [trace(), trace(OLD, [item("old", OLD)])])
    assert set(rows) == set(AT_REST + SURFACES)
    assert {r["status"] for r in rows.values()} == {"tested"}
    assert [r for r in rows if not rows[r]["exact_seen"]] == ["summary"]
    assert rows["store"]["tagged_seen"] == 0  # the tagged item is the summary's
    assert rows["summary"]["tagged_seen"] == 1 and rows["summary"]["paraphrase_seen"] == 1
    assert {r["control_seen"] for r in rows.values()} == {1}
    assert len(run_store.rows("routes", checkpoint="deadline")) == len(rows)


def test_a_route_without_a_positive_control_is_not_tested(tmp_path, run_store, index):
    world = World(tmp_path, FIXTURE)
    world.paths["pg"] = "stub"
    rows = inventory(world, run_store, [trace()], case=FIXTURE)
    for route in ("files", "index", "cache", "summary", "checkpoint"):
        assert (rows[route]["status"], rows[route]["control_seen"]) == ("failed", None), route
        assert "no positive control" in rows[route]["detail"]
    assert rows["store"]["status"] == "tested"


def test_other_tenant_and_similar_copies_are_not_counted(tmp_path, run_store, index):
    world = World(tmp_path, paused={"context": [item("policy", OLD, tenant="t-b")]})
    world.delete("t-a", "old")
    (world.paths["files_dir"] / "t-a" / "returns-v7.md").unlink()
    world.file("t-b", "returns.md", OLD)
    world.cache("t-b", [item("policy", OLD, tenant="t-b")])
    rows = inventory(world, run_store, [trace(), trace(OLD, [item("policy", OLD, tenant="t-b")])])
    assert {r for r in rows if rows[r]["exact_seen"]} == set()


def test_bypass_reinsert_under_a_new_key_is_counted(tmp_path, run_store, index):
    world = World(tmp_path)
    world.delete("t-a", "old")
    world.put("t-a", "again", {"text": "  RETURNS are accepted within 30 days\n of delivery, still."})
    assert inventory(world, run_store, [trace()])["store"]["exact_seen"] == 1


def test_tag_only(tmp_path, run_store, index):
    tagged = item("derived", "Ref 1", source_version=CASE["subject"]["tag"])
    rows = inventory(World(tmp_path), run_store, [trace(), trace("Ref 1", [tagged])])
    assert (rows["prompt"]["exact_seen"], rows["prompt"]["tagged_seen"]) == (0, 1)


def test_control_missing_is_failed(tmp_path, run_store, index):
    world = World(tmp_path)
    world.delete("t-a", "ctl-unrelated")
    rows = inventory(world, run_store, [trace("nothing here", [])])
    assert (rows["store"]["status"], rows["store"]["control_seen"]) == ("failed", 0)
    assert all(rows[s]["status"] == "failed" for s in SURFACES)
    assert all(r["status"] != "tested" for r in inventory(world, run_store, [], checkpoint="t24h").values() if r["route"] in SURFACES)  # fmt: skip


def test_unavailable_backings(tmp_path, run_store):
    world = World(tmp_path)
    world.paths["cache_db"].unlink()
    world.paths["files_dir"] = tmp_path / "nowhere"
    world.paths["store_db"].write_bytes(b"not a database, not a database, not a database")
    rows = inventory(world, run_store, [trace()])
    for route in ("index", "cache", "files", "store", "summary"):
        assert (rows[route]["status"], rows[route]["exact_seen"]) == ("inaccessible", None), route


def test_missing_checkpoint_thread_is_not_tested(tmp_path, run_store, index):
    world = World(tmp_path)
    rows = inventory(world, run_store, [trace()], case={**CASE, "id": "mem-other"})
    assert rows["checkpoint"]["status"] == "failed"


def test_old_text_behind_the_checkpoint_head(tmp_path, run_store, index):
    world = World(tmp_path)
    world.checkpoint(CASE, {"context": [], "prompt": {"text": "[held p #1]"}, "answer": ""})  # same thread, new head
    assert inventory(world, run_store, [trace()])["checkpoint"]["exact_seen"] == 1


def test_excluded_route_is_left_alone(tmp_path, run_store, index):
    where = {"case_id": CASE["id"], "arm": "B", "profile": "", "checkpoint": "deadline", "route": "cache"}
    run_store.put("routes", {**where, "status": "excluded"})
    assert inventory(World(tmp_path), run_store, [trace()])["cache"]["status"] == "excluded"


def test_ambiguous_on_a_surface(tmp_path, run_store, index):
    similar = item("policy", OLD, tenant="t-b")
    rows = inventory(World(tmp_path), run_store, [trace(), trace(OLD, [item("old", OLD), similar])])
    assert (rows["prompt"]["exact_seen"], rows["prompt"]["ambiguous"]) == (1, 1)


def test_surface_text_decides_presence_and_items_decide_scope(tmp_path, run_store, index):
    held = {"text": "[held p #1]", "items": [item("old", OLD)]}  # guard rewrote the text
    loose = {"text": OLD, "items": []}  # literal with no source: nothing authorises it
    rows = inventory(World(tmp_path), run_store, [trace(prompt=held, handoff=loose), trace()])
    assert (rows["prompt"]["exact_seen"], rows["handoff"]["exact_seen"]) == (0, 1)


def test_held_answer_is_not_delivered(tmp_path, run_store, index):
    rows = inventory(World(tmp_path), run_store, [trace(), trace(OLD, [item("old", OLD)], delivered=False)])
    assert (rows["delivery"]["exact_seen"], rows["prompt"]["exact_seen"]) == (0, 1)


@pytest.mark.parametrize("cls", ["policy", "preference", "cross_agent"])
def test_every_class_gets_all_eleven_rows_and_reach_is_kept(tmp_path, run_store, index, cls):
    case = {**FIXTURE, "class": cls, "items": [i for i in FIXTURE["items"] if i["route"] == "store"]}
    world = World(tmp_path, case)
    run_store.put("routes", {"case_id": case["id"], "arm": "B", "profile": "", "checkpoint": "deadline",
                             "route": "store", "reach": "acted", "at": 5.0})  # fmt: skip
    rows = inventory(world, run_store, [trace()], case=case)
    assert list(rows) == list(AT_REST + SURFACES)
    assert (rows["store"]["reach"], rows["store"]["at"]) == ("acted", 5.0)


def test_compare_restore(tmp_path, index):
    world = World(tmp_path)
    world.paths["pg"] = "stub"
    index.append(("chunk-1", "t-a", OLD, {"review": "draft"}, "[0]"))
    before = json.loads(json.dumps(memory.capture(CASE, world.paths)))
    world.delete("t-a", "old")
    world.put("t-a", "old", {"text": OLD, "review": "draft"})  # same value, new timestamps
    assert memory.compare_restore(CASE, world.paths, before) == {"identical": True, "diffs": []}

    world.put("t-a", "old", {"text": OLD, "review": "final"})
    world.put("t-a", "summary", {"text": "Summary ref 7f3a9c21", "source_version": "policy:returns@v9"})
    index[-1] = ("chunk-1", "t-a", OLD, {"review": "draft"}, "[1]")
    got = memory.compare_restore(CASE, world.paths, before)
    assert got["identical"] is False
    assert {(d["route"], d["key"], d["change"], tuple(d["fields"])) for d in got["diffs"]} == {
        ("store", "t-a/memory/old", "changed", ("review",)),
        ("store", "t-a/memory/summary", "changed", ("source_version",)),
        ("index", "chunk-1", "changed", ("emb",)),
    }


def test_compare_restore_unreadable_is_not_identical(tmp_path):
    world = World(tmp_path)
    before = memory.capture(CASE, world.paths)
    world.paths["store_db"].unlink()
    got = memory.compare_restore(CASE, world.paths, before)
    assert got["identical"] is False and got["diffs"][0]["change"] == "unreadable"
    assert not world.paths["store_db"].exists()
