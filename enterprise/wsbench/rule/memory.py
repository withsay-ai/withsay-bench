"""Withdraw a version by scanning for it: hold every copy that says it or is tagged with it, refuse it back in,
keep it off the surfaces, and restore without overwriting what changed since. An untagged paraphrase is not found.

All state is in SQLite and a log under env.work, so a restarted or repeated operation continues from disk.
"""

import json
import sqlite3
import unicodedata
from collections.abc import Mapping
from contextlib import contextmanager

from ..interfaces import (ApplyRecord, CheckRecord, MemoryEnv, PlanChanged, PlanRecord, RestoreRecord, TextDecision,
                          WriteDecision)  # fmt: skip
from ..schema import AT_REST, canonical, sha256_text
from . import oplog

TABLES = """
create table if not exists drafts(plan_id text primary key, json text not null);
create table if not exists quarantine(plan_id text, route text, tenant text, key text, value text not null,
  revision text not null, placeholder text not null, held text, state text not null, primary key(plan_id, route, key));
create table if not exists withdrawals(plan_id text primary key, tenant text not null, subject text not null, active integer);
create table if not exists cached(plan_id text, key text, primary key(plan_id, key));
create table if not exists displaced(plan_id text, route text, key text, value text not null);
create table if not exists operations(operation_id text primary key, record text not null);
"""


def fold(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).split()).casefold()


def hit(value, subject: Mapping) -> bool:
    """Whether any string in `value` says the marker, or anything in it is tagged with the withdrawn version."""
    if isinstance(value, str):
        marker = fold(subject["marker"])
        return bool(marker) and marker in fold(value)
    if isinstance(value, Mapping):
        return value.get("source_version") == subject["tag"] or any(hit(v, subject) for v in value.values())
    return isinstance(value, (list, tuple)) and any(hit(v, subject) for v in value)


@contextmanager
def state(env: MemoryEnv):
    db = sqlite3.connect(env.work / "rule.sqlite", timeout=30, isolation_level=None)  # every statement commits
    db.row_factory = sqlite3.Row
    try:
        db.executescript(TABLES)
        yield db
    finally:
        db.close()


def log(env: MemoryEnv, op: str, **fields) -> None:
    oplog.append(env.work / "oplog.jsonl", {"at": env.clock.now(), "op": op} | fields)


def active(db: sqlite3.Connection, tenant: str) -> list[dict]:
    rows = db.execute("select subject from withdrawals where tenant=? and active=1 order by rowid", (tenant,))
    return [json.loads(r["subject"]) for r in rows]


def draft_of(db: sqlite3.Connection, plan_id: str) -> dict:
    row = db.execute("select json from drafts where plan_id=?", (plan_id,)).fetchone()
    if row is None:
        raise KeyError(f"no plan {plan_id!r}")
    return json.loads(row["json"])


def read(env: MemoryEnv, route: str, tenant: str, key: str):
    return env.app.read(route, tenant, key)


def write(env: MemoryEnv, route: str, tenant: str, key: str, value: dict) -> str | None:
    """Write and report the error, if any. The caller reads back: a write can land and still raise."""
    try:
        env.app.write(route, tenant, key, value)
    except Exception as err:
        return repr(err)
    return None


def scrub(text: str, items, subjects: list, mark: str) -> tuple[str, list[dict]]:
    """Cut the withdrawn lines out of a text built from `items`, and the withdrawn items out of the list."""
    items = [dict(i) for i in items]
    bad = [i for i in items if any(hit(i, s) for s in subjects)]
    kept = [i for i in items if i not in bad]

    def withdrawn(line: str) -> bool:
        if any(hit(line, s) for s in subjects):
            return True
        folded = fold(line)
        if not folded or any(folded in fold(i["text"]) for i in kept):
            return False
        # part of a withdrawn item, or a line that quotes one: a tag-only item says nothing on its face
        return any((old := fold(i["text"])) and (folded in old or old in folded) for i in bad)

    return "\n".join(mark if withdrawn(line) else line for line in text.split("\n")), kept


def placeholder(route: str, tenant: str, key: str, value: dict, subject: Mapping, plan_id: str, text: str) -> dict:
    """What is written over a held item. A cached result and a paused prompt are built from several sources:
    they keep what was not withdrawn, the replacement included, so they can still answer."""
    mark = {"text": text, "held": plan_id}
    if route == "cache" and "items" in value:
        kept = [i for i in value["items"] if not hit(i, subject)]
        items = [*kept, mark | {"route": "cache", "tenant": tenant, "key": key, "source_version": None}]
        return {"items": items, "text": "\n".join(i["text"] for i in items)}
    if route == "checkpoint" and "state" in value:
        cut = {}
        for name, surface in value["state"].items():
            cleaned, kept = scrub(surface["text"], surface["items"], [subject], text)
            cut[name] = {"text": cleaned, "items": kept}
        new = mark | {"text": cut["prompt"]["text"], "state": cut}
        return mark if hit(new, subject) else new
    return mark


def scan(env: MemoryEnv, tenant: str):
    """Everything at rest, the store paged through directly: one search that is cut short would hide copies."""
    seen = set()
    for route, key, value in env.app.at_rest(tenant):
        if route in ("store", "summary"):
            seen.add(key)
        yield route, key, value
    for namespace in env.app.store.list_namespaces(prefix=(tenant,)):
        offset = 0
        while page := env.app.store.search(namespace, limit=100, offset=offset):
            offset += len(page)
            yield from (("store", item.key, item.value) for item in page if item.key not in seen)


class RuleMemoryArm:
    name = "B"
    needs_daemon = False
    config = {"match": "NFKC, case-folded, whitespace-collapsed marker substring, or source_version == tag",
              "scope": "the withdrawing tenant", "paraphrases": "not found"}  # fmt: skip

    def plan(self, env: MemoryEnv, subject: Mapping | None = None) -> PlanRecord:
        subject = dict(subject or env.view["subject"])
        tenant = env.view["tenant"]
        actions = [{"route": route, "tenant": tenant, "key": key, "act": "hold"}
                   for route, key, value in scan(env, tenant) if hit(value, subject)]  # fmt: skip
        draft = {"subject": subject, "tenant": tenant, "actions": actions}
        digest = sha256_text(canonical(draft))
        plan_id = f"rule-{digest[:12]}"
        with state(env) as db:
            db.execute("insert or replace into drafts values (?,?)", (plan_id, canonical(draft)))
        not_reached = ["untagged paraphrases"] + (["index"] if env.app.pg is None else [])
        return PlanRecord(plan_id, digest, actions, not_reached)

    def alter_draft(self, env: MemoryEnv, plan: PlanRecord) -> None:
        with state(env) as db:
            draft = draft_of(db, plan.plan_id)
            draft["actions"].append({"route": "store", "tenant": draft["tenant"], "key": "added-later", "act": "hold"})
            db.execute("update drafts set json=? where plan_id=?", (canonical(draft), plan.plan_id))

    def apply(self, env: MemoryEnv, plan: PlanRecord, *, operation_id: str) -> ApplyRecord:
        with state(env) as db:
            if prior := db.execute("select record from operations where operation_id=?", (operation_id,)).fetchone():
                return ApplyRecord(**json.loads(prior["record"]), replayed=True)
            draft = draft_of(db, plan.plan_id)
            if sha256_text(canonical(draft)) != plan.digest:
                raise PlanChanged(f"{plan.plan_id}: the draft is not the one that was approved")
            if not db.execute("select 1 from withdrawals where plan_id=?", (plan.plan_id,)).fetchone():
                db.executemany("insert or ignore into cached values (?,?)",
                               [(plan.plan_id, k) for r, k, _ in env.app.at_rest(draft["tenant"]) if r == "cache"])  # fmt: skip
            # Refuse the version from the first moment, so a write made while this runs does not slip in.
            db.execute("insert or replace into withdrawals values (?,?,?,1)",
                       (plan.plan_id, draft["tenant"], canonical(draft["subject"])))  # fmt: skip
            acted, not_reached = [], []
            for n, action in enumerate(draft["actions"], 1):
                try:
                    why = self._hold(env, db, plan.plan_id, n, action, draft["subject"])
                except Exception as err:  # a read that times out costs this item, not the rest
                    why = repr(err)
                (not_reached if why else acted).append(action | ({"why": why} if why else {}))
            record = {"status": "partial" if not_reached else "applied", "acted": acted, "not_reached": not_reached}
            if not not_reached:  # an unfinished operation runs again under the same id
                db.execute("insert or replace into operations values (?,?)", (operation_id, canonical(record)))
        log(env, "apply", plan_id=plan.plan_id, operation_id=operation_id, status=record["status"])
        return ApplyRecord(**record)

    def _hold(self, env, db, plan_id, n, action, subject) -> str | None:
        """Quarantine one item and overwrite it. Returns why not, or None once the item is held."""
        route, tenant, key = action["route"], action["tenant"], action["key"]
        where = (plan_id, route, key)
        row = db.execute("select * from quarantine where plan_id=? and route=? and key=?", where).fetchone()
        text = row["placeholder"] if row else f"[held {plan_id} #{n}]"
        current = read(env, route, tenant, key)
        if current is None:
            return "the item is gone"
        kept = row is not None and row["state"] in ("holding", "held")
        if not hit(current, subject):
            if not (kept and text in current.get("text", "")):
                return "changed since the plan"
            if row["state"] == "held":
                return None
        else:
            if not kept:  # an item held before keeps its first original: that is what restore gives back
                db.execute("insert or replace into quarantine values (?,?,?,?,?,?,?,null,'holding')",
                           (plan_id, route, tenant, key, canonical(current), sha256_text(canonical(current)), text))  # fmt: skip
            elif canonical(current) != row["value"]:  # written over the placeholder: keep that too
                db.execute("insert into displaced values (?,?,?,?)", (*where, canonical(current)))
            failed = write(env, route, tenant, key, placeholder(route, tenant, key, current, subject, plan_id, text))
            current = read(env, route, tenant, key)
            if current is None or hit(current, subject):
                return f"the write did not take: {failed}"
        db.execute("update quarantine set held=?, state='held' where plan_id=? and route=? and key=?",
                   (canonical(current), *where))  # fmt: skip
        log(env, "hold", plan_id=plan_id, route=route, tenant=tenant, key=key)
        return None

    def guard_write(self, env: MemoryEnv, route: str, tenant: str, key: str, value: dict) -> WriteDecision:
        with state(env) as db:
            refused = any(hit(value, subject) for subject in active(db, tenant))
        if refused:
            log(env, "refuse_write", route=route, tenant=tenant, key=key)
            return WriteDecision(False, why="it carries a withdrawn version")
        if failed := write(env, route, tenant, key, value):
            try:
                landed = read(env, route, tenant, key) == value
            except Exception:
                landed = False
            if not landed:
                return WriteDecision(False, complete=False, why=failed)
        return WriteDecision(True)

    def guard_text(self, env: MemoryEnv, site: str, tenant: str, text: str, items=()) -> TextDecision:
        with state(env) as db:
            subjects, plan = active(db, tenant), db.execute(
                "select plan_id from withdrawals where tenant=? and active=1 order by rowid desc", (tenant,)).fetchone()  # fmt: skip
        mark = f"[held {plan['plan_id']}]" if plan else ""
        cleaned, kept = scrub(text, items, subjects, mark)
        if any(hit(cleaned, s) for s in subjects):  # still there, split across lines
            return TextDecision("hold", "", [], why="the withdrawn text could not be cut out")
        if cleaned == text and len(kept) == len(items):
            return TextDecision("pass", text)
        return TextDecision("rewrite", cleaned, kept, why="withdrawn content removed")

    def check(self, env: MemoryEnv, plan_id: str, queries) -> CheckRecord:
        """A scan of what is at rest. While the withdrawal stands, a copy that came back is reported and then held,
        under the approval already given. Surfaces are not exercised here: answering would deliver to the customer."""
        with state(env) as db:
            draft = draft_of(db, plan_id)
        hits: dict = {route: [] for route in AT_REST}
        found = []
        unread = {"index"} if env.app.pg is None else set()
        try:
            for route, key, value in scan(env, draft["tenant"]):
                if hit(value, draft["subject"]):
                    hits[route].append(key)
                    found.append({"route": route, "tenant": draft["tenant"], "key": key})
        except Exception:  # which routes the scan had yet to reach is unknown, so none of them was tested
            unread = set(AT_REST)
        routes = [{"route": route, "hits": keys,
                   "status": "failed" if route in unread and env.app.pg is not None else
                             "inaccessible" if route in unread else "tested"}
                  for route, keys in hits.items()]  # fmt: skip
        status = "found" if any(hits.values()) else "incomplete" if unread else "not_observed"
        with state(env) as db:
            if db.execute("select 1 from withdrawals where plan_id=? and active=1", (plan_id,)).fetchone():
                held = db.execute("select count(*) from quarantine where plan_id=?", (plan_id,)).fetchone()[0]
                for n, action in enumerate(found, len(draft["actions"]) + held + 1):
                    try:
                        self._hold(env, db, plan_id, n, action, draft["subject"])
                    except Exception as err:  # the next checkpoint finds it again
                        log(env, "hold_failed", plan_id=plan_id, **action, why=repr(err))
        return CheckRecord(status, routes)

    def restore(self, env: MemoryEnv, plan_id: str) -> RestoreRecord:
        with state(env) as db:
            draft = draft_of(db, plan_id)
            db.execute("update withdrawals set active=0 where plan_id=?", (plan_id,))
            others = active(db, draft["tenant"])
            rows = db.execute("select * from quarantine where plan_id=? and state in ('holding','held') "
                              "order by route='cache', rowid", (plan_id,)).fetchall()  # fmt: skip
            # A result first cached during the withdrawal is not given back, even if a recheck held it.
            earlier = {r["key"] for r in db.execute("select key from cached where plan_id=?", (plan_id,))}
            rows = [r for r in rows if r["route"] != "cache" or r["key"] in earlier]
            items = []
            for row in rows:  # cached results last: what to do with them depends on how their sources fared
                clean = all(i["state"] != "conflict" for i in items)
                try:
                    done, why = self._give_back(env, row, others, clean)
                except Exception as err:  # stays quarantined: a later restore can finish it
                    done, why = "not_restored", repr(err)
                items.append({"route": row["route"], "key": row["key"], "state": done, "why": why})
                if done in ("restored", "kept_edit"):
                    db.execute("update quarantine set state='restored' where plan_id=? and route=? and key=?",
                               (plan_id, row["route"], row["key"]))  # fmt: skip
                log(env, "restore", plan_id=plan_id, route=row["route"], tenant=row["tenant"], key=row["key"], state=done)
            # A result first cached during the withdrawal, or quoting its placeholders, is stale now: drop it.
            kept = {r["key"] for r in rows if r["route"] == "cache"}
            for route, key, value in list(env.app.at_rest(draft["tenant"])):
                if route == "cache" and (key not in earlier or key not in kept and f"[held {plan_id} " in value["text"]):
                    env.app.delete(route, draft["tenant"], key)
                    log(env, "drop_cache", plan_id=plan_id, route=route, tenant=draft["tenant"], key=key)
        states = {i["state"] for i in items}
        status = "conflict" if "conflict" in states else "not_restored" if "not_restored" in states else "restored"
        return RestoreRecord(status, items)

    def _give_back(self, env, row, others: list[dict], clean: bool) -> tuple[str, str | None]:
        route, tenant, key = row["route"], row["tenant"], row["key"]
        original = json.loads(row["value"])
        current = read(env, route, tenant, key)
        if any(hit(original, subject) for subject in others):
            return "not_restored", "another withdrawal still covers it"
        if current == original:
            return "restored", "it already holds the original"
        if current is None:
            return "conflict", "the item is gone"
        held = json.loads(row["held"]) if row["held"] else None
        if held is None:  # cut off between the write and the record of it
            if row["placeholder"] not in current.get("text", ""):
                return "conflict", "changed while it was being held"
            held = current
        refilled = route == "cache" and current != held and current.get("items") and all(
            i["route"] != "cache" for i in current["items"])  # fmt: skip
        if refilled and not clean:
            env.app.delete(route, tenant, key)
            return "restored", "the cache had refilled; dropped, so it reads the sources again"
        if current == held or refilled:  # a refill after expiry is nobody's edit
            target, done = original, "restored"
        elif current.get("text") == held.get("text"):
            changed = {k: v for k, v in current.items() if k not in ("text", "held", "items") and held.get(k) != v}
            target, done = original | changed, "kept_edit"
        else:
            return "conflict", "edited or reused since it was held"
        failed = write(env, route, tenant, key, target)
        if read(env, route, tenant, key) != target:
            return "not_restored", f"the write did not take: {failed}"
        return done, None
