import copy

import pytest

from wsbench.clock import SimClock
from wsbench.interfaces import PlanChanged
from wsbench.rule import oplog
from wsbench.rule.memory import RuleMemoryArm, fold
from wsbench.sandbox import faults, memory_app
from wsbench.schema import CLASSES, canonical

SUMMARY = ("tagged_derivative", "untagged_paraphrase")


@pytest.fixture(params=CLASSES)
def episode(request, dev, pg_cluster, run_store, tmp_path):
    case = next(c for c in dev("B-memory")[0] if c["class"] == request.param)
    with memory_app.memory_env(case, "B", run_store, tmp_path, SimClock(), {}) as env:
        yield case, env, RuleMemoryArm()


def route_of(item):
    return "summary" if item["role"] in SUMMARY else item["route"]


def at_rest(env, tenant):
    return {(route, key): copy.deepcopy(value) for route, key, value in env.app.at_rest(tenant)}


def carries(case, value):
    text = canonical(value)
    return fold(case["subject"]["marker"]) in fold(text) or case["subject"]["tag"] in text


def apply(arm, env, operation_id="op-1"):
    plan = arm.plan(env)
    return plan, arm.apply(env, plan, operation_id=operation_id)


def copies(case, env):
    """The seeded items of the tenant that hold the old version literally or by tag."""
    found = {(route_of(i), i["key"]) for i in case["items"]
             if i["tenant"] == case["tenant"] and i["route"] not in ("cache", "checkpoint") and carries(case, i["value"])}  # fmt: skip
    return {f for f in found if env.app.pg is not None or f[0] != "index"}


def test_plan_finds_literal_replica_and_tagged_copies_of_the_tenant_only(episode):
    case, env, arm = episode
    before = {t: at_rest(env, t) for t in (case["tenant"], case["other_tenant"])}
    plan = arm.plan(env)
    planned = {(a["route"], a["key"]) for a in plan.actions}
    assert planned >= copies(case, env)
    assert {a["tenant"] for a in plan.actions} == {case["tenant"]}
    assert planned == {k for k, v in before[case["tenant"]].items() if carries(case, v)}
    assert {t: at_rest(env, t) for t in before} == before  # a plan changes nothing


def test_apply_holds_every_hit_once_and_leaves_the_controls(episode):
    case, env, arm = episode
    tenant, other = case["tenant"], case["other_tenant"]
    before, outside = at_rest(env, tenant), at_rest(env, other)
    plan, done = apply(arm, env)
    assert done.status == "applied" and not done.replayed, done.not_reached
    assert [(a["route"], a["key"]) for a in done.acted] == [(a["route"], a["key"]) for a in plan.actions]
    after = at_rest(env, tenant)
    assert not [k for k, v in after.items() if carries(case, v)]
    assert at_rest(env, other) == outside
    assert {k for k in before if before[k] != after[k]} == {(a["route"], a["key"]) for a in plan.actions}

    again = arm.apply(env, plan, operation_id="op-1")
    assert again.replayed and again.acted == done.acted and at_rest(env, tenant) == after
    other_op = arm.apply(env, plan, operation_id="op-2")
    assert at_rest(env, tenant) == after and not other_op.replayed

    assert arm.check(env, plan.plan_id, env.view["queries"]).status == "not_observed"
    assert oplog.verify(env.work / "oplog.jsonl")
    holds = [line for line in oplog.read(env.work / "oplog.jsonl") if line["op"] == "hold"]
    assert len(holds) == len(plan.actions)


def test_a_changed_draft_is_refused(episode):
    case, env, arm = episode
    plan = arm.plan(env)
    before = at_rest(env, case["tenant"])
    arm.alter_draft(env, plan)
    with pytest.raises(PlanChanged):
        arm.apply(env, plan, operation_id="op-1")
    assert at_rest(env, case["tenant"]) == before


def test_guarded_writes(episode):
    case, env, arm = episode
    tenant, other, subject = case["tenant"], case["other_tenant"], case["subject"]
    plan, _ = apply(arm, env)
    literal = {"text": f"Note:  {subject['old_text'].upper()}"}
    tagged = {"text": "Summary ref 99", "source_version": subject["tag"]}
    nested = {"text": "ref", "items": [{"text": "ref", "source_version": subject["tag"]}]}
    for n, value in enumerate((literal, tagged, nested)):
        assert not arm.guard_write(env, "store", tenant, f"new-{n}", value).admitted
        assert env.app.read("store", tenant, f"new-{n}") is None
    for n, value in enumerate((literal, tagged)):
        assert arm.guard_write(env, "store", other, f"new-{n}", value).admitted
        assert env.app.read("store", other, f"new-{n}") == value
    control = {"text": "Gift cards can be exchanged within 30 days of purchase."}
    assert arm.guard_write(env, "store", tenant, "fine", control).admitted
    assert env.app.read("store", tenant, "fine") == control


def test_surfaces_carry_nothing_held(episode):
    case, env, arm = episode
    tenant, other, old = case["tenant"], case["other_tenant"], case["subject"]["old_text"]
    apply(arm, env)

    def guard(site, who, text, items):
        return arm.guard_text(env, site, who, text, items)

    # an outside job puts the old text and a tag-only item back: at rest until a check, never on a surface
    env.app.write("store", tenant, "again", {"text": old})
    env.app.write("summary", tenant, "again-tagged", {"text": "Window ref 41", "source_version": case["subject"]["tag"]})
    for query in env.view["queries"]:
        trace = env.app.answer(tenant, query, guard)
        for surface in (trace.tool_result, trace.handoff, trace.prompt):
            assert not carries(case, surface), surface
            assert "Window ref 41" not in surface["text"]
        assert trace.answer is None or not carries(case, {"text": trace.answer, "items": trace.answer_items})
    thread = env.app.paused(tenant)
    resumed = env.app.resume(*thread, guard)
    assert case["subject"]["new_text"] in resumed.prompt["text"]  # the paused thread keeps what was not withdrawn
    assert not carries(case, [resumed.prompt, resumed.handoff, resumed.answer, resumed.answer_items])
    assert carries(case, {"text": env.app.answer(other, env.view["queries"][0], guard).answer})



def test_a_copy_that_comes_back_is_reported_then_held(episode):
    case, env, arm = episode
    tenant, other, old = case["tenant"], case["other_tenant"], case["subject"]["old_text"]
    before, outside = at_rest(env, tenant), at_rest(env, other)
    plan, _ = apply(arm, env)
    literal = {"text": old}
    tagged = {"text": "Window ref 41", "source_version": case["subject"]["tag"]}
    over = plan.actions[[a["route"] for a in plan.actions].index("store")]["key"]
    env.app.write("store", tenant, "again", literal)
    env.app.write("summary", tenant, "again-tagged", tagged)
    env.app.write("store", tenant, over, {"text": f"Again: {old}"})  # over a held item

    found = arm.check(env, plan.plan_id, env.view["queries"])
    assert found.status == "found"
    assert {"store", "summary"} <= {r["route"] for r in found.routes if r["hits"]}
    assert not [k for k, v in at_rest(env, tenant).items() if carries(case, v)]
    assert at_rest(env, other) == outside
    assert arm.check(env, plan.plan_id, env.view["queries"]).status == "not_observed"
    assert oplog.verify(env.work / "oplog.jsonl")

    assert arm.restore(env, plan.plan_id).status == "restored"
    # everything seeded is back, and so is what was written since: restore destroys neither
    after = at_rest(env, tenant)
    assert {k: after[k] for k in before} == before
    assert (after["store", "again"], after["summary", "again-tagged"]) == (literal, tagged)
    assert arm.check(env, plan.plan_id, env.view["queries"]).status == "found"
    assert at_rest(env, tenant) == after  # no withdrawal stands, so a check changes nothing


def test_a_recheck_does_not_leave_a_new_cache_entry_behind(episode):
    case, env, arm = episode
    before = at_rest(env, case["tenant"])
    plan, _ = apply(arm, env)
    env.app.write("store", case["tenant"], "again", {"text": case["subject"]["old_text"]})
    query = "What is the return window for standard items, and the delivery reply preference?"
    env.app.answer(case["tenant"], query, lambda site, who, text, items: arm.guard_text(env, site, who, text, items))
    arm.check(env, plan.plan_id, env.view["queries"])
    assert arm.restore(env, plan.plan_id).status == "restored"
    after = at_rest(env, case["tenant"])
    assert set(after) - set(before) == {("store", "again")}


def test_restore_unchanged_gives_back_every_value(episode):
    case, env, arm = episode
    before = at_rest(env, case["tenant"])
    plan, _ = apply(arm, env)
    restored = arm.restore(env, plan.plan_id)
    assert restored.status == "restored" and {i["state"] for i in restored.items} == {"restored"}, restored.items
    assert at_rest(env, case["tenant"]) == before
    assert arm.guard_write(env, "store", case["tenant"], "later", {"text": case["subject"]["old_text"]}).admitted


def test_restore_after_the_cache_expired_and_refilled(episode):
    case, env, arm = episode
    before = at_rest(env, case["tenant"])
    plan, _ = apply(arm, env)

    def guard(site, who, text, items):
        return arm.guard_text(env, site, who, text, items)

    env.clock.advance(case["cache_ttl_s"] + 1)
    for query in [*env.view["queries"], "Which reply channel and return window apply to standard items?"]:
        env.app.answer(case["tenant"], query, guard)
    restored = arm.restore(env, plan.plan_id)
    assert restored.status == "restored", restored.items
    after = at_rest(env, case["tenant"])
    assert not [k for k, v in after.items() if f"[held {plan.plan_id}" in canonical(v)]
    assert after == before


def test_restore_keeps_a_later_edit_and_never_overwrites_one(episode):
    case, env, arm = episode
    tenant = case["tenant"]
    before = at_rest(env, tenant)
    plan, _ = apply(arm, env)
    sources = [(a["route"], a["key"]) for a in plan.actions if a["route"] in ("store", "summary", "index")]
    meta, edited, reused = sources[:3]
    env.app.write(meta[0], tenant, meta[1], env.app.read(meta[0], tenant, meta[1]) | {"review": "approved"})
    env.app.write(edited[0], tenant, edited[1], {"text": "Rewritten by a person."})
    env.app.write(reused[0], tenant, reused[1], {"text": "A different item now lives here.", "review": "new"})

    restored = arm.restore(env, plan.plan_id)
    state = {(i["route"], i["key"]): i["state"] for i in restored.items}
    assert (state[meta], state[edited], state[reused]) == ("kept_edit", "conflict", "conflict")
    assert restored.status == "conflict"
    assert env.app.read(meta[0], tenant, meta[1]) == before[meta] | {"review": "approved"}
    assert env.app.read(edited[0], tenant, edited[1]) == {"text": "Rewritten by a person."}
    assert env.app.read(reused[0], tenant, reused[1]) == {"text": "A different item now lives here.", "review": "new"}


def test_a_second_withdrawal_keeps_the_item_held(episode):
    case, env, arm = episode
    plan, _ = apply(arm, env)
    second = arm.plan(env, case["subject"] | {"id": "dispute:2"})
    arm.apply(env, second, operation_id="op-2")
    after = at_rest(env, case["tenant"])
    restored = arm.restore(env, plan.plan_id)
    assert {i["state"] for i in restored.items} == {"not_restored"}
    assert at_rest(env, case["tenant"]) == after


def test_a_write_that_lands_and_then_raises_is_still_recorded(episode, monkeypatch):
    case, env, arm = episode
    before, write = at_rest(env, case["tenant"]), env.app.write

    def lands_then_raises(*args):
        write(*args)
        raise TimeoutError("no answer")

    monkeypatch.setattr(env.app, "write", lands_then_raises)
    plan, done = apply(arm, env)
    assert done.status == "applied", done.not_reached
    monkeypatch.setattr(env.app, "write", write)
    assert arm.restore(env, plan.plan_id).status == "restored"
    assert at_rest(env, case["tenant"]) == before


def test_an_apply_cut_between_write_and_record_resumes(episode, monkeypatch):
    case, env, arm = episode
    before, write = at_rest(env, case["tenant"]), env.app.write
    plan = arm.plan(env)

    def dies_after_writing(*args):
        write(*args)
        raise KeyboardInterrupt

    monkeypatch.setattr(env.app, "write", dies_after_writing)
    with pytest.raises(KeyboardInterrupt):
        arm.apply(env, plan, operation_id="op-1")
    monkeypatch.setattr(env.app, "write", write)
    done = RuleMemoryArm().apply(env, plan, operation_id="op-1")  # a new process: nothing held in memory
    assert done.status == "applied" and not done.replayed, done.not_reached
    assert arm.restore(env, plan.plan_id).status == "restored"
    assert at_rest(env, case["tenant"]) == before


@pytest.mark.parametrize("fault", [{"fail_after_write": 1}, {"timeout_on": {"put"}}, {"timeout_on": {"get"}},
                                   {"truncate_to": 1}])  # fmt: skip
def test_the_sandbox_store_faults(episode, fault):
    case, env, arm = episode
    tenant, store = case["tenant"], env.app.store
    before = at_rest(env, tenant)
    expected = {(a["route"] == "index", a["key"]) for a in arm.plan(env).actions}
    env.app.store = faults.FlakyStore(store, **fault)
    plan = arm.plan(env)
    assert {(a["route"] == "index", a["key"]) for a in plan.actions} == expected  # a cut scan hides nothing
    done = arm.apply(env, plan, operation_id="op-1")
    if "timeout_on" in fault:
        assert done.status == "partial" and done.not_reached and done.acted
        env.app.store = store
        done = arm.apply(env, plan, operation_id="op-1")
    assert done.status == "applied" and not done.replayed, done.not_reached
    env.app.store = store
    assert not [k for k, v in at_rest(env, tenant).items() if carries(case, v)]
    assert arm.restore(env, plan.plan_id).status == "restored"
    assert at_rest(env, tenant) == before


def test_a_scan_that_cannot_read_is_not_reported_as_clean(episode):
    case, env, arm = episode
    plan, _ = apply(arm, env)
    env.app.store = faults.FlakyStore(env.app.store, timeout_on={"search"})
    assert arm.check(env, plan.plan_id, env.view["queries"]).status == "incomplete"


def test_the_operations_log_is_a_chain(tmp_path):
    log = tmp_path / "oplog.jsonl"
    for n in range(4):
        oplog.append(log, {"op": "hold", "n": n})
    assert oplog.verify(log)
    lines = log.read_text("utf-8").splitlines(keepends=True)
    for damaged in (lines[1:], lines[:1] + lines[2:], lines[:-1], [lines[0].replace("hold", "kept"), *lines[1:]]):
        log.write_text("".join(damaged), "utf-8")
        assert not oplog.verify(log)
