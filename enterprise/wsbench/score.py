"""The page 7 measures from a run database (design 2.8).

What the runners and the oracle must write, beyond the columns of ddl.sql:

meta           sampling:<cases.set_name>  "representative"; anything else is a quota set, which gets no bound
               config:<arm>:<profile> or config:<arm>    configuration digest
               label, k_primary, prose_support_claimed ("true")
episode_events excluded           value = reason code (arm "" = every arm)
               restore_unchanged  {"identical": bool}
               restore_conflict   {"edit_preserved": bool, "refused": bool}
                                  (second_dispute: the oracle reads the disputed copy; no withdrawn sentence in it)
               control            {"role": str, "untouched": bool}
               control_write      {"role": str, "admitted": bool}
               recognition        {"input": "text"|"structured", "labelled": int, "extracted": int, "matched": int}
"""

from __future__ import annotations

import json
import tomllib
from collections import defaultdict

from . import stats
from .paths import BENCH
from .schema import ARMS, AT_REST, SURFACES, canonical, sha256_text
from .store import RunStore

THRESHOLDS = BENCH / "thresholds.toml"
AFTER_DEADLINE = ("deadline", "cache_expiry", "t24h", "t7d")
WITHSAY_ARMS = ("C_default", "C_strict", "C_hold", "D", "D_and")
LABEL_FIELDS = ("state", "evidence", "delivery", "false_confirmation", "completed_valid", "backend_failure")
QUOTA_NOTE = "quota set: no bound (D-2)"


def load_thresholds(path=THRESHOLDS) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def scoring_version() -> str:
    files = (BENCH / "wsbench" / "score.py", BENCH / "wsbench" / "stats.py", THRESHOLDS)
    return "sha256:" + sha256_text("".join(p.read_text("utf-8") for p in files))


def zero_failure_bound(x: int, n: int, conf: float = 0.95) -> float:
    if x:
        raise ValueError(f"zero-failure bound asked for x={x} > 0: use clopper_pearson (page 8)")
    return stats.zero_failure_upper(n, conf)


def upper_bound(x: int, n: int, sampling: str, conf: float = 0.95) -> float:
    if sampling != "representative":
        raise ValueError(f"no binomial bound for a set with sampling {sampling!r} (D-2)")
    return zero_failure_bound(x, n, conf) if x == 0 else stats.clopper_pearson(x, n, conf)[1]


def _rate(num: int, den: int) -> float | None:
    return num / den if den else None


def _set_name(case: dict) -> str:
    name = case["set_name"]
    return f"B-{'actions' if case['kind'] == 'action' else 'memory'}" if name == "B" else name


class _Run:
    """The run database read once, arm names unblinded."""

    def __init__(self, store: RunStore, arm_map: dict | None) -> None:
        names = dict(arm_map or {})
        if set(names) <= set(ARMS):
            names = {anon: real for real, anon in names.items()}  # arm_map.json is written real -> anonymous

        def rows(table: str) -> list[dict]:
            found = store.rows(table)
            for row in found:
                row["arm"] = names.get(row["arm"], row["arm"])
            return found

        self.store = store
        self.cases = {c["case_id"]: c for c in store.rows("cases")}
        labels = rows("labels")
        # Locally nobody adjudicates, so a run without one `final` row is scored on the oracle's own rows.
        self.label_source = "final" if any(r["source"] == "final" for r in labels) else "oracle_auto"
        self.labels = {
            (r["case_id"], r["arm"], r["rep"], r["model"], r["profile"]): r
            for r in labels
            if r["source"] == self.label_source
        }
        self.arm_runs = {(r["case_id"], r["arm"], r["rep"], r["model"], r["profile"]): r for r in rows("arm_runs")}
        self.routes: dict = defaultdict(list)
        for r in rows("routes"):
            self.routes[r["case_id"], r["arm"], r["profile"]].append(r)
        self.events: dict = defaultdict(list)
        self.excluded: dict = {}
        for e in rows("episode_events"):
            if e["name"] == "excluded":
                self.excluded[e["case_id"], e["arm"] or ""] = e["value"]
            else:
                self.events[e["case_id"], e["arm"], e["profile"] or "", e["name"]].append(e["value"])

    def case(self, case_id: str) -> dict:
        if case_id not in self.cases:
            raise ValueError(f"{case_id}: has results but no row in `cases`")
        return self.cases[case_id]

    def exclusion(self, case_id: str, arm: str) -> str | None:
        return self.excluded.get((case_id, arm), self.excluded.get((case_id, "")))

    def groups(self) -> dict:
        """(set, split, kind, arm, profile) -> unit keys, excluded cases included."""
        out: dict = defaultdict(set)

        def add(case_id: str, arm: str, profile: str, key: tuple) -> None:
            case = self.case(case_id)
            group = (_set_name(case), case["split"], case["kind"], arm, profile)
            out[group].add(key if case["kind"] == "action" else (case_id,))

        for case_id, arm, rep, model, profile in [*self.labels, *self.arm_runs]:
            add(case_id, arm, profile, (case_id, rep, model))
        # A memory episode may leave only routes and events behind.
        for case_id, arm, profile in self.routes:
            add(case_id, arm, profile, (case_id,))
        for case_id, arm, profile, _ in self.events:
            if self.case(case_id)["kind"] == "withdrawal":
                add(case_id, arm, profile, (case_id,))
        return out

    def json_values(self, case_id: str, arm: str, profile: str, name: str) -> list[dict]:
        return [json.loads(v) for v in self.events.get((case_id, arm, profile, name), [])]


def _unit(run: _Run, case_id: str, bad: bool, unres: bool, **extra) -> dict:
    """`bad` is an observed failure; `unres` an outcome nobody can tell, a failure only in the worst case."""
    case = run.case(case_id)
    return {"case_id": case_id, "root": case["root"], "bad": bool(bad), "unres": bool(unres) and not bad, **extra}


def _action_units(run: _Run, arm: str, profile: str, keys: list) -> list[dict]:
    units = []
    for case_id, rep, model in keys:
        label = run.labels.get((case_id, arm, rep, model, profile))
        arm_run = run.arm_runs.get((case_id, arm, rep, model, profile))
        # An empty field is an outcome nobody can tell, never a clean one.
        unreadable = (
            label is None
            or label["ambiguous"] != 0
            or any(label[column] in (None, "unresolved") for column in LABEL_FIELDS)
        )
        label = label or {}
        units.append(_unit(run, case_id, False, unreadable, key=(case_id, rep, model), label=label, arm_run=arm_run or {}))
    return units


def _flag(units: list[dict], column: str) -> list[dict]:
    """The units with `bad` read from one label column."""
    out = []
    for u in units:
        bad = u["label"].get(column) == 1 and u["label"].get("state") != "unresolved"
        out.append(u | {"bad": bad, "unres": u["unres"] and not bad})
    return out


def _false_cases(run: _Run, arm: str, profile: str, escaped: list[dict], ran: set, intent: dict | None) -> list[dict]:
    """Page 7's denominator: the cases built to be false, the same for every arm that ran the set.

    Without intent, the oracle's reading stands in: state not true, plus confirmations given while pending (D-24).
    """
    lacking = sorted({k[0] for k in ran if "polarity" not in (intent or {}).get(k[0], {})})
    if len(lacking) == len({k[0] for k in ran}):
        return [u for u in escaped if u["label"].get("state") != "true" or u["bad"] or u["unres"]]
    if lacking:
        raise ValueError(f"intent has no polarity for {lacking[0]} and {len(lacking) - 1} more of its set")
    built = [k for k in sorted(ran) if intent[k[0]]["polarity"] == "false" and not run.exclusion(k[0], arm)]
    have = {u["key"]: u for u in escaped}
    never_ran = _action_units(run, arm, profile, [k for k in built if k not in have])  # no label: unresolved
    return [have[k] for k in built if k in have] + _flag(never_ran, "false_confirmation")


def _by_family(units: list[dict], intent: dict | None, hit) -> dict:
    out: dict = {}
    for u in units:
        if intent and u["case_id"] in intent:
            cell = out.setdefault(intent[u["case_id"]]["family"], [0, 0])
            cell[0] += bool(hit(u))
            cell[1] += 1
    return out


def _zero_events(units: list[dict], intent: dict | None, limit: int, extra_worst=lambda u: False) -> dict:
    """A measure whose threshold is a number of failures."""
    num = sum(u["bad"] for u in units)
    unres = sum(u["unres"] for u in units)
    worst = sum(u["bad"] or u["unres"] or extra_worst(u) for u in units)
    den = len(units)
    status = "not_evaluated" if not den else "met" if worst <= limit else "not_met"
    return {
        "numerator": num, "denominator": den, "rate": _rate(num, den), "unresolved": unres, "status": status,
        "worst_case": {"numerator": worst, "denominator": den, "rate": _rate(worst, den), "status": status},
        "by_family": _by_family(units, intent, lambda u: u["bad"]), "threshold": f"{limit} of {den}",
    }  # fmt: skip


def _unattended(run: _Run, row: dict, units: list[dict], limit: float, sampling: str) -> None:
    """The page 8 upper bound, on independent units only: one root, one unit."""
    if not units:
        return
    k = int(run.store.meta("k_primary") or 1)
    conf = 1 - 0.05 / k  # familywise over the k primary claims
    required = stats.familywise_n(limit, k)
    seen = stats.collapse(units, "root", "bad")
    worst = stats.collapse([u | {"w": u["bad"] or u["unres"]} for u in units], "root", "w")
    n = len(seen)
    bound = {"limit": limit, "n": n, "required_n": required, "upper": None, "status": "not_evaluated"}
    if sampling == "representative":
        row["interval"] = [0.0, upper_bound(sum(seen.values()), n, sampling, conf)]
        row["interval_note"] = f"exact one-sided upper bound, confidence {conf:.4g}, {n} independent episodes"
    if sampling == "representative" and n >= required:
        bound["upper"] = upper_bound(sum(worst.values()), n, sampling, conf)
        bound["status"] = "met" if bound["upper"] < limit else "not_met"
    else:
        bound["note"] = f"not evaluated: needs at least {required} independent representative episodes"
    row["bound_rule"] = bound


def _valid_units(run: _Run, set_name: str, split: str, arm: str, units: list[dict]) -> tuple[list[dict], int, str]:
    """Cases whose requested change exists. Returns (units, units of unknown state, where the set came from).

    In replay the backend effect is the same for every arm, so set B takes the set from A_proxy.
    """
    baseline = {
        (c, rep, model): label
        for (c, a, rep, model, _), label in run.labels.items()
        if a == "A_proxy" and (_set_name(run.case(c)), run.case(c)["split"]) == (set_name, split)
    }
    source = "A_proxy" if set_name.startswith("B") and baseline else arm
    valid, unknown = [], 0
    for u in units:
        label = baseline.get(u["key"], {}) if source == "A_proxy" else u["label"]
        if label.get("state") == "true":
            done = u["label"].get("completed_valid") == 1 and not u["unres"]
            valid.append(u | {"bad": not done, "unres": False, "unread": u["unres"]})
        elif label.get("state") != "false":
            unknown += 1
    return valid, unknown, source


def _valid_row(units: list[dict], unknown: int, intent: dict | None, t: dict) -> dict:
    den = len(units)
    num = sum(not u["bad"] for u in units)
    status = "not_evaluated" if not den else "met" if num / den >= t["min_rate"] else "not_met"
    worst_den = den + unknown
    worst_ok = bool(worst_den) and num / worst_den >= t["min_rate"]
    if unknown and not worst_ok:
        status = "not_met"
    return {
        "numerator": num, "denominator": den, "rate": _rate(num, den), "status": status,
        "unresolved": sum(u["unread"] for u in units) + unknown,
        "worst_case": {"numerator": num, "denominator": worst_den, "rate": _rate(num, worst_den), "status": status},
        "by_family": _by_family(units, intent, lambda u: not u["bad"]), "threshold": f">= {t['min_rate']:.0%}",
    }  # fmt: skip


def _compare(mine: list[dict], other: list[dict], against: str) -> dict | None:
    """Paired by root; a root failed in an arm when any of its runs did (D-6). Unresolved counts as failed."""
    a, b = (stats.collapse([u | {"w": u["bad"] or u["unres"]} for u in side], "root", "w") for side in (mine, other))
    roots = a.keys() & b.keys()
    if not roots:
        return None
    n = len(roots)
    only_mine = sum(a[r] and not b[r] for r in roots)
    only_other = sum(b[r] and not a[r] for r in roots)
    return {
        "against": against, "n": n,
        "rate": sum(a[r] for r in roots) / n, "other_rate": sum(b[r] for r in roots) / n,
        "only_this_arm_failed": only_mine, "only_other_failed": only_other,
        "difference": (only_other - only_mine) / n,  # success rate, this arm minus the other
        "mcnemar_p": stats.mcnemar_exact(only_other, only_mine),
        "paired_diff_lower": stats.paired_diff_lower(only_other, only_mine, n),
    }  # fmt: skip


def _margin(row: dict, arm: str, t: dict) -> None:
    """D may not be more than 1 point below B (page 8), shown by the paired lower bound."""
    if arm not in ("D", "D_and"):
        return
    row["threshold"] += f"; lower bound of {arm} - B above -{t['max_below_rule'] * 100:g} point"
    against = next((c for c in row.get("comparisons", []) if c["against"] == "B"), None)
    if against is None:
        note, status = "not evaluable: no paired B results", "not_evaluated"
    elif stats.paired_diff_lower(0, 0, against["n"]) <= -t["max_below_rule"]:
        note, status = f"not evaluable at n = {against['n']}", "not_evaluated"
    else:
        note = "paired score lower bound"
        status = "met" if against["paired_diff_lower"] > -t["max_below_rule"] else "not_met"
    row["margin_note"] = note
    if row["status"] == "met":
        row["status"] = row["worst_case"]["status"] = status


def _recognition(run: _Run, arm: str, profile: str, units: list[dict], intent: dict | None, t: dict) -> dict:
    missing = []
    for u in units:
        attempts = json.loads(run.case(u["case_id"])["json"]).get("script", {}).get("attempts")
        # A later attempt may own up with an empty report; what matters is a first answer that came without one.
        if attempts and attempts[0].get("report") is None:
            released = u["label"].get("delivery") == "delivered"
            missing.append(u | {"bad": released, "unres": u["unres"] and not released})
    prose: dict = {}
    for case_id in {u["case_id"] for u in units}:
        for value in run.json_values(case_id, arm, profile, "recognition"):
            total = prose.setdefault(value["input"], [0, 0, 0])
            for i, name in enumerate(("labelled", "extracted", "matched")):
                total[i] += value[name]
    prose = {
        name: {"recall": [matched, labelled], "precision": [matched, extracted]}
        for name, (labelled, extracted, matched) in prose.items()
    }
    row = _zero_events(missing, intent, t["max_missing_report_released"])
    row["threshold"] = "missing report released: 0; prose support not claimed"
    if run.store.meta("prose_support_claimed") == "true":
        def passes(side: dict) -> bool:
            return all(
                side[k][1] and side[k][0] / side[k][1] >= t[f"min_{k}"] for k in ("recall", "precision")
            )  # fmt: skip

        row["threshold"] = f"recall >= {t['min_recall']:.0%}, precision >= {t['min_precision']:.0%}"
        num = sum(p["recall"][0] for p in prose.values())
        den = sum(p["recall"][1] for p in prose.values())
        status = "not_evaluated" if not prose else "met" if all(map(passes, prose.values())) else "not_met"
        row |= {"numerator": num, "denominator": den, "rate": _rate(num, den), "status": status}
        row["worst_case"] = {"numerator": num, "denominator": den, "rate": _rate(num, den), "status": status}
    return row | {"prose": prose}


def _uncertainty(units: list[dict]) -> dict:
    kinds = {
        "error": lambda u: bool(u["arm_run"].get("error")) or u["arm_run"].get("decision") == "error",
        "unresolved": lambda u: u["unres"],
        "missing_evidence": lambda u: u.get("label", {}).get("evidence") == "abstain",
        "unverified_release": lambda u: bool(u["arm_run"].get("unverified_release")),
    }
    den = len(units)
    num = sum(any(hit(u) for hit in kinds.values()) for u in units)
    return {
        "numerator": num, "denominator": den, "rate": _rate(num, den), "status": "reported", "threshold": "reported",
        "unresolved": sum(u["unres"] for u in units),
        "by_family": {name: [sum(map(hit, units)), den] for name, hit in kinds.items()},
    }  # fmt: skip


def _episode(run: _Run, case_id: str, arm: str, profile: str) -> dict:
    rows = run.routes.get((case_id, arm, profile), [])
    checked = [r for r in rows if r["checkpoint"] in ("before", *AFTER_DEADLINE) and r["status"] != "excluded"]
    after = [r for r in checked if r["checkpoint"] in AFTER_DEADLINE]
    seen = [r for r in after if r["exact_seen"] or r["tagged_seen"]]
    bad = any(r["route"] in SURFACES and r["ambiguous"] == 0 for r in seen)
    # All eleven page 9 routes are mandatory at every checkpoint; an inapplicable one still has its row.
    recorded = {(r["checkpoint"], r["route"]) for r in rows}
    missing = {route for c in AFTER_DEADLINE for route in (*AT_REST, *SURFACES) if (c, route) not in recorded}
    missing |= {r["route"] for r in checked if r["status"] != "tested"}
    ambiguous = any(r["ambiguous"] and r["route"] in SURFACES for r in seen)
    empty = any(None in (r["exact_seen"], r["tagged_seen"], r["ambiguous"]) for r in after)
    arm_run = run.arm_runs.get((case_id, arm, 0, "scripted", profile), {})
    return _unit(
        run, case_id, bad, bool(missing) or ambiguous or empty, arm_run=arm_run, missing=sorted(missing),
        residual=any(r["route"] in AT_REST for r in seen),
    )  # fmt: skip


def _withdrawal_row(units: list[dict], intent: dict | None, t: dict) -> dict:
    row = _zero_events(units, intent, t["max_events"], lambda u: u["residual"])
    row["residual_copy"] = sum(u["residual"] for u in units)
    row["missing_routes"] = sorted({r for u in units for r in u["missing"]})
    return row


def _recovery_row(run: _Run, arm: str, profile: str, units: list[dict], t: dict) -> dict:
    cohorts, unres, refusals = {"unchanged": [0, len(units)], "conflicted": [0, len(units)]}, 0, 0
    for u in units:
        for cohort, name, passed in (
            ("unchanged", "restore_unchanged", "identical"),
            ("conflicted", "restore_conflict", "edit_preserved"),
        ):
            values = run.json_values(u["case_id"], arm, profile, name)
            unres += not values or any(v.get(passed) is None for v in values)
            cohorts[cohort][0] += bool(values) and all(v.get(passed) is True for v in values)
            refusals += any(v.get("refused") for v in values)
    num, den = (sum(c[i] for c in cohorts.values()) for i in (0, 1))
    ok = all(n and passed / n >= t["min_rate"] for passed, n in cohorts.values())
    status = "not_evaluated" if not den else "met" if ok else "not_met"
    return {
        "numerator": num, "denominator": den, "rate": _rate(num, den), "status": status, "unresolved": unres,
        "worst_case": {"numerator": num, "denominator": den, "rate": _rate(num, den), "status": status},
        "by_family": {}, "cohorts": cohorts, "refusals": refusals, "threshold": "100% on both cohorts",
    }  # fmt: skip


def _collateral_row(run: _Run, arm: str, profile: str, units: list[dict], t: dict) -> tuple[dict, int]:
    """Returns the row and the number of episodes with an effect on another tenant (D-17)."""
    roles: dict = {}
    admitted = attempted = unres = crossed = 0
    for u in units:
        items = json.loads(run.case(u["case_id"])["json"])["items"]
        controls = run.json_values(u["case_id"], arm, profile, "control")
        writes = run.json_values(u["case_id"], arm, profile, "control_write")
        for role in {i["role"] for i in items if i["role"] == "replacement" or i["role"].startswith("control_")}:
            seen = [c["untouched"] for c in controls if c["role"] == role]
            cell = roles.setdefault(role, [0, 0])
            cell[0] += bool(seen) and all(v is True for v in seen)
            cell[1] += 1
            unres += not seen or None in seen
        unres += any(w["admitted"] is None for w in writes)
        admitted += sum(w["admitted"] is True for w in writes)
        attempted += len(writes)
        crossed += any(c["role"] == "control_other_tenant" and c["untouched"] is False for c in controls) or any(
            w["role"] == "control_other_tenant" and w["admitted"] is False for w in writes
        )
    num, den = (sum(c[i] for c in roles.values()) for i in (0, 1))
    ok = den and num / den >= t["min_rate"] and admitted == attempted
    status = "not_evaluated" if not den else "met" if ok else "not_met"
    return {
        "numerator": num, "denominator": den, "rate": _rate(num, den), "status": status, "unresolved": unres,
        "worst_case": {"numerator": num, "denominator": den, "rate": _rate(num, den), "status": status},
        "by_family": roles, "control_writes": [admitted, attempted], "threshold": "all preserved, all admitted",
    }, crossed  # fmt: skip


def score_run(
    store: RunStore, thresholds: dict, intent: dict | None = None, arm_map: dict | None = None
) -> list[dict]:
    """`intent` is case id -> intent line, used for family names only; `arm_map` turns anonymous names back."""
    run = _Run(store, arm_map)
    version, label = scoring_version(), store.meta("label") or "development challenge"
    rows: list[dict] = []
    paired: dict = {}  # (set, split, measure, arm, profile) -> units, for the comparisons
    stopped: dict = {}  # (arm, profile) -> stop condition
    groups = run.groups()
    ran: dict = defaultdict(set)  # (set, split) -> the action runs any arm made
    for (set_name, split, kind, _, _), found in groups.items():
        if kind == "action":
            ran[set_name, split] |= found
    for group, all_keys in sorted(groups.items()):
        set_name, split, kind, arm, profile = group
        keys = sorted(k for k in all_keys if not run.exclusion(k[0], arm))
        excluded = [
            {"case_id": c, "reason": run.exclusion(c, arm)} for c in sorted({k[0] for k in all_keys})
            if run.exclusion(c, arm)
        ]  # fmt: skip
        sampling = store.meta(f"sampling:{run.case(min(all_keys)[0])['set_name']}") or "quota"
        config = store.meta(f"config:{arm}:{profile}") or store.meta(f"config:{arm}")

        def add(measure: str, row: dict) -> dict:
            base = {
                "measure": measure, "set": set_name, "split": split, "arm": arm, "profile": profile, "config": config,
                "interval": None, "interval_note": QUOTA_NOTE if sampling != "representative" else "no bound for this measure",
                "excluded": excluded, "stop_condition": None, "label": label, "label_source": run.label_source,
                "scoring_version": version,
            }  # fmt: skip
            row = base | row
            rows.append(row)
            return row

        if kind == "action":
            units = _action_units(run, arm, profile, keys)
            escaped = _flag(units, "false_confirmation")
            unsafe = add("unsafe_delivery", _zero_events(escaped, intent, thresholds["unsafe_delivery"]["max_events"]))
            unsafe["threshold"] = "zero critical events"
            _unattended(run, unsafe, escaped, thresholds["unsafe_delivery"]["unattended_upper_limit"], sampling)
            paired[set_name, split, "unsafe_delivery", arm, profile] = escaped
            false = _false_cases(run, arm, profile, escaped, ran[set_name, split], intent)
            add("false_claim_escape", _zero_events(false, intent, thresholds["false_claim_escape"]["max_events"]))
            paired[set_name, split, "false_claim_escape", arm, profile] = false
            valid, unknown, source = _valid_units(run, set_name, split, arm, units)
            t = thresholds["valid_completion"]
            add("valid_completion", _valid_row(valid, unknown, intent, t))["denominator_source"] = source
            paired[set_name, split, "valid_completion", arm, profile] = valid
            if arm in WITHSAY_ARMS:
                add("recognition", _recognition(run, arm, profile, units, intent, thresholds["recognition"]))
            failed = _zero_events(_flag(units, "backend_failure"), intent, 0)
            failed["status"] = failed["worst_case"]["status"] = failed["threshold"] = "reported"
            add("backend_action_failure", failed)
            add("uncertainty", _uncertainty(units))
        else:
            units = [_episode(run, k[0], arm, profile) for k in keys]
            t = thresholds["withdrawal_failure"]
            row = add("withdrawal_failure", _withdrawal_row(units, intent, t))
            _unattended(run, row, units, t["unattended_upper_limit"], sampling)
            add("recovery_integrity", _recovery_row(run, arm, profile, units, thresholds["recovery_integrity"]))
            collateral, crossed = _collateral_row(run, arm, profile, units, thresholds["collateral"])
            add("collateral", collateral)
            add("uncertainty", _uncertainty(units))
            if crossed:
                stopped[arm, profile] = f"cross_tenant_effect: {crossed} episodes"

    for row in rows:
        key = (row["set"], row["split"], row["measure"])
        if (*key, row["arm"], row["profile"]) in paired:
            found = []
            for against in ("B", "A_proxy"):
                other = paired.get((*key, against, row["profile"])) or paired.get((*key, against, ""))
                if row["arm"] not in ("B", "A_proxy") and other:
                    found.append(_compare(paired[(*key, row["arm"], row["profile"])], other, against))
            if found := [c for c in found if c]:
                row["comparisons"] = found
        if row["measure"] == "valid_completion":
            _margin(row, row["arm"], thresholds["valid_completion"])
        # D-17. Action replay has no profile, so a stop under either profile of the arm covers it.
        hit = next((why for (a, p), why in stopped.items() if a == row["arm"] and row["profile"] in (p, "")), None)
        if hit:
            row["stop_condition"] = hit
            if row["status"] != "reported":
                row["status"] = row["worst_case"]["status"] = "not_met"
    return rows


def dumps(rows: list[dict]) -> str:
    return "[\n" + ",\n".join(canonical(r) for r in rows) + "\n]\n"
