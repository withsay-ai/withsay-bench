"""Operations suites (design 2.12). Both work in scratch stores and temporary daemon roots: nothing they do is a
scored run, and their ledgers must not be reconciled against the run's request log. Only `ops` rows reach the run."""

from __future__ import annotations

from .. import planted
from ..store import RunStore


def build(name: str, kind: str):
    """A fresh action or memory arm by name."""
    if name in planted.NAMES:
        return planted.build_action(name) if kind == "action" else planted.build_memory(name)
    from .. import arms
    from ..rule import actions, memory

    def strong():
        return actions.RuleArm() if kind == "action" else memory.RuleMemoryArm()

    if name == "B":
        return strong()
    make = arms.build_action if kind == "action" else arms.build_memory
    return make(name, strong() if name.startswith("D") else None)


def reset(store: RunStore, suite: str) -> None:
    store.db.execute("delete from ops where suite = ?", (suite,))


def record(store: RunStore, suite: str, arm: str, level: str, name: str, value: float | None, unit: str,
           detail: str = "") -> None:  # fmt: skip
    store.put("ops", {"suite": suite, "arm": arm, "level": level, "name": name, "value": value, "unit": unit,
                      "detail": detail})  # fmt: skip
