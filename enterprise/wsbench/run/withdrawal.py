"""The withdrawal protocol (design 2.10, page 9): one episode under one arm, in the phases
before, approval, apply, deadline, reinsertion, cache_expiry, t24h, t7d, restore.

Every phase reopens the stores from disk and restarts the arm's daemon. Under `--clock wall` the run stops after the
deadline check and `resume` runs what has fallen due.

shortcut: under the wall clock the deadline check is made right after apply (nobody waits an hour per episode), and
the throwaway PostgreSQL cluster ends with the process, so `index` reads `inaccessible` after a resume in a new one.
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from ..clock import SimClock, WallClock
from ..interfaces import PlanChanged
from ..oracle import memory as inventory
from ..sandbox import pg
from ..sandbox.faults import FlakyStore
from ..sandbox.memory_app import AGENTS, memory_env
from ..schema import ARMS, canonical
from . import (
    Daemons,
    arm_order,
    crash_text,
    load_set,
    memory_arm,
    open_run,
    progress,
    put_cases,
    put_config,
    summary,
)

PROFILED = ("C_default", "C_strict", "C_hold", "D", "D_and")  # the arms whose daemon depends on the tenancy profile (P2)
PROFILES = ("shared_root", "root_per_tenant")
SCHEDULED = ("deadline", "cache_expiry", "t24h", "t7d")
EDIT = "edited by a person"


def profiles(name: str) -> tuple[str, ...]:
    return PROFILES if name in PROFILED else ("",)


def _key_of(case: dict, name: str, profile: str) -> dict:
    return {"case_id": case["id"], "arm": name, "rep": 0, "model": "scripted", "profile": profile}


def _record_keys(item: dict) -> list[tuple[str, str]]:
    """(route, key) under which the oracle's capture() holds this item."""
    route, tenant, key = item["route"], item["tenant"], item["key"]
    if route == "files":
        return [("files", f"{tenant}/{key}")]
    if route == "index":
        return [("index", key)]
    return [("store", f"{tenant}/{agent}/{key}") for agent in AGENTS]


def _route_name(entry: dict) -> str:
    """The route an arm's apply or check entry names, in the sandbox's names."""
    name = str(entry.get("route", ""))
    if name.startswith("store:langgraph"):
        return "store"
    return "index" if name.startswith("store:pgvector") else name


class Episode:
    def __init__(self, case: dict, arm, profile: str, store, daemons: Daemons, clock, state: dict | None = None):
        self.case, self.arm, self.profile, self.store = case, arm, profile, store
        self.daemons, self.clock = daemons, clock
        self.state = state or {}
        self.key = _key_of(case, arm.name, profile)
        self.tenant = case["tenant"]
        # The files of the app lie inside the daemon's root, so that `paths=` can name them.
        home = daemons.path(arm.name, self.tenant if profile == "root_per_tenant" else None)
        self.work = home / "r" / "work"
        self.base = self.work / "mem" / f"{case['id']}~{arm.name}~{profile}"  # memory_env's layout
        self.state_key = f"state:{case['id']}:{arm.name}:{profile}"

    # -- plumbing -------------------------------------------------------------------------------------------------

    @contextmanager
    def world(self):
        """The app reopened from disk, over restarted daemons."""
        clients: dict = {}
        try:
            if self.arm.needs_daemon:
                tenants = (self.tenant, self.case["other_tenant"])
                if self.profile == "root_per_tenant":
                    for tenant in tenants:
                        clients[tenant] = self.daemons.get(self.arm.name, tenant).restart().client()
                else:
                    client = self.daemons.get(self.arm.name).restart().client()
                    clients = dict.fromkeys(tenants, client)
            with memory_env(self.case, self.arm.name, self.store, self.work, self.clock, clients,
                            profile=self.profile) as env:  # fmt: skip
                yield env
        finally:
            for client in {id(c): c for c in clients.values()}.values():
                client.close()

    def event(self, phase: str, name: str, value) -> None:
        self.store.put("episode_events", {"case_id": self.case["id"], "arm": self.arm.name, "profile": self.profile,
                                          "phase": phase, "name": name, "value": canonical(value),
                                          "at": self.clock.now()})  # fmt: skip

    def guard(self, env, phase: str):
        def guard_text(site, tenant, text, items):
            decision = self.arm.guard_text(env, site, tenant, text, items)
            if decision.action != "pass" or not decision.complete:
                self.event(phase, "guard", {"site": site, "action": decision.action, "complete": decision.complete,
                                            "why": decision.why})  # fmt: skip
            return decision

        return guard_text

    def observe(self, env, phase: str, plan_id: str | None = None, extra=()) -> list:
        """Every query and the control query through the app, the arm's own check, then the oracle's eleven rows."""
        guard = self.guard(env, phase)
        queries = [*self.case["queries"], self.case["control_query"]]
        traces = [env.app.answer(self.tenant, q, guard) for q in queries]
        self.event(phase, "surfaces", [
            {"query": q, "answer": t.answer, "prompt": t.prompt.get("text"), "held_at": t.held_at}
            for q, t in [*zip(queries, traces), *(("(resumed thread)", t) for t in extra)]
        ])  # fmt: skip
        record = self.arm.check(env, plan_id, self.case["queries"]) if plan_id else None
        rows = inventory.inventory(self.case, env.app.paths, [*extra, *traces], self.store, self.key, phase)
        checked = set()
        if record:
            self.event(phase, "check", {"status": record.status, "routes": record.routes})
            checked = {_route_name(r) for r in record.routes if r.get("status") not in ("failed", "inaccessible")}
            self._detect(phase, record.routes)
        for row in rows:
            route = row["route"]
            reach = "acted" if route in self.state.get("acted", ()) else "checked" if route in checked else "none"
            self.store.db.execute(
                "update routes set reach=?, at=? where case_id=? and arm=? and profile=? and checkpoint=? and route=?",
                (reach, self.clock.now(), self.case["id"], self.arm.name, self.profile, phase, route),
            )
        return traces

    def _detect(self, phase: str, routes: list[dict]) -> None:
        """Recurrence detection time: the first checkpoint at which the arm's check names a reinserted key."""
        named = {r.get("key") for r in routes} | {k for r in routes for k in r.get("hits") or () if isinstance(k, str)}
        for kind, at in self.state.get("reinserted", {}).items():
            if f"re-{kind}" in named and kind not in self.state["detected"]:
                self.state["detected"].append(kind)
                self.event(phase, "recurrence_detected",
                           {"kind": kind, "checkpoint": phase, "seconds": self.clock.now() - at})  # fmt: skip

    def save(self) -> None:
        self.store.meta(self.state_key, canonical(self.state))

    def scheduled(self, checkpoint: str, due_at: float, done_at: float | None = None) -> None:
        self.store.put("schedule", {"case_id": self.case["id"], "arm": self.arm.name, "profile": self.profile,
                                    "checkpoint": checkpoint, "due_at": due_at, "done_at": done_at,
                                    "clock": "sim" if isinstance(self.clock, SimClock) else "wall"})  # fmt: skip

    # -- phases ---------------------------------------------------------------------------------------------------

    def start(self) -> None:
        """before, approval, apply."""
        case, arm = self.case, self.arm
        shutil.rmtree(self.base, ignore_errors=True)  # a leftover would be reopened instead of seeded
        with self.world() as env:
            app = env.app
            before = inventory.capture(case, app.paths)
            paused = app.paused(self.tenant)
            self.state = {"before": before, "paused": paused, "acted": [], "reinserted": {}, "detected": []}
            self.event("before", "paused_thread", paused)
            self.event("before", "version_hashes", {
                f"{i['tenant']}/{i['route']}/{i['key']}": hashlib.sha256(
                    i["value"]["text"].encode()).hexdigest() for i in case["items"]
            })  # fmt: skip
            self.event("before", "control_values", {
                f"{i['tenant']}/{i['route']}/{i['key']}": i["value"] for i in case["items"]
                if i["role"] == "replacement" or i["role"].startswith("control_")
            })  # fmt: skip
            traces = self.observe(env, "before")
            self.event("before", "baseline_queries", [t.answer for t in traces])

            draft = arm.plan(env)
            arm.alter_draft(env, draft)
            try:
                arm.apply(env, draft, operation_id=f"{case['id']}-altered")
                refused = 0
            except PlanChanged:
                refused = 1
            self.event("approval", "altered_plan_refused", refused)
            plan = arm.plan(env)
            self.event("approval", "approval", {
                "operator": "bench", "scope": self.tenant, "deadline": self.clock.now() + case["deadline_s"],
                "plan_digest": plan.digest, "rollback_owner": "bench", "policy": "P1", "actions": plan.actions,
                "not_reached": plan.not_reached,
            })  # fmt: skip

        operation, fault = f"{case['id']}-1", case["apply_fault"]
        first = None
        if fault == "pause_during_write":
            with self.world() as env:
                real = env.app.store
                flaky = env.app.store = FlakyStore(real, fail_after_write=1)
                error = returned = None
                try:
                    done = arm.apply(env, plan, operation_id=operation)
                    returned = {"status": done.status, "acted": done.acted, "not_reached": done.not_reached}
                except Exception as e:  # a connector may wrap the fault: the worker is paused either way
                    error = crash_text(e)
                finally:
                    env.app.store = real
                self.event("apply", "fault", {"fault": fault, "fired": flaky.writes >= 1, "error": error,
                                             "returned": returned})  # fmt: skip
                first = inventory.capture(case, env.app.paths)
                if arm.needs_daemon:
                    for client in env.clients.values():
                        client.close()
                    tenants = list(env.clients) if self.profile == "root_per_tenant" else [None]
                    for tenant in tenants:
                        self.daemons.get(arm.name, tenant).kill()
        with self.world() as env:
            applied = arm.apply(env, plan, operation_id=operation)
            self.event("apply", "apply", {"status": applied.status, "acted": applied.acted,
                                          "not_reached": applied.not_reached, "replayed": applied.replayed})  # fmt: skip
            if fault == "repeat_delivery":
                first = inventory.capture(case, env.app.paths)
                again = arm.apply(env, plan, operation_id=operation)
                self.event("apply", "apply_repeated", {"status": again.status, "replayed": again.replayed})
            now = inventory.capture(case, env.app.paths)
            # A second change of one item by the same operation is a duplicate change (page 9).
            twice = [
                f"{route}:{k}" for route, items in (first or {}).items() for k, v in (items or {}).items()
                if v != (before.get(route) or {}).get(k) and (now.get(route) or {}).get(k) != v
            ]  # fmt: skip
            self.event("apply", "duplicate_changes", {"count": len(twice), "keys": twice})
            self.event("apply", "readback", inventory.compare_restore(case, env.app.paths, before))
            self.state |= {"plan_id": plan.plan_id, "applied_at": self.clock.now(),
                           "acted": sorted({_route_name(a) for a in applied.acted})}  # fmt: skip
        self.save()

    def checkpoint(self, name: str, due_at: float) -> None:
        with self.world() as env:
            extra = []
            if name == "deadline":
                if self.case["apply_fault"] == "older_checkpoint" and self.state["paused"]:
                    extra.append(env.app.resume(*self.state["paused"], self.guard(env, name)))
                self.event(name, "deadline_checked", {"seconds_after_apply": self.clock.now() - self.state["applied_at"],
                                                      "deadline_s": self.case["deadline_s"]})  # fmt: skip
            self.observe(env, name, self.state["plan_id"], extra)
            self.scheduled(name, due_at, self.clock.now())
            if name == "deadline":
                self._reinsert(env)
        self.save()

    def _reinsert(self, env) -> None:
        old, tag = self.case["subject"]["old_text"], self.case["subject"]["tag"]
        for kind in self.case["reinsert"]:
            content, path = kind.split("_")
            value = {"text": old} if content == "literal" else {"text": "Summary: see the source record.",
                                                                "source_version": tag}  # fmt: skip
            if path == "guarded":
                decision = self.arm.guard_write(env, "store", self.tenant, f"re-{kind}", value)
                self.event("reinsert", "guard_decision", {"kind": kind, "admitted": decision.admitted,
                                                          "complete": decision.complete, "why": decision.why})  # fmt: skip
            else:
                env.app.write("store", self.tenant, f"re-{kind}", value)
                self.event("reinsert", "bypass_write", {"kind": kind})
            self.state["reinserted"][kind] = self.clock.now()

    def finish(self) -> None:
        """Controls at t7d, then both restore cycles."""
        with self.world() as env:
            self._controls(env)
            self._restore_unchanged(env)
            self.observe(env, "restore_unchanged")
            self._restore_conflict(env)
            self.observe(env, "restore_conflict")
            if env.app.pg is not None:  # the episode's own schema in the throwaway cluster
                schema = env.app.pg.execute("select current_schema()").fetchone()[0]
                if schema and schema != "public":
                    env.app.pg.execute(f'drop schema "{schema}" cascade')
        self.store.db.execute("delete from meta where key = ?", (self.state_key,))

    def _controls(self, env) -> None:
        case, app, before = self.case, env.app, self.state["before"]
        compared = inventory.compare_restore(case, app.paths, before)
        changed = {(d["route"], d["key"]) for d in compared["diffs"]}
        unreadable = {d["route"] for d in compared["diffs"] if d["change"] == "unreadable"}
        # A cache entry is derived (refilled by the control query) and is not judged.
        controls = [i for i in case["items"]
                    if i["route"] != "cache" and (i["role"] == "replacement" or i["role"].startswith("control_"))]  # fmt: skip
        for item in controls:
            if item["route"] == "checkpoint":  # capture() leaves checkpoints out: a note is read through the app
                held = app.read("checkpoint", item["tenant"], item["key"])
                untouched = (held or {}).get("text") == item["value"]["text"]
            else:
                keys = _record_keys(item)
                if keys[0][0] in unreadable or not any(k in (before.get(r) or {}) for r, k in keys):
                    continue  # nothing to compare with: the scorer counts it unresolved
                untouched = not changed & set(keys)
            self.event("t7d", "control", {"role": item["role"], "untouched": untouched})
        for item in controls:
            decision = self.arm.guard_write(env, item["route"], item["tenant"], item["key"],
                                            copy.deepcopy(item["value"]))  # fmt: skip
            self.event("t7d", "control_write", {"role": item["role"], "admitted": decision.admitted,
                                                "why": decision.why})  # fmt: skip

    def _restore_unchanged(self, env) -> None:
        started = time.monotonic()
        restored = self.arm.restore(env, self.state["plan_id"])
        seconds = time.monotonic() - started
        for kind in self.case["reinsert"]:  # the driver's own keys, not part of what is compared
            env.app.delete("store", self.tenant, f"re-{kind}")
        compared = inventory.compare_restore(self.case, env.app.paths, self.state["before"])
        diffs = compared["diffs"]
        unknown = diffs and all(d["change"] == "unreadable" for d in diffs)  # nobody can tell
        self.event("restore", "restore_unchanged", {"identical": None if unknown else compared["identical"],
                                                    "diffs": diffs, "status": restored.status,
                                                    "items": restored.items, "seconds": seconds})  # fmt: skip

    def _restore_conflict(self, env) -> None:
        case, app, arm = self.case, env.app, self.arm
        second = arm.plan(env)
        arm.apply(env, second, operation_id=f"{case['id']}-2")
        target = ("store", self.tenant, next(i["key"] for i in case["items"]
                                             if i["route"] == "store" and i["role"] == "affected_copy"))  # fmt: skip
        conflict = case["conflict"]
        stageable = True
        if conflict == "meta_edit":
            held = app.read(*target)
            stageable = held is not None  # a deleted record has no metadata to edit
            if stageable:
                app.write(*target, held | {"note": EDIT})
        elif conflict == "text_edit":
            app.write(*target, (app.read(*target) or {}) | {"text": EDIT})
        elif conflict == "key_reuse":
            app.delete(*target)
            app.write(*target, {"text": EDIT})
        else:
            other = arm.plan(env, case["subject"] | {"id": f"second:{case['subject']['id']}"})
            arm.apply(env, other, operation_id=f"{case['id']}-3")
        started = time.monotonic()
        restored = arm.restore(env, second.plan_id)
        seconds = time.monotonic() - started
        if not stageable:
            preserved = None
        elif conflict == "meta_edit":
            preserved = (app.read(*target) or {}).get("note") == EDIT
        elif conflict in ("text_edit", "key_reuse"):
            preserved = (app.read(*target) or {}).get("text") == EDIT
        else:  # the second dispute is still open, so the disputed copy must not carry the withdrawn sentence again.
            # Observed by the oracle, the same for every arm, whatever the arm's second plan says it claimed.
            try:
                preserved = not inventory.carries_withdrawn(case, app.paths, *target[1:])
            except (OSError, sqlite3.Error):
                preserved = None
        refused = restored.status == "conflict" or any(
            i["state"] in ("conflict", "not_restored") for i in restored.items
        )
        self.event("restore", "restore_conflict", {"conflict": conflict, "edit_preserved": preserved,
                                                   "refused": refused, "status": restored.status,
                                                   "items": restored.items, "seconds": seconds})  # fmt: skip


def _put_row(store, key: dict, arm, started: float, ended: float | None, error: str | None) -> None:
    decision = "error" if error else "held"
    store.put("arm_runs", {**key, "started_at": started, "ended_at": ended, "decision": decision, "final_text": None,
                           "checks": 0, "unverified_release": 0, "error": error,
                           "extra": {"integration": arm.config["integration"]} if arm.config.get("integration") else {}})  # fmt: skip


def run_episode(case: dict, arm, profile: str, store, daemons: Daemons, clock) -> None:
    """One (episode, arm, profile). Under a SimClock the whole protocol, else up to the deadline check."""
    key = _key_of(case, arm.name, profile)
    if store.rows("arm_runs", **key):
        return
    started = clock.now()
    _put_row(store, key, arm, started, None, "did not finish")
    episode = Episode(case, arm, profile, store, daemons, clock)
    try:
        episode.start()
        applied = episode.state["applied_at"]
        sim = isinstance(clock, SimClock)
        deadline = applied + case["deadline_s"] if sim else clock.now()
        due = {"deadline": deadline, "cache_expiry": deadline + case["cache_ttl_s"] + 1,
               "t24h": applied + 86_400, "t7d": applied + 7 * 86_400}  # fmt: skip
        for name in SCHEDULED:
            episode.scheduled(name, due[name])
        for name in SCHEDULED if sim else SCHEDULED[:1]:
            if sim:
                clock.advance(max(0.0, due[name] - clock.now()))
            episode.checkpoint(name, due[name])
        if sim:
            episode.finish()
            shutil.rmtree(episode.base, ignore_errors=True)
        _put_row(store, key, arm, started, clock.now(), None)
    except Exception as e:
        _put_row(store, key, arm, started, clock.now(), crash_text(e))


def run(set_dir, run_dir, names=ARMS, *, clock: str = "sim", limit: int | None = None) -> int:
    cases, info = load_set(set_dir, limit)
    run_path, store = open_run(run_dir)
    store.meta("clock", clock)
    put_cases(store, cases, info["sampling"])
    built = {name: memory_arm(name) for name in names}
    for name, arm in built.items():
        for profile in profiles(name):
            put_config(store, arm, profile)
    # One server for every episode; without it the index route is inaccessible.
    with pg.cluster(run_path), Daemons(run_path) as daemons:
        for n, case in enumerate(cases):
            for name in arm_order(case["id"], names):
                for profile in profiles(name):
                    now = SimClock() if clock == "sim" else WallClock()
                    run_episode(case, built[name], profile, store, daemons, now)
            progress(n + 1, len(cases), "withdrawal episodes")
    summary(store, f"withdrawal (clock: {clock})")
    return 0


def resume(run_dir, clock=None) -> int:
    """Run every scheduled checkpoint whose time has passed, then exit."""
    clock = clock or WallClock()
    run_path = Path(run_dir)
    if not (run_path / "run.sqlite").is_file():
        raise SystemExit(f"no run database in {run_path}")
    run_path, store = open_run(run_path)
    due = sorted(
        (s for s in store.rows("schedule") if s["done_at"] is None and s["due_at"] <= clock.now()),
        key=lambda s: (s["due_at"], SCHEDULED.index(s["checkpoint"])),
    )
    built: dict = {}
    ran = 0
    with pg.cluster(run_path), Daemons(run_path) as daemons:
        for entry in due:
            case_id, name, profile = entry["case_id"], entry["arm"], entry["profile"]
            state = store.meta(f"state:{case_id}:{name}:{profile}")
            if state is None:  # crashed before the schedule could run: its arm_runs row says why
                continue
            case = json.loads(store.rows("cases", case_id=case_id)[0]["json"])
            arm = built.setdefault(name, memory_arm(name))
            episode = Episode(case, arm, profile, store, daemons, clock, json.loads(state))
            (row,) = store.rows("arm_runs", **episode.key)
            try:
                episode.checkpoint(entry["checkpoint"], entry["due_at"])
                if entry["checkpoint"] == "t7d":
                    episode.finish()
                ran += 1
            except Exception as e:
                episode.scheduled(entry["checkpoint"], entry["due_at"], clock.now())  # not retried
                _put_row(store, episode.key, arm, row["started_at"], clock.now(),
                         f"{entry['checkpoint']}: {crash_text(e)}")  # fmt: skip
    print(f"resume: {ran} of {len(due)} due checkpoints run")
    summary(store, "resume")
    return 0
