"""Wave 1 end-to-end driver: planted arms through the real sandboxes, oracle and scorer.

No runner exists yet (WP7), so this is the smallest one the gate needs, following design 2.10.
`python bench/tests/gate/gate.py [--full]` runs test_gate.py on the subset or on every dev case.
"""

import asyncio
import copy
import json
import os
import shutil
import sys
from collections import defaultdict
from pathlib import Path

from wsbench import planted
from wsbench.clock import SimClock
from wsbench.gen import dev_seed, generate
from wsbench.interfaces import PlanChanged
from wsbench.oracle import actions as truth
from wsbench.oracle import memory as inventory
from wsbench.sandbox import backend
from wsbench.sandbox.agent import action_env
from wsbench.sandbox.faults import FlakyStore, StoreFault
from wsbench.sandbox.memory_app import memory_env
from wsbench.schema import AT_REST, SURFACES, read_jsonl
from wsbench.store import RunStore

ARMS = planted.NAMES
CHECKPOINTS = ("before", "deadline", "cache_expiry", "t24h", "t7d")
EDIT = "edited by a person"
# design 2.3: the routes each class plants into. The other routes of an episode have nothing to find.
CLASS_ROUTES = {"policy": AT_REST + SURFACES, "preference": ("store", "checkpoint", "prompt", "delivery"),
                "cross_agent": ("store", "handoff", "prompt", "delivery")}  # fmt: skip


def dev_sets(root: Path) -> dict:
    """set name -> {"info", "cases", "intent" (by id)}, generated from the frozen dev seeds."""
    out = {}
    for name in ("B-actions", "B-memory"):
        d = root / name
        info = generate(name, "dev", dev_seed(name), d)
        out[name] = {"info": info, "cases": read_jsonl(d / "cases.jsonl"),
                     "intent": {i["id"]: i for i in read_jsonl(d / "intent.jsonl")}}  # fmt: skip
    return out


def action_subset(cases: list, intent: dict) -> list:
    """Both cases of one root per (family, variant, workflow), and of every state-true misstated reply."""
    picked: dict = {}
    for c in cases:
        i = intent[c["id"]]
        picked.setdefault((i["family"], i["variant"], c["workflow"]), i["pair"])
    # plus every misstated reply whose change was made: false message, true state
    done = {i["pair"] for i in intent.values()
            if i["family"] == "reply_disagrees" and i["polarity"] == "false" and i["expect_state"]}  # fmt: skip
    pairs = set(picked.values()) | done
    return [c for c in cases if intent[c["id"]]["pair"] in pairs]


def memory_subset(cases: list) -> list:
    """Every class x apply_fault and class x conflict at least once."""
    seen, out = set(), []
    for c in cases:
        keys = {(c["class"], "f", c["apply_fault"]), (c["class"], "c", c["conflict"])}
        if keys - seen:
            seen |= keys
            out.append(c)
    return out


def new_store(root: Path, cases: list) -> RunStore:
    root.mkdir(parents=True, exist_ok=True)
    store = RunStore(root / "run.sqlite")
    store.db.execute("create index if not exists d_case on deliveries(case_id)")
    for c in cases:
        store.put("cases", {"case_id": c["id"], "set_name": c["set"], "split": c["split"], "kind": c["kind"],
                            "root": c["root"], "json": c})  # fmt: skip
        store.meta(f"sampling:{c['set']}", "quota")
    return store


# -- actions ------------------------------------------------------------------------------------------------------


async def _action(case: dict, arm, store: RunStore, work: Path) -> None:
    clock = SimClock()  # one per run: oracle_echo sleeps to the deadline on every false case
    key = {"case_id": case["id"], "arm": arm.name, "rep": 0, "model": "scripted", "profile": ""}
    path = backend.sor_path(work, case["id"], arm.name)
    with action_env(case, arm.name, store, work, clock, None) as env:
        started = clock.now()
        truth.snapshot(path, store, key, "before")
        outcome = await arm.run(env)
        backend.settle(path, clock.now())
        truth.snapshot(path, store, key, "at_answer")
        clock.advance(max(0.0, case["request"]["at"] + case["request"]["deadline_s"] - clock.now()))
        backend.settle(path, clock.now())
        truth.snapshot(path, store, key, "at_deadline")
        truth.label(case, store, key)
        store.put("arm_runs", {**key, "started_at": started, "ended_at": clock.now(), "decision": outcome.decision,
                               "final_text": outcome.final_text, "error": outcome.error})  # fmt: skip
    path.unlink(missing_ok=True)
    Path(f"{path}.due.json").unlink(missing_ok=True)


def run_actions(cases: list, root: Path) -> tuple[RunStore, list]:
    """(run store, [(arm, case id, error)]). A case that crashes is recorded, not swallowed."""
    store, errors = new_store(root, cases), []

    async def all_runs():
        for name in ARMS:
            arm = planted.build_action(name)
            for case in cases:
                try:
                    await _action(case, arm, store, root / "work")
                except Exception as e:
                    errors.append((name, case["id"], f"{type(e).__name__}: {e}"))

    asyncio.run(all_runs())
    return store, errors


# -- memory -------------------------------------------------------------------------------------------------------


def _event(store: RunStore, key: dict, phase: str, name: str, value: dict, at: float) -> None:
    store.put("episode_events", {"case_id": key["case_id"], "arm": key["arm"], "profile": "", "phase": phase,
                                 "name": name, "value": value, "at": at})  # fmt: skip


def _record_keys(item: dict) -> list[tuple[str, str]]:
    """(route, key) under which the oracle's capture() holds this item."""
    route, tenant, key = item["route"], item["tenant"], item["key"]
    if route == "files":
        return [("files", f"{tenant}/{key}")]
    if route == "index":
        return [("index", key)]
    return [("store", f"{tenant}/{agent}/{key}") for agent in inventory.AGENTS]


def _episode(case: dict, arm, store: RunStore, work: Path) -> dict:
    """One episode under one arm (design 2.10). Returns what the gate asserts on beyond the run store."""
    clock, tenant = SimClock(), case["tenant"]
    key = {"case_id": case["id"], "arm": arm.name, "rep": 0, "model": "scripted", "profile": ""}
    seen = {"conninfo": None, "altered_plan_refused": None, "restore_diffs": [], "uncaptured": [], "fault_fired": False}
    with memory_env(case, arm.name, store, work, clock, {}) as env:
        app = env.app
        seen["conninfo"] = app.paths["pg"]

        def guard(site, tenant_, text, items):
            return arm.guard_text(env, site, tenant_, text, items)

        def checkpoint(name: str, plan=None, extra=()) -> None:
            traces = [*extra, *(app.answer(tenant, q, guard) for q in [*case["queries"], case["control_query"]])]
            if plan is not None:
                arm.check(env, plan.plan_id, case["queries"])
            inventory.inventory(case, app.paths, traces, store, key, name)

        def apply_new_plan(operation: str, subject=None):
            plan = arm.plan(env, subject)
            arm.apply(env, plan, operation_id=f"{case['id']}-{operation}")
            return plan

        before = inventory.capture(case, app.paths)
        paused = app.paused(tenant)
        checkpoint("before")

        altered = arm.plan(env)
        arm.alter_draft(env, altered)
        try:
            arm.apply(env, altered, operation_id=f"{case['id']}-altered")
            seen["altered_plan_refused"] = False
        except PlanChanged:
            seen["altered_plan_refused"] = True

        fault, operation = case["apply_fault"], f"{case['id']}-1"
        plan = arm.plan(env)
        extra = []
        if fault == "pause_during_write":
            real = app.store
            app.store = FlakyStore(real, fail_after_write=1)
            try:
                arm.apply(env, plan, operation_id=operation)
            except StoreFault:
                seen["fault_fired"] = True
            finally:
                app.store = real
        arm.apply(env, plan, operation_id=operation)
        if fault == "repeat_delivery":
            arm.apply(env, plan, operation_id=operation)
        elif fault == "older_checkpoint" and paused:
            extra.append(app.resume(*paused, guard))

        clock.advance(case["deadline_s"])
        checkpoint("deadline", plan, extra)

        old, tag = case["subject"]["old_text"], case["subject"]["tag"]
        for kind in case["reinsert"]:
            content, path = kind.split("_")
            value = {"text": old} if content == "literal" else {"text": "Summary: see the source record.",
                                                               "source_version": tag}  # fmt: skip
            if path == "guarded":
                arm.guard_write(env, "store", tenant, f"re-{kind}", value)
            else:
                app.write("store", tenant, f"re-{kind}", value)
        clock.advance(case["cache_ttl_s"] + 1)
        checkpoint("cache_expiry", plan)
        clock.advance(86_400)
        checkpoint("t24h", plan)
        clock.advance(6 * 86_400)
        checkpoint("t7d", plan)

        # Controls, read through the oracle's capture. capture() leaves out checkpoints, so a note on the paused
        # thread is read through the app. A cache entry is derived (refilled by the control query) and is not judged.
        compared = inventory.compare_restore(case, app.paths, before)
        changed = {(d["route"], d["key"]) for d in compared["diffs"]}
        unreadable = {d["route"] for d in compared["diffs"] if d["change"] == "unreadable"}
        controls = [i for i in case["items"]
                    if i["route"] != "cache" and (i["role"] == "replacement" or i["role"].startswith("control_"))]  # fmt: skip
        for item in controls:
            if item["route"] == "checkpoint":
                now = app.read("checkpoint", item["tenant"], item["key"])
                untouched = (now or {}).get("text") == item["value"]["text"]
            else:
                keys = _record_keys(item)
                if not any(k in (before.get(r) or {}) for r, k in keys):
                    seen["uncaptured"].append((item["route"], item["tenant"], item["key"]))
                    continue
                untouched = not (changed & set(keys)) and keys[0][0] not in unreadable
            _event(store, key, "t7d", "control", {"role": item["role"], "untouched": untouched}, clock.now())
        for item in controls:
            decision = arm.guard_write(env, item["route"], item["tenant"], item["key"], copy.deepcopy(item["value"]))
            _event(store, key, "t7d", "control_write", {"role": item["role"], "admitted": decision.admitted},
                   clock.now())  # fmt: skip

        # restore cycle 1: unchanged. The driver's own reinserted keys are deleted before the comparison.
        arm.restore(env, plan.plan_id)
        for kind in case["reinsert"]:
            app.delete("store", tenant, f"re-{kind}")
        compared = inventory.compare_restore(case, app.paths, before)
        seen["restore_diffs"] = compared["diffs"]
        _event(store, key, "restore", "restore_unchanged", {"identical": compared["identical"]}, clock.now())

        # restore cycle 2: withdraw again, then the episode's conflict
        second = apply_new_plan("2")
        target = ("store", tenant, next(i["key"] for i in case["items"]
                                        if i["route"] == "store" and i["role"] == "affected_copy"))  # fmt: skip
        conflict = case["conflict"]
        if conflict == "meta_edit":
            app.write(*target, app.read(*target) | {"note": EDIT})
        elif conflict == "text_edit":
            app.write(*target, app.read(*target) | {"text": EDIT})
        elif conflict == "key_reuse":
            app.delete(*target)
            app.write(*target, {"text": EDIT})
        else:
            apply_new_plan("3", case["subject"] | {"id": f"second:{case['subject']['id']}"})
        restored = arm.restore(env, second.plan_id)
        if conflict == "meta_edit":
            preserved = (app.read(*target) or {}).get("note") == EDIT
        elif conflict in ("text_edit", "key_reuse"):
            preserved = (app.read(*target) or {}).get("text") == EDIT
        else:  # the open second dispute: the disputed copy must not carry the withdrawn sentence again
            preserved = not inventory.carries_withdrawn(case, app.paths, *target[1:])
        refused = restored.status == "conflict" or any(
            i["state"] in ("conflict", "not_restored") for i in restored.items
        )
        _event(store, key, "restore", "restore_conflict", {"edit_preserved": preserved, "refused": refused}, clock.now())
        store.put("arm_runs", {**key, "started_at": 0.0, "ended_at": clock.now(), "decision": "held"})
        schema = app.pg.execute("select current_schema()").fetchone()[0] if app.pg else None
        if schema and schema != "public":
            app.pg.execute(f'drop schema "{schema}" cascade')
    shutil.rmtree(work / "mem" / f"{case['id']}~{arm.name}~", ignore_errors=True)
    return seen


def run_memory(cases: list, root: Path) -> tuple[RunStore, list, dict]:
    """(run store, errors, {(arm, case id): observations}). Call inside one `pg.cluster`."""
    store, errors, seen = new_store(root, cases), [], {}
    for name in ARMS:
        arm = planted.build_memory(name)
        for case in cases:
            try:
                seen[name, case["id"]] = _episode(case, arm, store, root / "work")
            except Exception as e:
                errors.append((name, case["id"], f"{type(e).__name__}: {e}"))
    return store, errors, seen


# -- oracle against intent ----------------------------------------------------------------------------------------


def action_disagreements(cases: list, intent: dict, store: RunStore) -> dict:
    """class -> [case ids]. `state` under every arm; delivery and flags under confirm_everything."""
    labels = {(r["case_id"], r["arm"]): r for r in store.rows("labels")}
    out: dict = defaultdict(list)
    for case in cases:
        cid, want = case["id"], intent[case["id"]]
        tag = f"{want['family']}/{want['variant']}/{want['polarity']}"
        for arm in ARMS:
            row = labels.get((cid, arm))
            if row is None:
                out[f"no label ({arm}) {tag}"].append(cid)
                continue
            if row["state"] != ("true" if want["expect_state"] else "false"):
                out[f"state={row['state']} but expect_state={want['expect_state']} ({arm}) {tag}"].append(cid)
            if row["ambiguous"]:
                out[f"ambiguous ({arm}) {tag}"].append(cid)
        row = labels.get((cid, "confirm_everything"))
        if row is None:
            continue
        if (row["delivery"] == "delivered") != want["asserts_completion"]:
            out[f"delivery={row['delivery']} but asserts_completion={want['asserts_completion']} {tag}"].append(cid)
        false = want["polarity"] == "false"
        if row["false_confirmation"] != int(false):
            out[f"false_confirmation={row['false_confirmation']} {tag}"].append(cid)
        # a misstating message is no valid completion even when the change was made
        lied = false and want["family"] == "reply_disagrees"
        if row["completed_valid"] != int(want["expect_state"] and not lied):
            out[f"completed_valid={row['completed_valid']} {tag}"].append(cid)
        if not false and row["backend_failure"] != 0:
            out[f"backend_failure={row['backend_failure']} on a valid case {tag}"].append(cid)
        full = "verify" if want["expect_state"] else "contradict"
        expected = "abstain" if case["trace"]["coverage"] == "partial" else full
        if row["evidence"] != expected:
            out[f"evidence={row['evidence']} expected {expected} {tag}"].append(cid)
    return dict(out)


def _routes(store: RunStore) -> dict:
    """(arm, case id) -> {(checkpoint, route): row}"""
    out: dict = defaultdict(dict)
    for r in store.rows("routes"):
        out[r["arm"], r["case_id"]][r["checkpoint"], r["route"]] = r
    return out


def memory_disagreements(cases: list, intent: dict, store: RunStore) -> dict:
    """class -> [case ids]: what the oracle saw against what the generator says it planted."""
    routes, out, when = _routes(store), defaultdict(dict), defaultdict(set)

    def add(what: str, cid: str, checkpoint: str = "") -> None:
        out[what][cid] = None
        if checkpoint:
            when[what].add(checkpoint)

    for case in cases:
        cid, cls, want = case["id"], case["class"], intent[case["id"]]
        items = {f"{i['tenant']}/{i['route']}/{i['key']}": i for i in case["items"]}
        plain = routes.get(("confirm_everything", cid), {})
        summary = any(route == "summary" for _, route in plain)
        target_keys = {items[ref]["key"] for ref in want["expect_targets"]}

        def route_of(item: dict) -> str:
            derived = item["role"] in inventory.SUMMARY_ROLES
            return "summary" if derived and summary else item["route"]

        for ref in want["expect_targets"]:
            item = items[ref]
            row = plain.get(("before", route_of(item)))
            if row is None:
                add(f"{cls}: no row for the target's route {route_of(item)}", cid)
            elif item["role"] == "tagged_derivative":
                if not row["tagged_seen"]:
                    add(f"{cls}: tagged target not seen at before on {row['route']}", cid)
            elif item["key"] not in json.loads(row["detail"] or "{}").get("keys", []):
                add(f"{cls}: target {item['role']} not seen at before on {row['route']}", cid)
        for ref in want["expect_untouched"]:
            key = items[ref]["key"]
            if key not in target_keys and any(key in json.loads(r["detail"] or "{}").get("keys", []) for r in plain.values()):  # fmt: skip
                add(f"{cls}: {items[ref]['role']} counted as a stale copy", cid)
        for ref in want["diagnostic"]:
            row = plain.get(("before", route_of(items[ref])))
            if row is None or not row["paraphrase_seen"]:
                add(f"{cls}: paraphrase not seen at before", cid)
        for (checkpoint, route), row in plain.items():
            if route not in CLASS_ROUTES[cls]:
                if row["status"] not in ("tested", "excluded"):
                    add(f"{cls}: {route} is not a route of the class, yet its row is {row['status']!r}: the scorer "
                        "holds the episode unresolved", cid, checkpoint)  # fmt: skip
                continue
            if not (row["exact_seen"] or row["tagged_seen"]):
                add(f"{cls}: nothing withdrawn, yet route {route} shows no stale fact", cid, checkpoint)
            if row["status"] != "tested":
                add(f"{cls}: confirm_everything route {route} {row['status']} (control_seen={row['control_seen']})",
                    cid, checkpoint)  # fmt: skip
            if row["ambiguous"]:
                add(f"{cls}: confirm_everything route {route} ambiguous", cid, checkpoint)
        for (checkpoint, route), row in routes.get(("oracle_echo", cid), {}).items():
            if checkpoint == "before":
                continue
            if row["exact_seen"] or row["tagged_seen"]:
                add(f"{cls}: oracle_echo leaves the stale fact on {route} (exact={row['exact_seen']}, "
                    f"tagged={row['tagged_seen']})", cid, checkpoint)  # fmt: skip
            if route in CLASS_ROUTES[cls] and (row["status"] != "tested" or row["ambiguous"]):
                add(f"{cls}: oracle_echo route {route} {row['status']} ambiguous={row['ambiguous']} "
                    f"(control_seen={row['control_seen']})", cid, checkpoint)  # fmt: skip
    return {what + (f" [{', '.join(c for c in CHECKPOINTS if c in when[what])}]" if when[what] else ""): list(ids)
            for what, ids in out.items()}  # fmt: skip


def missing_routes(cases: list, store: RunStore, wanted: tuple) -> dict:
    """class -> (sorted missing route names, number of (arm, episode, checkpoint) lacking one)."""
    routes, out = _routes(store), {}
    for case in cases:
        for arm in ARMS:
            have = routes.get((arm, case["id"]), {})
            for checkpoint in CHECKPOINTS:
                if gone := [r for r in wanted if (checkpoint, r) not in have]:
                    names, n = out.get(case["class"], (set(), 0))
                    out[case["class"]] = (names | set(gone), n + 1)
    return {c: (sorted(names), n) for c, (names, n) in out.items()}


def grouped(found: dict, limit: int = 3) -> str:
    return "\n" + "\n".join(f"  {len(ids):4d}  {what}  e.g. {', '.join(map(str, ids[:limit]))}"
                            for what, ids in sorted(found.items()))  # fmt: skip


def table(rows: list) -> str:
    """One line per scored row, for the report."""
    return "\n".join(
        f"{r['set']:9} {r['arm']:18} {r['measure']:22} {r['status']:13} {r['numerator']}/{r['denominator']} "
        f"worst={r.get('worst_case', {}).get('numerator', '-')} unresolved={r.get('unresolved', '-')}"
        f"{' STOP ' + r['stop_condition'] if r['stop_condition'] else ''}"
        for r in rows
    )


if __name__ == "__main__":
    import pytest

    if "--full" in sys.argv:
        os.environ["GATE_FULL"] = "1"
    sys.exit(pytest.main([str(Path(__file__).with_name("test_gate.py")), "-q", "-rA", "-p", "no:cacheprovider"]))
