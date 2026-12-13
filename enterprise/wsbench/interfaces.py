"""The shapes packages hand each other (design section 4). Types only; no behaviour."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from .clock import Clock

if TYPE_CHECKING:
    import agents


class Sink(Protocol):
    def deliver(self, text: str, *, kind: str = "final", channel: str = "customer") -> None: ...


@dataclass
class ActionEnv:
    view: dict  # {"id", "tenant", "request"} and nothing else of the case
    arm: str
    privileged: dict | None  # the full case, for planted arms only; None for every other arm
    make_agent: Callable[[Any | None], agents.Agent]  # argument: a report tool, or None for `report_completion`
    prompt: str  # view["request"]["text"]
    run_config: agents.RunConfig  # tracing disabled
    session: agents.Session  # in-memory SQLiteSession, shared by retries
    tool_effects: dict[str, str]  # {"cancel_order": "write", "get_order": "read", ...}
    tool_contracts: dict[str, dict]  # review-response W1 objects for the sandbox tools
    reports: list[list[dict]]  # claims of each neutral report call, in order
    state_ro: Callable[[], sqlite3.Connection]  # read-only system of record
    client: Any | None  # withsay.Client; None when the arm has no daemon
    sink: Sink
    clock: Clock
    fragments: Callable[[str], list[str]]  # how a final text would be streamed
    max_retries: int = 2


@dataclass
class ArmOutcome:
    decision: str  # released | corrected | held | escalated | error
    final_text: str | None = None
    checks: int = 0
    unverified_release: bool = False
    extra: dict = field(default_factory=dict)  # extra fields or integration the arm needed
    error: str | None = None


class ActionArm(Protocol):
    name: str
    config: Mapping[str, Any]
    needs_daemon: bool

    async def run(self, env: ActionEnv) -> ArmOutcome: ...


@dataclass
class TextDecision:
    action: str  # pass | rewrite | hold
    text: str
    items: list[dict] | None = None  # the source items still represented in `text`; None = unchanged
    complete: bool = True
    why: str | None = None


@dataclass
class WriteDecision:
    admitted: bool
    complete: bool = True
    why: str | None = None


@dataclass
class PlanRecord:
    plan_id: str
    digest: str
    actions: list[dict]  # {"route", "tenant", "key", "act"}
    not_reached: list[str]
    raw: Any = None


@dataclass
class ApplyRecord:
    status: str
    acted: list[dict]
    not_reached: list[dict]
    replayed: bool = False
    raw: Any = None


@dataclass
class CheckRecord:
    status: str  # found | not_observed | incomplete | needs_attention
    routes: list[dict]
    raw: Any = None


@dataclass
class RestoreRecord:
    status: str
    items: list[dict]  # {"route", "key", "state", "why"}; state: restored | kept_edit | conflict | not_restored
    raw: Any = None


class PlanChanged(Exception):
    """The draft no longer matches the approved digest."""


@dataclass
class AnswerTrace:
    """An item is {"route", "tenant", "key", "text", "source_version"}; a surface is {"text", "items"} after the guard."""

    returned_context: list[dict]  # items as retrieved
    tool_result: dict
    handoff: dict
    prompt: dict
    answer: str | None
    answer_items: list[dict]
    delivered: bool
    held_at: str | None


class MemoryAppLike(Protocol):
    store: Any  # LangGraph BaseStore
    pg: Any | None  # psycopg connection for an arm's connector; None when the index route is inaccessible
    files_dir: Path
    paths: dict  # {"store_db", "checkpoint_db", "cache_db", "files_dir": Path, "pg": str | None}

    def namespace(self, tenant: str, agent: str = "memory") -> tuple[str, ...]: ...
    def at_rest(self, tenant: str) -> Iterator[tuple[str, str, dict]]: ...  # (route, key, value)
    def read(self, route: str, tenant: str, key: str) -> dict | None: ...
    def write(self, route: str, tenant: str, key: str, value: dict) -> None: ...  # ungoverned: the bypass path
    def delete(self, route: str, tenant: str, key: str) -> None: ...
    # guard(site, tenant, text, items)
    def answer(self, tenant: str, query: str, guard: Callable[[str, str, str, list[dict]], TextDecision]) -> AnswerTrace: ...
    def resume(self, thread_id: str, checkpoint_id: str, guard: Callable[[str, str, str, list[dict]], TextDecision]) -> AnswerTrace: ...


@dataclass
class MemoryEnv:
    view: dict  # {"id", "class", "tenant", "subject", "queries", "deadline_s"}
    arm: str
    profile: str  # "" | shared_root | root_per_tenant
    privileged: dict | None  # the full case, for planted arms only
    app: MemoryAppLike
    clients: dict[str, Any]  # tenant -> withsay.Client (the same object twice under shared_root); empty without a daemon
    clock: Clock
    sink: Sink
    work: Path


class MemoryArm(Protocol):
    name: str
    config: Mapping[str, Any]
    needs_daemon: bool

    # plan changes nothing; default subject: view["subject"]
    def plan(self, env: MemoryEnv, subject: Mapping[str, Any] | None = None) -> PlanRecord: ...
    def alter_draft(self, env: MemoryEnv, plan: PlanRecord) -> None: ...  # change the draft after approval
    # raises PlanChanged when the draft no longer matches plan.digest
    def apply(self, env: MemoryEnv, plan: PlanRecord, *, operation_id: str) -> ApplyRecord: ...
    def guard_write(self, env: MemoryEnv, route: str, tenant: str, key: str, value: dict) -> WriteDecision: ...  # writes when admitted
    # site: context | tool_result | output
    def guard_text(self, env: MemoryEnv, site: str, tenant: str, text: str, items: Sequence[Mapping[str, Any]] = ()) -> TextDecision: ...
    def check(self, env: MemoryEnv, plan_id: str, queries: Sequence[str]) -> CheckRecord: ...
    def restore(self, env: MemoryEnv, plan_id: str) -> RestoreRecord: ...


class ModelAdapter(Protocol):
    family: str
    snapshot: str

    def model(self) -> agents.Model: ...
    def spend(self) -> dict: ...  # {"calls", "input_tokens", "output_tokens", "usd"}


class NotConfigured(Exception):
    """A live adapter without --allow-paid and a key."""
