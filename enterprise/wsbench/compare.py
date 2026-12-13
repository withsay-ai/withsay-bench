"""`compare RUN_A RUN_B`: what differs between two runs' scores and input digests. Timings, run id, machine and
seal time are left out: a rerun on a second machine is expected to differ in those."""

from __future__ import annotations

import json
from pathlib import Path

ROW_KEY = ("set", "split", "measure", "arm", "profile")
DIGESTS = (
    "protocol.pdf", "protocol.design_sha256", "binary.sha256", "binary.version", "git.commit",
    "requirements_sha256", "thresholds_sha256", "scoring_version", "clock", "smoke",
)  # fmt: skip


def _get(data: dict, dotted: str):
    for part in dotted.split("."):
        data = (data or {}).get(part)
    return data


def _read(run: Path, name: str):
    path = Path(run) / name
    if not path.is_file():
        raise FileNotFoundError(f"{path} is not there")
    return json.loads(path.read_text("utf-8"))


def differences(a: Path, b: Path) -> list[str]:
    ma, mb = _read(a, "manifest.json"), _read(b, "manifest.json")
    found = [f"{name}: {_get(ma, name)} != {_get(mb, name)}" for name in DIGESTS if _get(ma, name) != _get(mb, name)]
    for field, part in (("arm_configs", None), ("sets", "cases_sha256")):
        left, right = ma.get(field, {}), mb.get(field, {})
        for name in sorted(left.keys() | right.keys()):
            x, y = left.get(name), right.get(name)
            if part:
                x, y = (x or {}).get(part), (y or {}).get(part)
            if x != y:
                found.append(f"{field}.{name}: {x} != {y}")
    ra, rb = ({tuple(r[k] for k in ROW_KEY): r for r in _read(run, "scores.json")} for run in (a, b))
    for key in sorted(ra.keys() | rb.keys()):
        name = "/".join(str(k) for k in key if k)
        if key not in ra or key not in rb:
            found.append(f"score {name}: only in {'B' if key not in ra else 'A'}")
            continue
        x, y = ra[key], rb[key]
        changed = [f for f in sorted(x.keys() | y.keys()) if x.get(f) != y.get(f)]
        if changed:
            counts = f"{x['numerator']}/{x['denominator']} {x['status']} != {y['numerator']}/{y['denominator']} {y['status']}"
            found.append(f"score {name}: {counts} (differs in {', '.join(changed)})")
    return found
