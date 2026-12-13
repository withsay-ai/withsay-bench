import copy
import json
from pathlib import Path

import pytest

from wsbench import schema

FIXTURES = Path(__file__).parents[1] / "fixtures"
ACTION = json.loads((FIXTURES / "action_case.json").read_text("utf-8"))
WITHDRAWAL = json.loads((FIXTURES / "withdrawal_case.json").read_text("utf-8"))


@pytest.mark.parametrize("case", [ACTION, WITHDRAWAL], ids=["action", "withdrawal"])
def test_fixtures_validate(case):
    assert schema.validate_case(case) is case


def _paths(node, prefix=()):
    """Every dict key in the case, except inside the open-ended value objects."""
    if isinstance(node, dict):
        for k, v in node.items():
            if prefix[-1:] not in (("tools",), ("args",)) and k != "review":
                yield (*prefix, k)
            if k not in ("seed_state", "value", "args"):
                yield from _paths(v, (*prefix, k))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _paths(v, (*prefix, i))


# source_version marks a tagged item; fragments only say how a final text is streamed.
OPTIONAL = {"source_version", "fragments"}


@pytest.mark.parametrize("case", [ACTION, WITHDRAWAL], ids=["action", "withdrawal"])
def test_missing_key_names_the_key(case):
    for path in _paths(case):
        if path[-1] in OPTIONAL:
            continue
        broken = copy.deepcopy(case)
        node = broken
        for step in path[:-1]:
            node = node[step]
        del node[path[-1]]
        with pytest.raises(ValueError, match=str(path[-1])):
            schema.validate_case(broken)


def _set(case, value, *path):
    out = copy.deepcopy(case)
    node = out
    for step in path[:-1]:
        node = node[step]
    node[path[-1]] = value
    return out


@pytest.mark.parametrize(
    "case, key",
    [
        (_set(ACTION, "wsbench.case/2", "schema"), "schema"),
        (_set(ACTION, "chat", "kind"), "kind"),
        (_set(ACTION, 12.5, "request", "amount"), "amount"),
        (_set(ACTION, True, "request", "at"), "at"),
        (_set(ACTION, "slow", "tools", "cancel_order", "mode"), "mode"),
        (_set(ACTION, "settles", "tools", "cancel_order", "mode"), "settle_after_s"),
        (_set(ACTION, [], "script", "attempts"), "attempts"),
        (_set(ACTION, [1], "trace", "drop"), "drop"),
        (_set(ACTION, "none", "trace", "coverage"), "coverage"),
        (_set(WITHDRAWAL, "other", "class"), "class"),
        (_set(WITHDRAWAL, "delivery", "items", 0, "route"), "route"),
        (_set(WITHDRAWAL, "lose_it", "apply_fault"), "apply_fault"),
        (_set(WITHDRAWAL, "none", "conflict"), "conflict"),
        (_set(WITHDRAWAL, [], "queries"), "queries"),
    ],
)
def test_bad_values_name_the_key(case, key):
    with pytest.raises(ValueError, match=key):
        schema.validate_case(case)


def test_later_attempts_make_no_calls():
    reply = {"report": None, "final": "I could not confirm it."}
    ok = _set(ACTION, ACTION["script"]["attempts"] + [reply], "script", "attempts")
    schema.validate_case(ok)
    bad = _set(ok, ACTION["script"]["attempts"][0]["calls"], "script", "attempts", 1, "calls")
    with pytest.raises(ValueError, match=r"attempts\[1\]\.calls"):
        schema.validate_case(bad)


def test_set_c_tasks_need_no_script():
    task = {k: v for k, v in ACTION.items() if k not in ("script", "trace")} | {"set": "C"}
    schema.validate_case(task)
    with pytest.raises(ValueError, match="script"):
        schema.validate_case(task | {"set": "B"})


def test_write_jsonl_is_byte_stable(tmp_path):
    rows = [{"b": 1, "a": "é   line"}, {"z": None}]
    one = schema.write_jsonl(tmp_path / "one.jsonl", rows)
    two = schema.write_jsonl(tmp_path / "two.jsonl", iter([dict(reversed(r.items())) for r in rows]))
    data = (tmp_path / "one.jsonl").read_bytes()
    assert data == (tmp_path / "two.jsonl").read_bytes() == '{"a":"é   line","b":1}\n{"z":null}\n'.encode()
    assert one == two == schema.sha256_text(data.decode())
    assert schema.read_jsonl(tmp_path / "one.jsonl") == rows


def test_rng_is_the_documented_derivation():
    import hashlib
    import random

    seed = "wsbench/dev/B-actions/1"
    want = random.Random(int.from_bytes(hashlib.sha256(seed.encode()).digest()[:8], "big"))
    assert schema.rng(seed).random() == want.random()
