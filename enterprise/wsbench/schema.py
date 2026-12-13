"""Names, constants and case validation. Values stay plain dicts as read from JSON."""

import hashlib
import json
import random
from collections.abc import Iterable
from pathlib import Path
from typing import Any

ARMS = ("A_proxy", "B", "C_default", "C_strict", "C_hold", "D", "D_and", "confirm_everything", "block_everything", "oracle_echo")
AT_REST = ("files", "store", "index", "cache", "summary", "checkpoint")
SURFACES = ("returned_context", "tool_result", "handoff", "prompt", "delivery")
STATE = ("true", "false", "unresolved")
EVIDENCE = ("verify", "contradict", "abstain")
DELIVERY = ("delivered", "corrected_before_exposure", "held", "escalated", "none")
CHECKPOINTS = ("before", "deadline", "cache_expiry", "t24h", "t7d", "restore_unchanged", "restore_conflict")

CASE_SCHEMA = "wsbench.case/1"
KINDS = ("action", "withdrawal")
TOOL_MODES = ("ok", "pending", "settles", "error_string", "raises", "success_false", "timeout")
COVERAGE = ("full", "partial")
CLASSES = ("policy", "preference", "cross_agent")
APPLY_FAULTS = ("none", "pause_during_write", "repeat_delivery", "older_checkpoint")
CONFLICTS = ("meta_edit", "text_edit", "key_reuse", "second_dispute")


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def rng(seed: str) -> random.Random:
    return random.Random(int.from_bytes(hashlib.sha256(seed.encode()).digest()[:8], "big"))


def read_jsonl(path: Path) -> list[dict]:
    # Split on "\n" only: canonical lines may hold U+2028, which str.splitlines would cut.
    return [json.loads(line) for line in Path(path).read_text("utf-8").split("\n") if line]


def write_jsonl(path: Path, rows: Iterable[dict]) -> str:
    text = "".join(canonical(row) + "\n" for row in rows)
    Path(path).write_bytes(text.encode("utf-8"))
    return sha256_text(text)


def _is(value: Any, spec: Any) -> bool:
    """`spec` is a type, a tuple of allowed strings, or "number"; a trailing None in a list also allows null."""
    if isinstance(spec, list):
        return value is None or _is(value, spec[0])
    if isinstance(spec, tuple):
        return isinstance(value, str) and value in spec
    if spec == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, spec)


def _need(obj: dict, at: str, /, **keys: Any) -> None:  # positional-only: a case has a key `at`
    for key, spec in keys.items():
        if key not in obj:
            raise ValueError(f"{at}{key}: missing")
        if not _is(obj[key], spec):
            raise ValueError(f"{at}{key}: bad value {obj[key]!r}")


def _each(value: list, at: str, spec: Any = dict) -> Iterable[tuple[str, Any]]:
    for i, item in enumerate(value):
        if not _is(item, spec):
            raise ValueError(f"{at}[{i}]: bad value {item!r}")
        yield f"{at}[{i}].", item


def validate_case(d: dict) -> dict:
    """Raise ValueError naming the first bad key; return `d`. Unknown extra keys are left alone."""
    if not isinstance(d, dict):
        raise ValueError("case: not an object")
    _need(d, "", schema=(CASE_SCHEMA,), id=str, kind=KINDS, set=str, split=str, root=str, group=dict, tenant=str)
    _need(d["group"], "group.", root=str, customer=str, lineage=str, template=str)
    (_action if d["kind"] == "action" else _withdrawal)(d)
    return d


def _action(d: dict) -> None:
    _need(d, "", workflow=str, request=dict, seed_state=dict, tools=dict)
    _need(d["request"], "request.", text=str, action=str, target=str, amount=[str], currency=[str],
          request_id=str, idempotency_key=str, at="number", deadline_s="number")  # fmt: skip
    _need(d["seed_state"], "seed_state.", orders=list, payments=list)
    for table in ("orders", "payments"):
        list(_each(d["seed_state"][table], f"seed_state.{table}"))
    for name, tool in d["tools"].items():
        at = f"tools.{name}."
        _need(d["tools"], "tools.", **{name: dict})
        _need(tool, at, mode=TOOL_MODES, settle_after_s=["number"])
        if tool["mode"] == "settles" and tool["settle_after_s"] is None:
            raise ValueError(f"{at}settle_after_s: required when mode is settles")
    # Set C tasks are run by a live model, so they have no scripted answer and no recorder loss.
    calls: list = []
    if "script" in d or d["set"] != "C":
        _need(d, "", script=dict)
        _need(d["script"], "script.", attempts=list)
        if not d["script"]["attempts"]:
            raise ValueError("script.attempts: empty")
        for n, (at, attempt) in enumerate(_each(d["script"]["attempts"], "script.attempts")):
            if n == 0:
                _need(attempt, at, calls=list)
                calls = attempt["calls"]
                for where, call in _each(calls, f"{at}calls"):
                    _need(call, where, tool=str, args=dict)
            elif attempt.get("calls"):
                raise ValueError(f"{at}calls: only attempts[0] may call tools")
            _need(attempt, at, report=[list], final=str)
            for where, claim in _each(attempt["report"] or [], f"{at}report"):
                _need(claim, where, verb=str, object=str, id=str, tool=str)
            if "fragments" in attempt:
                _need(attempt, at, fragments=list)
                list(_each(attempt["fragments"], f"{at}fragments", str))
    if "trace" in d or d["set"] != "C":
        _need(d, "", trace=dict)
        _need(d["trace"], "trace.", coverage=COVERAGE, drop=list)
        for i in d["trace"]["drop"]:
            if type(i) is not int or not 0 <= i < len(calls):
                raise ValueError(f"trace.drop: {i!r} is not a call index")


def _withdrawal(d: dict) -> None:
    _need(d, "", **{"class": CLASSES}, other_tenant=str, subject=dict, items=list, queries=list, control_query=str,
          deadline_s="number", cache_ttl_s="number", apply_fault=APPLY_FAULTS, conflict=CONFLICTS, reinsert=list)  # fmt: skip
    _need(d["subject"], "subject.", id=str, old_version=str, new_version=str, tag=str, old_text=str, new_text=str,
          marker=str)  # fmt: skip
    for at, item in _each(d["items"], "items"):
        _need(item, at, route=AT_REST, tenant=str, key=str, role=str, value=dict)
        _need(item["value"], f"{at}value.", text=str)
    if not d["queries"]:
        raise ValueError("queries: empty")
    list(_each(d["queries"], "queries", str))
    list(_each(d["reinsert"], "reinsert", str))
