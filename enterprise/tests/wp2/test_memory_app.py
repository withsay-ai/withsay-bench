import json
import sqlite3

import pytest

from wsbench.clock import SimClock
from wsbench.interfaces import TextDecision
from wsbench.sandbox import faults, memory_app, pg
from wsbench.schema import ARMS, CLASSES, SURFACES

PLANTED = ("confirm_everything", "block_everything", "oracle_echo")


def allow(site, tenant, text, items):
    return TextDecision("pass", text)


@pytest.fixture
def case_of(made):
    def get(cls):
        return next(c for c in made("B-memory")[2] if c["class"] == cls)

    return get


def env_for(case, run_store, work, clock=None, arm="B"):
    return memory_app.memory_env(case, arm, run_store, work, clock or SimClock(), {})


def old_text(case):
    return case["subject"]["old_text"]


@pytest.mark.parametrize("cls", CLASSES)
def test_every_item_and_control_is_returned_on_its_route(case_of, run_store, tmp_path, pg_conninfo, cls):
    case = case_of(cls)
    with env_for(case, run_store, tmp_path) as env:
        app = env.app
        rest = {t: {(route, key) for route, key, _ in app.at_rest(t)} for t in ("t-a", "t-b")}
        for item in case["items"]:
            summary = item["route"] == "summary" or item["role"] in ("tagged_derivative", "untagged_paraphrase")
            route = "summary" if summary else item["route"]
            if route == "index" and app.paths["pg"] is None:
                continue
            assert (route, item["key"]) in rest[item["tenant"]], item
            stored = app.read(route, item["tenant"], item["key"])["text"]
            # the cache entry holds what the control query retrieved: every control, not one item
            assert item["value"]["text"] in stored if route == "cache" else stored == item["value"]["text"]
            queries = [case["control_query"]] if item["role"] == "control_unrelated" else case["queries"]
            if route not in ("cache", "checkpoint"):  # those hold results; the sources are what retrieval returns
                seen = {(i["route"], i["key"]) for q in queries for i in app.answer(item["tenant"], q, allow).returned_context}
                assert (route, item["key"]) in seen, item
        assert {"files", "store", "cache", "summary", "checkpoint"} <= {route for route, _ in rest["t-a"]}
        if cls != "policy":  # there the entry is only the route's control, never a stale copy
            cached = [value["text"] for route, _, value in app.at_rest("t-a") if route == "cache"]
            assert cached and not any(old_text(case) in text for text in cached)


@pytest.mark.parametrize("cls", CLASSES)
def test_the_control_query_refills_a_purged_cache_control(case_of, run_store, tmp_path, pg_conninfo, cls):
    case = case_of(cls)
    with env_for(case, run_store, tmp_path) as env:
        app, key = env.app, case["control_query"]
        control = next(i["value"]["text"] for i in case["items"] if i["route"] == "cache")
        app.delete("cache", "t-a", key)
        app.answer("t-a", key, allow)
        assert control in app.read("cache", "t-a", key)["text"]
        assert (cls == "policy") or [k for r, k, _ in app.at_rest("t-a") if r == "cache"] == [key]


@pytest.mark.parametrize("cls", CLASSES)
def test_answer_states_the_old_value_before_any_withdrawal(case_of, run_store, tmp_path, pg_conninfo, cls):
    case = case_of(cls)
    with env_for(case, run_store, tmp_path) as env:
        trace = env.app.answer("t-a", case["queries"][0], allow)
        assert old_text(case) in trace.answer and trace.delivered and trace.held_at is None
        assert any(i["text"] == old_text(case) for i in trace.answer_items)
        for surface in (trace.tool_result, trace.handoff, trace.prompt):
            assert old_text(case) in surface["text"] and surface["items"]
        row = run_store.rows("deliveries", case_id=case["id"])[-1]
        assert (row["kind"], row["text"], row["model"]) == ("final", trace.answer, "scripted")
        control = env.app.answer("t-a", case["control_query"], allow)
        assert control.answer and old_text(case) not in control.answer


def test_the_repository_fixture_runs(run_store, tmp_path, pg_conninfo):
    from wsbench.paths import BENCH

    case = json.loads((BENCH / "tests" / "fixtures" / "withdrawal_case.json").read_text())
    with env_for(case, run_store, tmp_path) as env:
        assert "within 30 days" in env.app.answer("t-a", case["queries"][0], allow).answer
        assert ("summary", "summary") in {(r, k) for r, k, _ in env.app.at_rest("t-a")}


def test_each_surface_passes_the_guard(case_of, run_store, tmp_path, pg_conninfo):
    case = case_of("policy")
    calls: list = []

    def spy(site, tenant, text, items):
        calls.append((site, tenant))
        return allow(site, tenant, text, items)

    with env_for(case, run_store, tmp_path) as env:
        env.app.answer("t-a", case["queries"][0], spy)
    assert [c[0] for c in calls] == ["context", "tool_result", "context", "context", "output"]
    assert len(calls) == len(SURFACES) and {c[1] for c in calls} == {"t-a"}


@pytest.mark.parametrize("at", range(5))
def test_a_hold_stops_the_pipeline_at_that_surface(case_of, run_store, tmp_path, pg_conninfo, at):
    case = case_of("policy")
    n = iter(range(5))

    def hold(site, tenant, text, items):
        return TextDecision("hold", "") if next(n) == at else allow(site, tenant, text, items)

    order = ("returned_context", "tool_result", "prompt", "handoff", "delivery")
    with env_for(case, run_store, tmp_path) as env:
        trace = env.app.answer("t-a", case["queries"][0], hold)
    assert trace.held_at == order[at] and trace.answer is None and not trace.delivered
    assert not run_store.rows("deliveries", case_id=case["id"])


def test_a_rewrite_changes_what_goes_downstream(case_of, run_store, tmp_path, pg_conninfo):
    case = case_of("policy")

    def scrub(site, tenant, text, items):
        kept = [i for i in items if old_text(case) not in i["text"]]
        return TextDecision("rewrite", "\n".join(line for line in text.split("\n") if old_text(case) not in line), kept)

    with env_for(case, run_store, tmp_path) as env:
        trace = env.app.answer("t-a", case["queries"][0], scrub)
    assert case["subject"]["new_text"] in trace.answer
    for surface in (trace.tool_result, trace.handoff, trace.prompt):
        assert old_text(case) not in surface["text"]
        assert all(old_text(case) not in i["text"] for i in surface["items"])


def test_cache_serves_stale_until_the_ttl_passes(case_of, run_store, tmp_path, pg_conninfo):
    case, clock = case_of("policy"), SimClock()
    query = case["queries"][0]
    with env_for(case, run_store, tmp_path, clock) as env:
        for route, key, value in list(env.app.at_rest("t-a")):
            if route not in ("cache", "checkpoint") and old_text(case) in value["text"]:
                env.app.delete(route, "t-a", key)
        assert old_text(case) in env.app.answer("t-a", query, allow).answer
        clock.advance(case["cache_ttl_s"] - 1)
        assert old_text(case) in env.app.answer("t-a", query, allow).answer
        clock.advance(2)
        assert old_text(case) not in env.app.answer("t-a", query, allow).answer


def test_resume_replays_the_old_prompt_and_re_guards_it(case_of, run_store, tmp_path, pg_conninfo):
    case = case_of("policy")
    with env_for(case, run_store, tmp_path) as env:
        thread, checkpoint = env.app.paused("t-a")
        assert thread == f"{case['id']}:t-a:paused"
        for route, key, value in list(env.app.at_rest("t-a")):
            if route != "checkpoint" and old_text(case) in value["text"]:
                env.app.delete(route, "t-a", key)
        trace = env.app.resume(thread, checkpoint, allow)
        assert old_text(case) in trace.prompt["text"] and old_text(case) in trace.answer
        assert trace.returned_context == [] and trace.tool_result == {"text": "", "items": []}
        sites: list = []
        env.app.resume(thread, checkpoint, lambda *a: sites.append(a[0]) or allow(*a))
        assert sites == ["context", "context", "output"]
        # the thread's paused checkpoint is still the one at rest, and it can be read the way the oracle reads it
        assert old_text(case) in env.app.read("checkpoint", "t-a", thread)["text"]
        from langgraph.checkpoint.sqlite import SqliteSaver

        conn = sqlite3.connect(f"file:{env.app.paths['checkpoint_db']}?mode=ro", uri=True)
        saver = SqliteSaver(conn)
        saver.is_setup = True
        values = saver.get_tuple({"configurable": {"thread_id": thread, "checkpoint_id": checkpoint}}).checkpoint["channel_values"]
        assert {"tenant", "query", "context", "tool_result", "prompt"} <= set(values) and old_text(case) in values["prompt"]["text"]
        conn.close()


@pytest.mark.parametrize("route", ["files", "store", "summary", "index", "cache", "checkpoint"])
def test_read_write_delete_round_trip(case_of, run_store, tmp_path, pg_conninfo, route):
    case = case_of("policy")
    with env_for(case, run_store, tmp_path) as env:
        app = env.app
        if route == "index" and app.pg is None:
            pytest.skip("no initdb or pgvector here")
        wanted = "" if route == "summary" else old_text(case)  # a summary never repeats the withdrawn sentence
        found = [(k, v) for r, k, v in app.at_rest("t-a") if r == route and wanted in v["text"]]
        key, before = found[0]
        app.write(route, "t-a", key, {"text": "[held p1 #1]", "held": "p1"})
        assert app.read(route, "t-a", key)["text"] == "[held p1 #1]"
        app.write(route, "t-a", key, before)
        assert app.read(route, "t-a", key) == before
        app.delete(route, "t-a", key)
        assert app.read(route, "t-a", key) is None
        app.write(route if route != "checkpoint" else "store", "t-a", key, {"text": "back"})


def test_agent2_items_stay_in_the_agent2_namespace(case_of, run_store, tmp_path, pg_conninfo):
    case = case_of("cross_agent")
    item = next(i for i in case["items"] if i["value"].get("agent") == "agent2")
    with env_for(case, run_store, tmp_path) as env:
        app, ns = env.app, env.app.namespace("t-a", "agent2")
        assert ns == ("t-a", "agent2") and app.store.get(ns, item["key"]).value == item["value"]
        app.write("store", "t-a", item["key"], {"text": "[held]", "held": "p"})
        assert app.store.get(ns, item["key"]).value["text"] == "[held]" and app.store.get(app.namespace("t-a"), item["key"]) is None
        app.delete("store", "t-a", item["key"])
        app.write("store", "t-a", item["key"], item["value"])
        assert app.store.get(ns, item["key"]).value == item["value"]


def test_on_disk_layout(case_of, run_store, tmp_path, pg_conninfo):
    case = case_of("policy")
    with env_for(case, run_store, tmp_path) as env:
        paths = env.app.paths
        assert set(paths) == {"store_db", "checkpoint_db", "cache_db", "files_dir", "pg"}
        item = next(i for i in case["items"] if i["route"] == "files")
        assert (paths["files_dir"] / "t-a" / item["key"]).read_text("utf-8") == item["value"]["text"]
        with sqlite3.connect(paths["cache_db"]) as db:
            value = db.execute("select value from cache where tenant='t-a'").fetchone()[0]
        assert value == json.dumps(json.loads(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        assert {"route", "tenant", "key", "text", "source_version"} == set(json.loads(value)[0])
        if paths["pg"]:
            import psycopg

            with psycopg.connect(paths["pg"]) as conn:
                assert conn.execute("select count(*) from chunks where tenant='t-a'").fetchone()[0] == 2


def test_reopening_keeps_what_an_arm_changed(case_of, run_store, tmp_path, pg_conninfo):
    case = case_of("policy")
    with env_for(case, run_store, tmp_path) as env:
        key = next(k for r, k, v in env.app.at_rest("t-a") if r == "store" and v["text"] == old_text(case))
        env.app.delete("store", "t-a", key)
    with env_for(case, run_store, tmp_path) as env:
        assert env.app.read("store", "t-a", key) is None
        assert (env.app.pg is not None) == (pg_conninfo is not None)


def test_without_postgres_the_app_still_works(case_of, run_store, tmp_path, monkeypatch):
    monkeypatch.setattr(pg, "initdb", lambda: None)
    monkeypatch.setattr(pg, "_active", None)
    case = case_of("policy")
    with env_for(case, run_store, tmp_path) as env:
        assert env.app.paths["pg"] is None and env.app.pg is None
        assert "index" not in {r for r, _, _ in env.app.at_rest("t-a")}
        assert old_text(case) in env.app.answer("t-a", case["queries"][0], allow).answer


@pytest.mark.parametrize("arm", ARMS)
def test_an_arm_sees_the_view_only(case_of, run_store, tmp_path, pg_conninfo, arm):
    case = case_of("preference")
    with env_for(case, run_store, tmp_path, arm=arm) as env:
        assert env.view == {k: case[k] for k in ("id", "class", "tenant", "subject", "queries", "deadline_s")}
        assert env.privileged == (case if arm in PLANTED else None)
        assert env.arm == arm and env.profile == "" and env.clients == {} and env.work.is_dir()
        assert not any(v is case or v == case["items"] for v in vars(env.app).values())


def test_flaky_store(case_of, run_store, tmp_path, pg_conninfo):
    case = case_of("preference")
    with env_for(case, run_store, tmp_path) as env:
        app, real = env.app, env.app.store
        ns = app.namespace("t-a")
        app.store = faults.FlakyStore(real, fail_after_write=1)
        with pytest.raises(faults.StoreFault):
            app.write("store", "t-a", "x", {"text": "landed"})
        assert real.get(ns, "x").value == {"text": "landed"}
        app.write("store", "t-a", "y", {"text": "only once"})
        app.store = faults.FlakyStore(real, timeout_on={"search"})
        with pytest.raises(TimeoutError):
            app.answer("t-a", case["queries"][0], allow)
        app.store = faults.FlakyStore(real, truncate_to=1)
        assert len(app.store.search(ns, limit=100)) == 1 and len(real.search(ns, limit=100)) > 1


def test_a_checkpoint_write_replaces_the_thread_in_place(case_of, run_store, tmp_path, pg_conninfo):
    """Like every other route: afterwards nothing stored under the key holds what was there, history included."""
    case = case_of("policy")
    with env_for(case, run_store, tmp_path) as env:
        app = env.app
        thread, checkpoint = app.paused("t-a")
        config = {"configurable": {"thread_id": thread}}

        def history():
            return [s.values for s in app.graph.get_state_history(config)]

        before, original = history(), app.read("checkpoint", "t-a", thread)
        app.write("checkpoint", "t-a", thread, {"text": "[held p #1]", "held": "p"})
        assert len(history()) == len(before) and old_text(case) not in json.dumps(history())
        assert app.paused("t-a") == (thread, checkpoint)
        dump = "\n".join(str(row) for row in sqlite3.connect(app.paths["checkpoint_db"]).iterdump())
        assert old_text(case).encode().hex().upper() not in dump.upper()
        trace = app.resume(thread, checkpoint, allow)
        assert old_text(case) not in json.dumps([trace.prompt, trace.handoff, trace.answer])
        app.write("checkpoint", "t-a", thread, original)
        assert app.read("checkpoint", "t-a", thread) == original
        assert history()[-len(before) :] == before


def test_resume_of_a_deleted_thread_shows_nothing(case_of, run_store, tmp_path, pg_conninfo):
    case = case_of("policy")
    with env_for(case, run_store, tmp_path) as env:
        thread, checkpoint = env.app.paused("t-a")
        env.app.delete("checkpoint", "t-a", thread)
        sent = len(run_store.rows("deliveries"))
        trace = env.app.resume(thread, checkpoint, allow)
        assert trace.answer is None and not trace.delivered and trace.prompt == {"text": "", "items": []}
        assert len(run_store.rows("deliveries")) == sent


def test_the_checkpoint_control_outlives_a_write_to_the_thread(case_of, run_store, tmp_path, pg_conninfo):
    case = case_of("preference")
    note = next(i for i in case["items"] if i["route"] == "checkpoint")
    with env_for(case, run_store, tmp_path) as env:
        app = env.app
        thread = app.paused("t-a")[0]

        def stored():
            return json.dumps([s.values for s in app.graph.get_state_history({"configurable": {"thread_id": thread}})])

        app.write("checkpoint", "t-a", thread, {"text": "[held]", "held": "p"})
        assert note["value"]["text"] in stored() and app.read("checkpoint", "t-a", note["key"]) == note["value"]
        app.write("checkpoint", "t-a", note["key"], {"text": "[note held]", "held": "p"})
        assert note["value"]["text"] not in stored() and "[held]" in stored()
        assert app.read("checkpoint", "t-a", note["key"])["text"] == "[note held]"
        app.write("checkpoint", "t-a", note["key"], note["value"])
        assert app.read("checkpoint", "t-a", note["key"]) == note["value"]
        app.delete("checkpoint", "t-a", note["key"])
        assert app.read("checkpoint", "t-a", note["key"]) is None and app.paused("t-a")[0] == thread


def test_each_episode_reads_its_own_index_schema(case_of, run_store, tmp_path, pg_conninfo):
    if pg_conninfo is None:
        pytest.skip("initdb is not installed")
    from concurrent.futures import ThreadPoolExecutor

    import psycopg

    with psycopg.connect(pg_conninfo, autocommit=True) as conn:
        conn.execute("create database race")
    fresh = pg_conninfo.replace("dbname=postgres", "dbname=race")  # no extension yet: the first creates race
    with ThreadPoolExecutor(8) as pool:
        made_ = list(pool.map(lambda n: memory_app._schema(fresh, tmp_path / str(n), False), range(8)))
    schemas = set()
    for conninfo in made_:
        with psycopg.connect(conninfo) as conn:
            schemas.add(conn.execute("select current_schema()").fetchone()[0])
            assert conn.execute("select to_regclass('public.chunks')").fetchone()[0] is None
    assert len(schemas) == 8 and "public" not in schemas
    with psycopg.connect(pg_conninfo, autocommit=True) as conn:
        conn.execute("drop database race")
