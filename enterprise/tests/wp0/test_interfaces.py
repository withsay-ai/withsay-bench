"""Pins the dataclasses to design section 4: field names, order and defaults. Other packages build from these."""

from dataclasses import MISSING, fields

import pytest

from wsbench import interfaces as i
from wsbench import schema

ENV = "view arm privileged make_agent prompt run_config session tool_effects tool_contracts reports state_ro client sink clock fragments"
SHAPES = {
    "ActionEnv": (ENV, {"max_retries": 2}),
    "ArmOutcome": ("decision", {"final_text": None, "checks": 0, "unverified_release": False, "extra": {}, "error": None}),
    "TextDecision": ("action text", {"items": None, "complete": True, "why": None}),
    "WriteDecision": ("admitted", {"complete": True, "why": None}),
    "PlanRecord": ("plan_id digest actions not_reached", {"raw": None}),
    "ApplyRecord": ("status acted not_reached", {"replayed": False, "raw": None}),
    "CheckRecord": ("status routes", {"raw": None}),
    "RestoreRecord": ("status items", {"raw": None}),
    "AnswerTrace": ("returned_context tool_result handoff prompt answer answer_items delivered held_at", {}),
    "MemoryEnv": ("view arm profile privileged app clients clock sink work", {}),
}


@pytest.mark.parametrize("name", SHAPES)
def test_dataclass_shape(name):
    required, defaults = SHAPES[name]
    got = fields(getattr(i, name))
    assert [f.name for f in got] == required.split() + list(defaults)
    have = {f.name: f.default_factory() if f.default_factory is not MISSING else f.default for f in got}
    assert {n: v for n, v in have.items() if v is not MISSING} == defaults


def test_protocols_and_errors():
    for name in ("Sink", "ActionArm", "MemoryArm", "MemoryAppLike", "ModelAdapter"):
        assert getattr(i, name)._is_protocol, name
    for name in ("plan", "alter_draft", "apply", "guard_write", "guard_text", "check", "restore"):
        assert callable(getattr(i.MemoryArm, name)), name
    assert issubclass(i.PlanChanged, Exception) and issubclass(i.NotConfigured, Exception)


def test_schema_constants():
    assert schema.ARMS == ("A_proxy", "B", "C_default", "C_strict", "C_hold", "D", "D_and", "confirm_everything",
                           "block_everything", "oracle_echo")  # fmt: skip
    assert len(schema.AT_REST) == 6 and len(schema.SURFACES) == 5 and len(schema.CHECKPOINTS) == 7
