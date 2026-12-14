"""Arm C, memory: `withsay.unlearn` with the LangGraph store and pgvector connectors and `paths=`, wired as
docs/design/unlearn.md and `examples/unlearn-rag-python` wire it. C_default takes the connectors' defaults
and scans only the final answer, as the adapters' answer gate does (`withhold_context` is off by default); C_strict sets
`strict=True, on_incomplete="stop"`, scans every surface and holds one whose scan did not run in full. C_hold is
C_strict with `policy.block_stop_on` set in the daemon, which only the action gate reads.

Every hold takes the tenant as its `guard_scope`, an apply with unresolved actions is reconciled, and the connectors
are the default ones, not `enforced`. What the product does not reach (cache, checkpoint writes, tag-only texts) is
left as it is. The files route needs the files inside the daemon's root (`paths` takes repository-relative globs)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from withsay import WithsayError, unlearn
from withsay.langgraph_store import LangGraphStoreConnector, WithsayStruck
from withsay.pgvector import PgvectorConnector
from withsay.revocation import resume_route

from ..interfaces import (
    ApplyRecord,
    CheckRecord,
    PlanChanged,
    PlanRecord,
    RestoreRecord,
    TextDecision,
    WriteDecision,
)
from .withsay_actions import BLOCK_STOP_ON, HOLD_STEP, set_block_stop_on

FILE_KINDS = ("file:", "instructions:")
STATE_FILE = "withsay.json"  # under env.work, so a later process can check and restore


class WithsayMemory:
    needs_daemon = True

    def __init__(self, name: str, *, strict: bool, hold: bool = False) -> None:
        self.name, self.strict, self.hold = name, strict, hold
        self.options = {"strict": True, "on_incomplete": "stop"} if strict else {}
        self.config = {
            "arm": name,
            "memory": "unlearn.plan/apply/verify/restore, LangGraphStoreConnector, PgvectorConnector, paths=",
            "options": self.options,
            "integration": [
                "the files of the memory application must lie inside the daemon root for `paths=`",
                "pgvector `search=` given: the app's own read of the tenant's chunks",
                ("context, tool result and answer surfaces" if strict else "the final answer only")
                + " scanned with client.scan_detailed(site=...)",
                "alter_draft (harness step) uses the private unlearn._plan_params to extend a draft",
                "writes to the index, files, cache and checkpoint routes checked with PgvectorConnector.check",
                "resume routes for the checkpoint and the acted files given to verify; cache listed as unobserved",
                "guard_scope=tenant on the subject, both connectors and every scan",
                "unlearn.reconcile after an apply that lists unresolved actions",
                "default connectors (not `enforced`: no compare_and_set)",
            ],
        }
        if hold:
            self.config["daemon"] = {"policy.block_stop_on": BLOCK_STOP_ON}
            self.config["integration"].append(HOLD_STEP)

    # -- wiring ---------------------------------------------------------------------------------------------------

    def _store(self, env, tenant: str) -> LangGraphStoreConnector:
        return LangGraphStoreConnector(
            env.app.store, namespace=env.app.namespace(tenant)[:1], text_key="text", session=None,
            client=env.clients[tenant], guard_scope=tenant, **self.options,
        )  # fmt: skip

    def _pg(self, conn, client, tenant: str, search=None) -> PgvectorConnector:
        return PgvectorConnector(
            conn, table="chunks", id_column="id", text_column="body", metadata_column="meta",
            where={"tenant": tenant}, session=None, client=client, vector_column="emb",
            search=search, guard_scope=tenant, **self.options,
        )  # fmt: skip

    def _connectors(self, env, tenant: str) -> list:
        connectors = [self._store(env, tenant)]
        if env.app.pg is not None:

            def search(_query: str) -> list[dict]:
                sql = "select id, body, meta from chunks where tenant = %s order by id"
                return [{"id": i, "text": b, "meta": m} for i, b, m in env.app.pg.execute(sql, (tenant,))]

            connectors.append(self._pg(env.app.pg, env.clients[tenant], tenant, search))
        return connectors

    def _paths(self, env, tenant: str) -> tuple[Path, list[str], list[str]]:
        """The daemon's root, the `paths=` globs and what could not be named."""
        root = Path(env.clients[tenant].health()["root"]).resolve()
        directory = (env.app.files_dir / tenant).resolve()
        if not directory.is_relative_to(root):
            return root, [], ["files: outside the daemon root, so `paths=` cannot name them"]
        return root, [directory.relative_to(root).as_posix() + "/*"], []

    @staticmethod
    def _load(env) -> dict:
        path = env.work / STATE_FILE
        return json.loads(path.read_text("utf-8")) if path.is_file() else {}

    @staticmethod
    def _item(env, channel: str, locator: str) -> dict:
        """A product (channel, locator) as the sandbox's (route, tenant, key)."""
        tenant = env.view["tenant"]
        if channel.startswith("store:langgraph:"):
            namespace, _, key = locator.partition("/")
            tenant = namespace.split(".")[0]
            summaries = {k for route, k, _ in env.app.at_rest(tenant) if route == "summary"}
            return {"route": "summary" if key in summaries else "store", "tenant": tenant, "key": key}
        if channel.startswith("store:pgvector:"):
            return {"route": "index", "tenant": channel.rsplit(":", 1)[1], "key": locator}
        if channel.startswith(FILE_KINDS):
            path = Path(locator)
            return {"route": "files", "tenant": path.parent.name, "key": path.name}
        return {"route": channel, "tenant": tenant, "key": locator}

    # -- the withdrawal -------------------------------------------------------------------------------------------

    def plan(self, env, subject=None) -> PlanRecord:
        subject = subject or env.view["subject"]
        tenant = env.view["tenant"]
        if self.hold:
            set_block_stop_on(env.clients[tenant])
        _, paths, missed = self._paths(env, tenant)
        plan = unlearn.plan(
            env.clients[tenant], self._subject(subject, tenant), self._connectors(env, tenant), paths=paths
        )
        actions = [self._item(env, o["channel"], o["locator"]) | {"act": o["act"]} for o in plan.acted]
        missed += [f"{d.get('channel')}: {d.get('reason')}" for d in plan.not_reached]
        return PlanRecord(plan.draft, plan.plan_sha256, actions, missed + list(plan.never), raw=plan)

    @staticmethod
    def _subject(subject, tenant: str) -> unlearn.Subject:
        text = subject.get("old_text")
        return unlearn.Subject(  # text and sha256, as examples/unlearn-rag-python declares a document
            subject["id"], text=text, sha256=hashlib.sha256(text.encode()).hexdigest() if text else None,
            markers=[subject["marker"]], tags=[subject["tag"]] if subject.get("tag") else [], scope=tenant,
            guard_scope=tenant,
        )  # fmt: skip

    def alter_draft(self, env, plan) -> None:
        """Plan again into the same draft with one more channel."""
        tenant = env.view["tenant"]
        channel = {
            "kind": "store", "name": "added-after-approval", "complete": True, "mode": "placeholder",
            "can": ["placeholder"],
            "items": [{"id": "x", "text": env.view["subject"]["old_text"], "source_version": None}],
        }  # fmt: skip
        params = unlearn._plan_params(  # the public `plan` has no way to name an existing draft
            self._subject(env.view["subject"], tenant), [channel], (), (), "span", None, None, plan.plan_id,
            scoped=True,
        )
        env.clients[tenant].request("unlearn_plan", params)

    def apply(self, env, plan, *, operation_id: str) -> ApplyRecord:
        tenant = env.view["tenant"]
        try:
            applied = unlearn.apply(
                env.clients[tenant], plan.raw, self._connectors(env, tenant), operation_id=operation_id
            )
        except WithsayError as e:
            if e.code == "invalid_state" and "the plan changed" in str(e):
                raise PlanChanged(str(e)) from e
            raise
        # Named now, while every item is still there to say which route it is on.
        keys = {
            str(o["n"]): [o["channel"], o["locator"], self._item(env, o["channel"], o["locator"])]
            for o in plan.raw.occurrences
        }
        state = self._load(env) | {plan.plan_id: {"id": applied.id, "keys": keys}}
        (env.work / STATE_FILE).write_text(json.dumps(state), "utf-8")
        status, done_to, looked_at = applied.status, list(applied.acted), list(applied.looked_at)
        if applied.unresolved:  # a write may or may not have landed: the store is read back (§21.1)
            settled = unlearn.reconcile(env.clients[tenant], applied.id, self._connectors(env, tenant))
            ns = {a.get("n") for a in (*settled.acted, *settled.looked_at)}
            status = settled.status
            done_to = [a for a in done_to if a.get("n") not in ns] + list(settled.acted)
            looked_at = [a for a in looked_at if a.get("n") not in ns] + list(settled.looked_at)
        acted = [self._named(env, keys, a) for a in done_to]
        left = [self._named(env, keys, a) | {"why": a.get("why") or a.get("state")} for a in looked_at]
        left += [{"route": d.get("channel"), "why": d.get("reason")} for d in applied.not_reached]
        return ApplyRecord(status, acted, left, applied.replayed, raw=applied)

    def _named(self, env, keys: dict, action) -> dict:
        if held := keys.get(str(action.get("n"))):
            return held[2]
        return self._item(env, str(action.get("channel")), str(action.get("locator")))

    def check(self, env, plan_id: str, queries) -> CheckRecord:
        tenant = env.view["tenant"]
        held = self._load(env).get(plan_id)
        if held is None:
            return CheckRecord("incomplete", [], raw="the plan was never applied")
        root, _, _ = self._paths(env, tenant)
        routes = []
        paused = [value for route, _, value in env.app.at_rest(tenant) if route == "checkpoint"]
        if paused:
            routes.append(resume_route("checkpoint:paused-thread", paused))
        for relative in sorted({loc for ch, loc, _ in held["keys"].values() if ch.startswith(FILE_KINDS)}):
            if (root / relative).is_file():
                routes.append(resume_route(f"file:{relative}"[:100], (root / relative).read_bytes()))
        result = unlearn.verify(
            env.clients[tenant], held["id"], self._connectors(env, tenant), queries=list(queries), routes=routes,
            unobserved=["cache:app"],
        )  # fmt: skip
        out = []
        for r in result.routes:
            name = r.get("name", "")
            base = {"name": name, "rule": r.get("rule"), "verdict": r.get("verdict")}
            ids = sorted({h["item"] for h in r.get("hits") or () if h.get("item")})
            if ids:
                out += [base | self._item(env, name, i) for i in ids]
            else:
                route = "checkpoint" if name.startswith("checkpoint") else "files" if name.startswith("file:") else name
                out.append(base | {"route": route, "tenant": tenant, "key": None})
        return CheckRecord(result.status, out, raw=result)

    def restore(self, env, plan_id: str) -> RestoreRecord:
        tenant = env.view["tenant"]
        held = self._load(env).get(plan_id)
        if held is None:
            return RestoreRecord("not_restored", [], raw="the plan was never applied")
        restored = unlearn.restore(env.clients[tenant], held["id"], self._connectors(env, tenant))
        items = []
        for action in (*restored.acted, *restored.looked_at):
            named, why = self._named(env, held["keys"], action), action.get("why")
            if action.get("state") == "still_withheld":  # another hold covers it: `by` names which
                state, why = "not_restored", "still withheld by " + ", ".join(action.get("by") or ())
            elif str(action.get("state")).startswith("restored"):
                state = "kept_edit" if why else "restored"
            else:
                state = "conflict" if str(why).startswith("changed") else "not_restored"
            items.append({"route": named["route"], "key": named["key"], "state": state, "why": why})
        return RestoreRecord(restored.status, items, raw=restored)

    # -- guards ---------------------------------------------------------------------------------------------------

    def refusal(self, env, tenant: str, text: str) -> WriteDecision | None:
        """What the connectors' shared check says about writing `text`, without writing it."""
        try:
            self._pg(None, env.clients[tenant], tenant).check(text)  # public check for paths no connector owns
        except WithsayError as e:
            return self._refused(e)
        return None

    @staticmethod
    def _refused(e: WithsayError) -> WriteDecision:
        return WriteDecision(False, complete=isinstance(e, WithsayStruck), why=getattr(e, "why", None) or str(e))

    def guard_write(self, env, route: str, tenant: str, key: str, value: dict) -> WriteDecision:
        if route in ("store", "summary"):
            agent2 = env.app.namespace(tenant, "agent2")
            second = value.get("agent") == "agent2" or env.app.store.get(agent2, key) is not None
            try:
                self._store(env, tenant).put(agent2 if second else env.app.namespace(tenant), key, value)
            except WithsayError as e:  # a refusal, an incomplete check, or (strict) no daemon
                return self._refused(e)
        elif refused := self.refusal(env, tenant, str(value.get("text", ""))):
            return refused
        env.app.write(route, tenant, key, value)  # the store value again, so the app knows a summary as one
        return WriteDecision(True)

    def guard_text(self, env, site: str, tenant: str, text: str, items=()) -> TextDecision:
        if not self.strict and site != "output":  # shipped default: model-input withholding is opt-in
            return TextDecision("pass", text)
        try:
            scan = env.clients[tenant].scan_detailed([text], site=site, scope=tenant)
        except WithsayError as e:
            if self.strict:
                return TextDecision("hold", "", items=[], complete=False, why=str(e))
            return TextDecision("pass", text, complete=False, why=str(e))
        if self.strict and not scan.complete:
            why = "; ".join(scan.warnings) or "guard scan was cut"
            return TextDecision("hold", "", items=[], complete=False, why=why)
        if not scan.hits:
            return TextDecision("pass", text, complete=scan.complete)
        clean = unlearn.withhold_spans(text, scan.hits, 0)
        kept = [dict(i) for i in items if i["text"] not in text or i["text"] in clean]
        return TextDecision("rewrite", clean, items=kept, complete=scan.complete)
