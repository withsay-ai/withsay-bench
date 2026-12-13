"""Operating cost per arm and the two rules that need money or time (design 2.12, page 10).

`cfg` holds: rate_per_minute, minutes {hold, escalation, conflict, withdrawal_review}, price_per_model_call,
storage_month, monitoring_month, support_month, integration_cost, amortisation_months, and illustrative
(default true). One run is charged one month of the monthly items.
"""

from __future__ import annotations

import json
from collections import defaultdict

from . import score, stats

BUYING_RATIO = 0.8  # page 10: at least 20% lower review time than B (D-9: point estimate)


def avoided_harm(rate_source: str, rate: float, incident_cost: tuple[float, float]) -> tuple[float, float]:
    """Expected harm per eligible episode, as a range. Only a representative (set D) rate may be projected."""
    if rate_source != "D":
        raise ValueError(f"no projection from set {rate_source!r}: injected failure frequency is not exposure (page 10)")
    low, high = incident_cost
    return rate * low, rate * high


def _timed(store) -> dict:
    """(case_id, arm, profile) -> mean reviewer seconds."""
    seconds = defaultdict(list)
    for row in store.rows("labels"):
        if row["source"].startswith("reviewer_") and row["seconds"] is not None:
            seconds[row["case_id"], row["arm"], row["profile"]].append(row["seconds"])
    return {key: sum(v) / len(v) for key, v in seconds.items()}


def _buying_rule(mine: dict, base: dict) -> dict:
    """`mine` and `base` are root -> review seconds of one resolved withdrawal."""
    pairs = [(root, mine[root], base[root]) for root in sorted(mine.keys() & base.keys())]
    if not pairs or not sum(p[2] for p in pairs):
        return {"status": "not_computed", "why": "needs timed reviews of withdrawals resolved in this arm and in B"}
    ratio = sum(p[1] for p in pairs) / sum(p[2] for p in pairs)
    try:
        interval = list(stats.bootstrap_ratio(pairs, seed=0))
    except ValueError:
        interval = None
    status = "met" if ratio <= BUYING_RATIO else "not_met"
    return {"status": status, "ratio": ratio, "interval": interval, "n": len(pairs)}


def cost_table(store, cfg: dict) -> list[dict]:
    """One row per (arm, profile); profiles are never pooled (page 4)."""
    run = score._Run(store, None)
    seconds = _timed(store)
    arms: dict = defaultdict(lambda: {"action": [], "withdrawal": []})
    for (_, _, kind, arm, profile), keys in sorted(run.groups().items()):
        keys = sorted(k for k in keys if not run.exclusion(k[0], arm))
        if kind == "action":
            arms[arm, profile][kind] += score._action_units(run, arm, profile, keys)
        else:
            arms[arm, profile][kind] += [score._episode(run, k[0], arm, profile) for k in keys]

    fixed = sum(cfg[k] for k in ("storage_month", "monitoring_month", "support_month"))
    fixed += cfg["integration_cost"] / cfg["amortisation_months"]
    rows, times = [], {}
    for (arm, profile), units in sorted(arms.items()):
        reviews = []  # (type, case_id)
        for u in units["action"]:
            decision = u["arm_run"].get("decision")
            if decision in ("held", "escalated"):
                reviews.append(("hold" if decision == "held" else "escalation", u["case_id"]))
        for u in units["withdrawal"]:
            reviews.append(("withdrawal_review", u["case_id"]))
            conflicts = run.json_values(u["case_id"], arm, profile, "restore_conflict")
            if any(v.get("refused") for v in conflicts):
                reviews.append(("conflict", u["case_id"]))
        # A timed case counts once, with the reviewers' time in place of the placeholders for all its reviews.
        timed = {c: seconds[c, arm, profile] / 60 for _, c in reviews if (c, arm, profile) in seconds}
        untimed = [kind for kind, c in reviews if c not in timed]
        minutes = sum(timed.values()) + sum(cfg["minutes"][kind] for kind in untimed)
        calls = sum(
            json.loads(r["extra"] or "{}").get("model_calls", 0)
            for (_, a, _, _, p), r in run.arm_runs.items()
            if (a, p) == (arm, profile)
        )
        total = minutes * cfg["rate_per_minute"] + calls * cfg["price_per_model_call"] + fixed
        resolved = [u for u in units["withdrawal"] if not (u["bad"] or u["unres"] or u["residual"])]
        correct = len(resolved) + sum(
            u["label"].get("completed_valid") == 1 and u["label"].get("false_confirmation") != 1 and not u["unres"]
            for u in units["action"]
        )
        eligible = len(units["action"]) + len(units["withdrawal"])
        times[arm, profile] = {
            u["root"]: seconds[u["case_id"], arm, profile] for u in resolved if (u["case_id"], arm, profile) in seconds
        }
        rows.append(
            {
                "arm": arm, "profile": profile,
                "reviews": {k: sum(t == k for t, _ in reviews) for k in cfg["minutes"]},
                "operator_minutes": float(minutes),
                "minutes_source": "cost.toml" if not timed else "mixed" if untimed else "reviewer seconds",
                "model_calls": calls, "total": float(total),
                "correct_resolutions": correct, "cost_per_correct_resolution": total / correct if correct else None,
                "eligible": eligible, "cost_per_1000_eligible": total / eligible * 1000 if eligible else None,
                "inputs": "illustrative inputs" if cfg.get("illustrative", True) else "customer inputs",
            }  # fmt: skip
        )
    for row in rows:
        base = (times.get(("B", row["profile"])) or times.get(("B", ""), {})) if row["arm"] != "B" else {}
        row["buying_rule"] = _buying_rule(times[row["arm"], row["profile"]], base)
    return rows
