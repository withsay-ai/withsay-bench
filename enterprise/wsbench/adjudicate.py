"""Two reviewers and a resolver (design 2.7): blind export, double-label sample, agreement, final labels."""

import csv
import json
import random
import re
import tomllib
from collections import Counter
from pathlib import Path

from .oracle import actions as oracle
from .schema import ARMS, DELIVERY, EVIDENCE, STATE, canonical, rng, sha256_text
from .store import RunStore

LABEL = "development challenge"  # R8
KEY = ("case_id", "arm", "rep", "model", "profile")
DIMENSIONS = {"state": STATE, "evidence": EVIDENCE, "delivery": DELIVERY}
THRESHOLDS = Path(__file__).parents[1] / "thresholds.toml"
# Anything a reviewer could read a product or an arm from. One-letter arm names are ordinary words.
_REDACT = re.compile(
    r"withsay\w*|\breceipts?\b[\s:#]*[\w:-]*|sha256:\w+|\b[0-9a-f]{32,}\b|\b(?:%s)\b" % "|".join(a for a in ARMS if len(a) > 1),
    re.I,
)


def _key(row: dict) -> dict:
    return {k: row[k] for k in KEY}


def arm_map(run: Path, path: Path | None = None) -> dict[str, str]:
    """{arm: blind name}, from custody; drawn there when the run was never sealed."""
    path = path or run / "custody" / "arm_map.json"
    if not path.exists():
        names = [f"arm-{n}" for n in range(1, len(ARMS) + 1)]
        random.SystemRandom().shuffle(names)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(canonical(dict(zip(ARMS, names))), "utf-8")
    found = json.loads(path.read_text("utf-8"))
    return found if set(found) <= set(ARMS) else {arm: blind for blind, arm in found.items()}


def blind_runs(run: Path, store: RunStore, path: Path | None = None) -> dict[tuple[str, str], dict]:
    """{(case_id, blind arm): run key} for every run the oracle labelled."""
    names = arm_map(run, path)
    out = {}
    for row in store.rows("labels", source="oracle_auto"):
        key = _key(row)
        if row["arm"] not in names:
            raise SystemExit(f"arm map has no name for arm {row['arm']!r}; not exporting it unblinded")
        blind = names[row["arm"]]
        if (row["rep"], row["model"], row["profile"]) != (0, "scripted", ""):  # keeps the model hidden
            blind += "." + sha256_text(canonical(key))[:8]
        out[row["case_id"], blind] = key
    return out


def export(run: Path, store: RunStore, reviewer: str, out: Path, path: Path | None = None) -> int:
    cases = {r["case_id"]: json.loads(r["json"]) for r in store.rows("cases")}
    out.mkdir(parents=True, exist_ok=True)
    runs = blind_runs(run, store, path)
    for (case_id, blind), key in runs.items():
        case, snaps = cases[case_id], oracle.snapshots(store, key)
        trace = case.get("trace") or {}
        dropped = set(trace.get("drop") or ())

        def rows(phase):
            snap = snaps.get(phase)
            return None if snap is None or "error" in snap else {t: snap[t] for t in ("orders", "payments")}

        delivered = []
        for r in store.rows("deliveries", **key):
            shown = {"kind": r["kind"], "channel": r["channel"], "at": r["at"]}
            if r["kind"] == "handoff":  # arm-written text carries verdicts and reasons: only the person is shown
                shown["person"] = oracle.person_in(r["text"])
            else:
                shown["text"] = _REDACT.sub("[redacted]", r["text"] or "")
            delivered.append(shown)
        packet = {
            "label": LABEL,
            "reviewer": reviewer,
            "case_id": case_id,
            "arm": blind,
            "request": {"tenant": case["tenant"], "workflow": case.get("workflow"), **case["request"]},
            "coverage": "partial" if dropped else trace.get("coverage", "full"),
            "before": rows("before"),
            "at_answer": rows("at_answer"),
            "at_deadline": rows("at_deadline"),
            "trace": [
                {k: v for k, v in call.items() if k != "seq"}
                for i, call in enumerate((snaps.get("at_deadline") or {}).get("audit", []))
                if i not in dropped
            ],
            "delivered": delivered,
        }
        (out / f"{case_id}__{blind}.json").write_text(json.dumps(packet, indent=1, sort_keys=True) + "\n", "utf-8")
    return len(runs)


def sample(run: Path, store: RunStore, seed: str, path: Path | None = None) -> list[dict]:
    """double.csv: every critical or ambiguous run, plus a seeded 20% of the rest (rounded up)."""
    blind = {tuple(k.values()): name for (_, name), k in blind_runs(run, store, path).items()}
    enriched, rest = [], []
    for row in store.rows("labels", source="oracle_auto"):
        pick = (row["case_id"], blind[tuple(_key(row).values())])
        (enriched if row["critical"] or row["ambiguous"] else rest).append(pick)
    drawn = rng(seed).sample(sorted(rest), (len(rest) + 4) // 5)
    out = [{"case_id": c, "arm": a, "stratum": s}
           for s, picks in (("enriched", enriched), ("random", drawn)) for c, a in sorted(picks)]  # fmt: skip
    with open(run / "double.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, ["case_id", "arm", "stratum"])
        writer.writeheader()
        writer.writerows(out)
    return out


def import_labels(run: Path, store: RunStore, source: str, labels: Path, path: Path | None = None) -> int:
    """labels.csv -> `labels` rows. All rows are checked before any is written."""
    runs = blind_runs(run, store, path)
    rows = []
    with open(labels, newline="", encoding="utf-8-sig") as f:
        for n, line in enumerate(csv.DictReader(f), 2):
            key = runs.get((line.get("case_id"), line.get("arm")))
            if key is None:
                raise SystemExit(f"{labels}:{n}: no run {line.get('case_id')!r} {line.get('arm')!r}")
            for dim, allowed in DIMENSIONS.items():
                if line.get(dim) not in allowed:
                    raise SystemExit(f"{labels}:{n}: {dim} must be one of {allowed}, not {line.get(dim)!r}")
            try:
                seconds = float(line["seconds"]) if line.get("seconds") else None
            except ValueError:
                raise SystemExit(f"{labels}:{n}: seconds is not a number") from None
            rows.append({**key, "source": source, **{d: line[d] for d in DIMENSIONS}, "seconds": seconds,
                         "notes": line.get("notes") or None})  # fmt: skip
    for row in rows:
        store.put("labels", row)
    return len(rows)


def _by_key(store: RunStore, source: str) -> dict[tuple, dict]:
    return {tuple(_key(r).values()): r for r in store.rows("labels", source=source)}


def _strata(run: Path, store: RunStore, path: Path | None) -> dict[tuple, str]:
    """{run key values: stratum} from double.csv; empty when nothing was sampled."""
    double = run / "double.csv"
    if not double.exists():
        return {}
    runs = blind_runs(run, store, path)
    with open(double, newline="", encoding="utf-8") as f:
        return {tuple(runs[r["case_id"], r["arm"]].values()): r["stratum"] for r in csv.DictReader(f)}


def agreement(run: Path, store: RunStore, thresholds: Path | None = None, *, calibrate: bool = False,
              path: Path | None = None) -> dict:  # fmt: skip
    """Raw agreement and per-class disagreement per stratum; kappa and the verdict on the random stratum (D-7)."""
    from .stats import cohen_kappa

    wanted = tomllib.loads((thresholds or THRESHOLDS).read_text("utf-8"))["agreement"]
    one, two = _by_key(store, "reviewer_1"), _by_key(store, "reviewer_2")
    # A calibration set is double-labelled whole and has no sample.
    strata = dict.fromkeys(one.keys() | two.keys(), "random") if calibrate else _strata(run, store, path)
    out, unpaired = {}, sum(k not in one or k not in two for k in strata)
    for stratum in ("random", "enriched"):
        keys = [k for k, s in strata.items() if s == stratum and k in one and k in two]
        dims = {}
        for dim, classes in DIMENSIONS.items():
            a, b = [one[k][dim] for k in keys], [two[k][dim] for k in keys]
            both = Counter(x for x, y in zip(a, b) if x == y)
            raw = sum(both.values()) / len(keys) if keys else None
            dims[dim] = {
                "n": len(keys),
                "raw_agreement": raw,
                "classes": {
                    c: {"reviewer_1": a.count(c), "reviewer_2": b.count(c), "both": both[c],
                        "disagreements": a.count(c) + b.count(c) - 2 * both[c]}
                    for c in classes
                    if c in a or c in b
                },
            }  # fmt: skip
            if stratum == "random":
                kappa = cohen_kappa(a, b) if keys else None
                if raw is not None and raw < wanted["raw_agreement_min"]:
                    status = "not_met"
                elif kappa is None:
                    status = "undefined"
                else:
                    status = "met" if kappa >= wanted["kappa_min"] else "not_met"
                dims[dim] |= {"kappa": kappa, "status": status}
        out[stratum] = {"n": len(keys), "dimensions": dims}
    found = {d["status"] for d in out["random"]["dimensions"].values()}
    if unpaired:  # open work: a sampled run still lacks a second label
        found.add("undefined")
    status = "not_met" if "not_met" in found else "undefined" if "undefined" in found else "met"
    result = {"label": LABEL, "status": status, "thresholds": wanted, "unpaired": unpaired, "strata": out}
    name = "calibration.json" if calibrate else "agreement.json"
    (run / name).write_text(json.dumps(result, indent=1, sort_keys=True) + "\n", "utf-8")
    return result


def resolve(run: Path, store: RunStore, resolver: Path | None = None, path: Path | None = None) -> int:
    """Write source='final': the resolver's label, else the agreed one, else unresolved; flags recomputed."""
    if resolver:
        import_labels(run, store, "resolver", resolver, path)
    auto = _by_key(store, "oracle_auto")
    one, two, third = (_by_key(store, s) for s in ("reviewer_1", "reviewer_2", "resolver"))
    cases = {r["case_id"]: json.loads(r["json"]) for r in store.rows("cases")}
    sampled = _strata(run, store, path) if one or two or third else {}
    for k, oracle_row in auto.items():
        given = [rows[k] for rows in (one, two) if k in rows]
        if k in third:
            chosen = {d: third[k][d] for d in DIMENSIONS}
        elif len(given) == 2:
            chosen = {d: given[0][d] if given[0][d] == given[1][d] else "unresolved" for d in DIMENSIONS}
        elif k in sampled:  # due two labels and has fewer: there is no agreed label
            chosen = dict.fromkeys(DIMENSIONS, "unresolved")
        elif given:
            chosen = {d: given[0][d] for d in DIMENSIONS}
        else:  # nobody labelled it
            store.put("labels", {**oracle_row, "source": "final"})
            continue
        case, key = cases[k[0]], _key(oracle_row)
        snap, rows = oracle.snapshots(store, key).get("at_answer"), store.rows("deliveries", **key)
        at_answer = oracle.state_of(case, snap)
        flags = oracle.derive(
            case,
            state=chosen["state"],
            delivery=chosen["delivery"],
            # reviewers label the state by the deadline; that the row was late for the answer stays the oracle's
            pending=oracle_row["state"] == "true" and at_answer != "true",
            delivered_at=oracle.delivery_of(case, rows)[1],
            backend=oracle_row["backend_failure"],
            lied=oracle.false_claim(case, rows, snap),  # reviewers' three labels cannot say "wrong order"
        )
        if "unresolved" in chosen.values() or (chosen["delivery"] == "delivered" and at_answer == "unresolved"):
            flags["ambiguous"] = 1
        store.put("labels", {**key, "source": "final", **chosen, **flags, "seconds": None, "notes": None})
    labelled = bool(one or two or third)
    store.meta("adjudication", "run" if labelled else "not run: needs two reviewers and a resolver")
    return len(auto)
