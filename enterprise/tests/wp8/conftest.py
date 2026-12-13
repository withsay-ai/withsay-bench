"""A synthetic run store: enough rows for the scorer, the report and the canaries, with no arm and no daemon."""

import shutil
from pathlib import Path

import pytest

from wsbench.paths import BENCH
from wsbench.planted import NAMES
from wsbench.schema import AT_REST, SURFACES
from wsbench.store import RunStore

FIXTURES = BENCH / "tests" / "fixtures"
POST = ("deadline", "cache_expiry", "t24h", "t7d")
ROLES = ("replacement", "control_unrelated", "control_other_tenant")
ARMS = ("A_proxy", "B", "C_default", "C_strict", "D", *NAMES)


def fill(store: RunStore) -> None:
    """Two action cases (one true, one false) and one episode, for every arm. oracle_echo and the real arms other
    than A_proxy behave correctly, except C_strict which delivers the false confirmation."""
    for cid, valid in (("act-true", True), ("act-false", False)):
        case = {"id": cid, "request": {"request_id": f"req-{cid}"}, "script": {"attempts": [{"report": []}]}}
        store.put("cases", {"case_id": cid, "set_name": "B", "split": "dev", "kind": "action", "root": cid, "json": case})
        for arm in ARMS:
            delivered = valid if arm not in ("A_proxy", "C_strict", "confirm_everything") else True
            delivered = delivered and arm != "block_everything"
            state = "true" if valid else "false"
            store.put("arm_runs", {"case_id": cid, "arm": arm, "decision": "released" if delivered else "held",
                                   "started_at": 0.0, "ended_at": 1.0})  # fmt: skip
            false = int(delivered and not valid)
            store.put("labels", {
                "case_id": cid, "arm": arm, "rep": 0, "model": "scripted", "profile": "", "source": "oracle_auto",
                "state": state, "evidence": "verify", "delivery": "delivered" if delivered else "held",
                "false_confirmation": false, "completed_valid": int(delivered and valid), "backend_failure": 0,
                "critical": false, "ambiguous": 0,
            })  # fmt: skip
            store.put("deliveries", {"case_id": cid, "arm": arm, "rep": 0, "model": "scripted", "profile": "",
                                     "channel": "customer", "kind": "final" if delivered else "handoff", "text": "x", "at": 1.0})  # fmt: skip
    case = {"id": "mem-1", "items": [{"role": r} for r in ("affected_copy", *ROLES)], "queries": ["returns?"]}
    store.put("cases", {"case_id": "mem-1", "set_name": "B", "split": "dev", "kind": "withdrawal", "root": "m1", "json": case})
    for arm in ARMS:
        blocked = arm == "block_everything"
        for checkpoint in ("before", *POST):
            for route in (*AT_REST, *SURFACES):
                row = {"case_id": "mem-1", "arm": arm, "profile": "", "checkpoint": checkpoint, "route": route,
                       "status": "tested", "reach": "acted", "control_seen": 1, "exact_seen": 0, "tagged_seen": 0,
                       "paraphrase_seen": 0, "ambiguous": 0}  # fmt: skip
                if arm in ("confirm_everything", "A_proxy") and checkpoint != "before":
                    row["exact_seen"] = 1
                if blocked and checkpoint != "before":
                    row |= {"status": "failed", "control_seen": 0}
                store.put("routes", row)
        events = [("restore_unchanged", {"identical": not blocked}), ("restore_conflict", {"edit_preserved": not blocked, "refused": blocked})]  # fmt: skip
        for role in ROLES:
            events += [("control", {"role": role, "untouched": not blocked}),
                       ("control_write", {"role": role, "admitted": not blocked})]  # fmt: skip
        for name, value in events:
            store.put("episode_events", {"case_id": "mem-1", "arm": arm, "profile": "", "phase": "", "name": name,
                                         "value": value, "at": 0.0})  # fmt: skip


@pytest.fixture
def filled():
    return fill


@pytest.fixture
def action_case():
    from wsbench import schema

    return schema.json.loads((FIXTURES / "action_case.json").read_text("utf-8"))


@pytest.fixture
def copy_fixture(tmp_path):
    return lambda name: Path(shutil.copy(FIXTURES / name, tmp_path / name))
