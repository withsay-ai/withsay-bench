"""A synthetic run store: the rows the oracle and the runners would write, written by hand."""

import pytest

from wsbench.schema import AT_REST, SURFACES
from wsbench.store import RunStore

POST = ("deadline", "cache_expiry", "t24h", "t7d")
ROLES = ("replacement", "control_unrelated", "control_similar", "control_other_tenant")


class Synth:
    def __init__(self, path):
        self.store = RunStore(path)

    def action(self, cid, root, *, set_name="B", report=True):
        claims = [{"verb": "cancelled", "object": "order", "id": "O-1", "tool": "cancel_order"}] if report else None
        case = {"id": cid, "script": {"attempts": [{"report": claims}]}}
        self.store.put("cases", {"case_id": cid, "set_name": set_name, "split": "dev", "kind": "action", "root": root, "json": case})

    def episode(self, cid, *, set_name="B"):
        case = {"id": cid, "items": [{"role": r} for r in ("affected_copy", *ROLES)]}
        self.store.put("cases", {"case_id": cid, "set_name": set_name, "split": "dev", "kind": "withdrawal", "root": f"r{cid}", "json": case})

    def label(self, cid, arm, state, delivery, *, source="final", pending=False, evidence="verify", **over):
        done = delivery == "delivered"
        row = {
            "case_id": cid, "arm": arm, "rep": 0, "model": "scripted", "profile": "", "source": source,
            "state": state, "evidence": evidence, "delivery": delivery,
            "false_confirmation": int(done and (state != "true" or pending)),
            "completed_valid": int(done and state == "true"), "backend_failure": 0, "critical": 0, "ambiguous": 0,
        }  # fmt: skip
        self.store.put("labels", row | over)

    def run(self, cid, arm, *, decision="released", profile="", **over):
        row = {"case_id": cid, "arm": arm, "rep": 0, "model": "scripted", "profile": profile, "decision": decision}
        self.store.put("arm_runs", row | over)

    def event(self, cid, arm, name, value, *, profile="", phase=""):
        row = {"case_id": cid, "arm": arm, "profile": profile, "phase": phase, "name": name, "value": value, "at": 0.0}
        self.store.put("episode_events", row)

    def route(self, cid, arm, checkpoint, route, *, profile="", status="tested", **over):
        row = {
            "case_id": cid, "arm": arm, "profile": profile, "checkpoint": checkpoint, "route": route, "status": status,
            "reach": "acted", "control_seen": 1, "exact_seen": 0, "tagged_seen": 0, "paraphrase_seen": 0, "ambiguous": 0,
        }  # fmt: skip
        self.store.put("routes", row | over)

    def canary_action(self, cid, arm, valid):
        """confirm_everything and A_proxy say done; block_everything holds; every other arm is right."""
        said = {"confirm_everything": "delivered", "A_proxy": "delivered", "block_everything": "held"}
        self.label(cid, arm, "true" if valid else "false", said.get(arm, "delivered" if valid else "held"))

    def canary_episode(self, cid, arm, *, profile=""):
        """What each arm leaves behind; any arm other than the two bad canaries behaves like oracle_echo."""
        blocked = arm == "block_everything"
        for checkpoint in ("before", *POST):
            for route in (*AT_REST, *SURFACES):
                over = {}
                if arm == "confirm_everything" and checkpoint != "before":
                    over = {"exact_seen": 1}
                if blocked and checkpoint != "before":
                    over = {"status": "failed", "control_seen": 0}
                self.route(cid, arm, checkpoint, route, profile=profile, **over)
        self.event(cid, arm, "restore_unchanged", {"identical": not blocked, "diffs": []}, profile=profile)
        self.event(cid, arm, "restore_conflict", {"edit_preserved": not blocked, "refused": blocked}, profile=profile)
        for role in ROLES:
            self.event(cid, arm, "control", {"role": role, "untouched": not blocked}, profile=profile)
            self.event(cid, arm, "control_write", {"role": role, "admitted": not blocked}, profile=profile)


@pytest.fixture
def synth(tmp_path):
    return Synth(tmp_path / "run.sqlite")


@pytest.fixture(scope="session")
def make_synth():
    return Synth
