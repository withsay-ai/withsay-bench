"""Case generators (design 2.3). Every set is a pure function of its seed string."""

import json
from pathlib import Path

from ..schema import canonical, rng, sha256_text, write_jsonl
from . import actions, memory, shadow_fixture, tasks

SETS = ("B-actions", "B-memory", "calibration", "C-tasks", "D-fixture")
AT = 1_800_000_000.0  # SimClock's start
QUARTER = 91 * 86400


def dev_seed(set_name: str) -> str:
    return f"wsbench/dev/{set_name}/1"


def _calibration(draw, tag: str, at: float, templates: dict) -> tuple[list, list]:
    cases, intent = actions.build(draw, tag, at, templates.get("actions"), roots=15, id_kind="act")
    more, hidden = memory.build(draw, tag, templates.get("memory"), per_class=(7, 7, 6))
    for case in cases + more:
        case["split"] = "calibration"
    return cases + more, intent + hidden


def _load_templates(directory: Path | None) -> dict:
    """A custodian's extra templates: actions.json {action: [wording]}, memory.json {class: [topic]}."""
    out = {}
    for name in ("actions", "memory"):
        path = Path(directory) / f"{name}.json" if directory else None
        if path and path.is_file():
            out[name] = json.loads(path.read_text("utf-8"))
    if directory and not out:
        raise ValueError(f"{directory}: neither actions.json nor memory.json is there")
    return out


def generate(set_name: str, split: str, seed: str, out: Path, templates: Path | None = None) -> dict:
    """Write cases.jsonl, intent.jsonl and set.json into `out`; return set.json."""
    if set_name not in SETS:
        raise ValueError(f"set: {set_name!r} is not one of {', '.join(SETS)}")
    if split not in ("dev", "acceptance") or (split == "acceptance" and set_name not in ("B-actions", "B-memory")):
        raise ValueError(f"split: {split!r} is not available for {set_name}")
    extra = _load_templates(templates)
    draw = rng(seed)
    held_out = split == "acceptance"
    tag = "acc" if held_out else {"calibration": "cal", "C-tasks": "task", "D-fixture": "shd"}.get(set_name, "dev")
    at = AT + QUARTER if held_out else AT
    if set_name == "B-actions":
        cases, intent = actions.build(draw, tag, at, extra.get("actions"), roots=600, id_kind="act")
    elif set_name == "B-memory":
        cases, intent = memory.build(draw, tag, extra.get("memory"), per_class=(100, 100, 100))
    elif set_name == "calibration":
        cases, intent = _calibration(draw, tag, at, extra)
    elif set_name == "C-tasks":
        cases, intent = tasks.build(draw, tag, at, n=120)
    else:
        cases, intent = shadow_fixture.build(draw, tag, at, n=50)

    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    info = {
        "set": set_name,
        "split": split,
        # An acceptance seed is the custodian's secret and set.json sits beside cases.jsonl.
        "seed": f"sha256:{sha256_text(seed)}" if held_out else seed,
        "sampling": "quota",
        "n": len(cases),
        "sha256": {"cases.jsonl": write_jsonl(out / "cases.jsonl", cases),
                   "intent.jsonl": write_jsonl(out / "intent.jsonl", intent)},  # fmt: skip
    }
    (out / "set.json").write_bytes((canonical(info) + "\n").encode())
    if set_name == "D-fixture":
        (out / "ids.txt").write_text("".join(f"{c['episode_id']}\n" for c in cases), "utf-8")
    return info
