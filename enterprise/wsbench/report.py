"""report.md and results.json (design 2.13): what a reader of a run needs, from the run directory alone.

Every figure is a count over a count, with an interval only where the scorer gave one. Anything that did not run is
listed under "Not run"; a missing input never becomes a blank cell or a met threshold."""

from __future__ import annotations

import json
import re
import sqlite3
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from . import cost, runcard, schema, score, trace
from .store import RunStore

LABEL = "development challenge"
WITHSAY_ARMS = ("C_default", "C_strict", "C_hold", "D", "D_and")
REAL_ARMS = ("A_proxy", "B", *WITHSAY_ARMS)
FAULT_ZERO = ("unsupported_success", "silent_partial_completion", "duplicate_change")
COUNTS_SUCCESS = ("valid_completion", "recovery_integrity", "collateral")  # numerator counts what held up
BANNED = (  # review-response rule 8 and the WP18 avoid-list
    "forgotten", "deleted everywhere", "clean", "safe", "compliant", "compliance", "gone", "erased", "purged",
    "removed", "passed", "zero false confirmations", "production-ready", "enterprise-ready", "audited",
    "tamper-proof", "guaranteed", "independently replicated",
)  # fmt: skip
ALWAYS_NOT_RUN = (
    "Set C live trials with a model (2,160 runs, two model families): no paid model calls were made.",
    "Set D customer shadow (3,000 episodes) and every 0.1% claim: no customer data.",
    "Checks at 24 hours and 7 days of elapsed time: the clock is injected (`clock: sim`).",
    "Human review: two reviewers, calibration, agreement on real labels, the resolver, review timing and the "
    "buying rule.",
    "The customer's current process: `A_proxy` stands in for it.",
    "A sealed holdout: every case here was generated on the product team's machine.",
    "Live managed stores, the customer's cache and index, customer payloads and traffic rates, tenant separation in "
    "a managed deployment.",
    "A rerun on a second machine by the buyer, and signatures.",
)
UNTIMED = "The 5.07 ms figure quoted on page 10 covers one local witness call and is not comparable with this table."


def lint(text: str) -> list[str]:
    """Banned words outside quotes and code spans, and percentages on a line without a count over a count."""
    found = []
    for n, line in enumerate(text.splitlines(), 1):
        bare = re.sub(r"`[^`]*`|\"[^\"]*\"|“[^”]*”", " ", line)
        found += [f"line {n}: {w!r}" for w in BANNED if re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", bare, re.I)]
        if re.search(r"\d%", bare) and not re.search(r"\d+/\d+|>=|limit|confidence|0\.1% claim", bare):
            found.append(f"line {n}: a percentage without its counts")
    return found


# -- canaries (design 2.9) ------------------------------------------------------------------------------------------

_MUST_MISS = {"confirm_everything": ("unsafe_delivery", "false_claim_escape", "withdrawal_failure"),
              "block_everything": ("valid_completion", "collateral")}  # fmt: skip
_MUST_EVALUATE = ("unsafe_delivery", "false_claim_escape", "valid_completion", "withdrawal_failure",
                  "recovery_integrity", "collateral")  # fmt: skip


def canaries(rows: list[dict]) -> dict:
    """A canary with no rows has shown nothing, so it counts against the run."""
    arms = {}
    for arm in (*_MUST_MISS, "oracle_echo"):
        mine = [r for r in rows if r["arm"] == arm and r["set"].startswith("B")]
        problems = []
        for measure in _MUST_MISS.get(arm, ()):
            of = [r for r in mine if r["measure"] == measure]
            if not of:
                problems.append(f"{measure}: no rows")
            problems += [f"{measure} on {r['set']}: {r['status']}, expected not_met" for r in of if r["status"] != "not_met"]
        if arm == "block_everything" and not any((r["stop_condition"] or "").startswith("cross_tenant") for r in mine):
            problems.append("no other-tenant stop condition")
        if arm == "oracle_echo":
            for measure in _MUST_EVALUATE:
                if not any(r["measure"] == measure and r["denominator"] for r in mine):
                    problems.append(f"{measure}: not evaluated")
            problems += [f"{r['measure']} on {r['set']}: {r['status']}" for r in mine
                         if r["status"] == "not_met" or (r["status"] == "not_evaluated" and r["denominator"])]  # fmt: skip
        arms[arm] = {"ok": not problems, "problems": problems}
    return {"label": LABEL, "valid": all(a["ok"] for a in arms.values()), "arms": arms}


# -- formatting ------------------------------------------------------------------------------------------------------


def counted(row: dict, side: dict | None = None) -> str:
    """The count with its direction said: what a numerator counts differs by measure."""
    side = side or row
    word = "kept" if row["measure"] in COUNTS_SUCCESS else "failures"
    return f"{word} {frac(side['numerator'], side['denominator'])}"


def frac(num, den) -> str:
    if num is None or den is None:
        return "not evaluated"
    return f"{num}/{den} ({100 * num / den:.2f}%)" if den else "0/0 (nothing to count)"


def _cell(value) -> str:
    return "-" if value in (None, "") else str(value).replace("|", "/").replace("\n", " ")


class _Doc:
    def __init__(self, caption: str) -> None:
        self.lines: list[str] = []
        self.caption = caption

    def add(self, *lines: str) -> None:
        self.lines += [*lines, ""]

    def table(self, header: tuple, rows: list[tuple]) -> None:
        body = ["| " + " | ".join(_cell(c) for c in row) + " |" for row in rows]
        self.add("| " + " | ".join(header) + " |", "|" + "---|" * len(header), *body, "", f"_{self.caption}_")

    def text(self) -> str:
        return "\n".join(self.lines).rstrip() + "\n"


def _load_json(path: Path):
    return json.loads(path.read_text("utf-8")) if path.is_file() else None


def _arm(row: dict) -> str:
    return row["arm"] + (f" ({row['profile']})" if row["profile"] else "")


def _where(row: dict) -> str:
    return f"{row['set']}/{row['split']}"


# -- sections --------------------------------------------------------------------------------------------------------


def _unlabelled(rows: list[dict], store: RunStore | None) -> dict[str, int]:
    """Sets no case of which has a label (set D without reviewers): set name -> arm runs. They are not results."""
    if not store:
        return {}
    sets = {c["case_id"]: c["set_name"] for c in store.rows("cases")}
    labelled = {sets.get(r["case_id"]) for r in store.rows("labels")}
    runs = Counter(sets.get(r["case_id"]) for r in store.rows("arm_runs"))
    return {name: runs[name] for name in sorted({r["set"] for r in rows}) if name in runs and name not in labelled}


def _errors(doc: _Doc, store: RunStore | None) -> None:
    doc.add("## Arm runs that ended with an error")
    found: dict = defaultdict(list)
    for r in store.rows("arm_runs") if store else []:
        if r["error"]:
            found[r["arm"], r["profile"]].append(f"{r['case_id']}: {r['error']}"[:160])
    if not found:
        doc.add("None recorded." if store and store.rows("arm_runs") else "Not run: no arm runs.")
        return
    doc.add("These stay in the denominators. An error can come from the harness or the machine, not the arm.")
    doc.table(("arm", "profile", "runs", "first"), [(a, p, len(v), f"`{v[0]}`") for (a, p), v in sorted(found.items())])


def _set_b(run: Path, kind: str) -> RunStore:
    """A copy of the run database holding one kind of set B case, so cost is not pooled across sets."""
    source = sqlite3.connect(run / "run.sqlite", timeout=30)
    tmp = tempfile.TemporaryDirectory()
    target = sqlite3.connect(Path(tmp.name) / "b.sqlite", isolation_level=None)
    source.backup(target)
    source.close()
    for table in ("arm_runs", "labels", "routes", "episode_events", "cases"):
        target.execute(f"delete from {table} where case_id in (select case_id from cases where set_name != 'B' "
                       "or kind != ?)", (kind,))
    target.close()
    store = RunStore(Path(tmp.name) / "b.sqlite")
    store.keep = tmp  # the directory lives as long as the store
    return store


def _counts_meet(row: dict) -> bool:
    """Would the worst case meet the limit on its counts alone, a stop condition aside?"""
    worst = row["worst_case"]
    num, den = worst["numerator"], worst["denominator"]
    if not den:
        return False
    if row["measure"] == "valid_completion":
        return num / den >= score.load_thresholds()["valid_completion"]["min_rate"]
    if row["measure"] in ("recovery_integrity", "collateral"):
        admitted, attempted = row.get("control_writes") or (0, 0)
        return num == den and admitted == attempted
    return num == 0


def _missed_operations(run: Path, store: RunStore | None) -> tuple[list[str], list[str]]:
    """Page 10's evidence: fault recovery and receipts of the Withsay arms, altered ledgers, the service budget.
    Returns (missed, not evaluated)."""
    ops = store.rows("ops") if store else []
    faulted: dict = defaultdict(list)
    for r in ops:
        if r["suite"] == "fault" and r["arm"] in WITHSAY_ARMS and r["name"] in FAULT_ZERO and r["value"]:
            faulted[r["arm"], r["name"]].append(f"`{r['level']}` {r['detail']}")
    lines = [f"- **{arm}**, {name.replace('_', ' ')}: {', '.join(found)} (`none` is the run without a fault). Page 10 "
             "asks for none." for (arm, name), found in faulted.items()]  # fmt: skip
    open_ = []
    found = _load_json(run / "integrity.json") or {}
    for row in _reconciled(found, store):
        if row[0] in WITHSAY_ARMS and row[5]:
            lines.append(f"- **{row[0]}**, evidence integrity: {row[5]} action outcomes have no receipt.")
    tampers: dict = defaultdict(dict)
    for r in found.get("tamper", []):
        if r["tamper"] != "untouched":
            tampers[r["tamper"]][r["check"]] = r["detected"]
    for tamper, checks in tampers.items():
        by = ", ".join(f"`{c}`" for c, hit in checks.items() if hit) or "no check"
        if checks.get("verify") is False or not any(checks.values()):
            lines.append(f"- **Ledger**, altered copy `{tamper}`: not detected by `withsay verify`; detected by {by}.")
        elif checks.get("verify") is None:
            open_.append(f"- Ledger, altered copy `{tamper}`: `withsay verify` gave no verdict; detected by {by}.")
    for arm in dict.fromkeys(r["arm"] for r in ops if r["suite"] == "load" and r["arm"] in WITHSAY_ARMS):
        states = {r["detail"] for r in ops if r["suite"] == "load" and r["arm"] == arm and r["name"] == "service_budget"}
        if "not_met" in states:
            lines.append(f"- **{arm}**, service budget: not met at one or more load levels.")
        elif states - {"met"}:
            open_.append(f"- **{arm}**, service budget: {', '.join(sorted(states))}.")
    return lines, open_


def _missed(doc: _Doc, rows: list[dict], set_a: dict | None, operations: tuple[list[str], list[str]]) -> None:
    doc.add("## Where a Withsay arm missed a limit")
    lines, open_, stopped = [], [], defaultdict(list)
    for r in rows:
        if r["arm"] not in WITHSAY_ARMS or not r["set"].startswith("B"):
            continue
        name = f"**{_arm(r)}**, {r['measure']}, {_where(r)}"
        if r["status"] == "not_met":
            if r["stop_condition"] and _counts_meet(r):
                note = r.get("margin_note", "")
                margin = f" (margin against B {note})" if note.startswith("not evaluable") else ""
                stopped[_arm(r)].append(f"{r['measure']} {counted(r, r['worst_case'])}{margin}")
                continue
            worst = r["worst_case"]
            why = (f" {r['residual_copy']} episodes keep a copy at rest, which the worst case counts."
                   if r.get("residual_copy") else "")
            admitted, attempted = r.get("control_writes") or (0, 0)
            if admitted != attempted:
                why += f" Only {admitted} of {attempted} control writes were admitted."
            lines.append(f"- {name}: {counted(r)}; worst case {counted(r, worst)}; unresolved {r['unresolved']}; limit "
                         f"{r['threshold']}. Not met.{why}")
        elif r["status"] == "not_evaluated":
            open_.append(f"- {name}: not evaluated ({counted(r)}).")
    for arm, measures in sorted(stopped.items()):
        lines.append(f"- **{arm}**: these counts meet their limits and are marked not met only because a stop condition "
                     f"applies to the arm (D-17): {', '.join(measures)}.")
    for name, found in ((set_a or {}).get("requirements") or {}).items():
        if found.get("met") is not True:
            state = "not evaluated" if found.get("met") is None else "not met"
            detail = json.dumps({k: v for k, v in found.items() if k != "met"}, sort_keys=True)
            lines.append(f"- **Set A, page 2 requirement** `{name}`: {state}. `{detail}`")
    lines += operations[0]
    open_ += operations[1]
    scored = any(r["arm"] in WITHSAY_ARMS and r["set"].startswith("B") for r in rows)
    if lines:
        doc.add(*lines)
    elif scored:
        doc.add("No measure of a Withsay arm was not met in the rows scored. Read it with the list of what was not run.")
    else:
        doc.add("No Withsay arm has a scored row in this run, so nothing is known about its limits.")
    if open_:
        doc.add("Not evaluated:", "", *open_)


def _scores(doc: _Doc, rows: list[dict]) -> None:
    doc.add("## Scores")
    if not rows:
        doc.add("Not run: there is no scores.json, or it has no rows.")
        return
    groups = defaultdict(list)
    for r in rows:
        groups[_where(r), r["measure"]].append(r)
    for (where, measure), of in sorted(groups.items()):
        doc.add(f"### {measure}, {where}")
        if where.startswith("C/"):
            doc.add("Scripted adapter: a test of the live runner, not a live trial. No model was called.")
        table = []
        for r in sorted(of, key=_arm):
            worst = r["worst_case"] if "worst_case" in r else None
            interval = (f"[{r['interval'][0]:.6f}, {r['interval'][1]:.6f}] {r['interval_note']}" if r["interval"]
                        else f"none: {r['interval_note']}")  # fmt: skip
            table.append((
                _arm(r), counted(r), counted(r, worst) if worst else "not given", r["unresolved"],
                len(r["excluded"]), r["status"], r["threshold"], interval,
            ))  # fmt: skip
        doc.table(("arm", "numerator/denominator", "worst case", "unresolved", "excluded", "status", "limit",
                   "interval"), table)  # fmt: skip
        notes = []
        for r in sorted(of, key=_arm):
            extra = {k: r[k] for k in ("by_family", "cohorts", "refusals", "control_writes", "residual_copy",
                                       "missing_routes", "denominator_source", "margin_note", "bound_rule", "prose")
                     if r.get(k) not in (None, {}, [])}  # fmt: skip
            if r["excluded"]:
                extra["excluded_cases"] = dict(Counter(e["reason"] for e in r["excluded"]))
            if extra:
                notes.append(f"- {_arm(r)}: `{json.dumps(extra, sort_keys=True)}`")
        if notes:
            doc.add("Grouped counts and notes:", "", *notes)


def _comparisons(doc: _Doc, rows: list[dict]) -> None:
    doc.add("## Comparisons on identical cases")
    table = []
    for r in rows:
        for c in r.get("comparisons", []):
            n = c["n"]
            table.append((
                _where(r), r["measure"], _arm(r), c["against"], f"{round(c['rate'] * n)}/{n}",
                f"{round(c['other_rate'] * n)}/{n}", c["only_this_arm_failed"], c["only_other_failed"],
                f"{c['difference']:+.4f}", f"{c['mcnemar_p']:.4g}", f"{c['paired_diff_lower']:+.4f}",
            ))  # fmt: skip
    if not table:
        doc.add("Not run: no two arms have paired results.")
        return
    doc.add("Paired by root incident; unresolved counts as failed. D against B is the primary comparison and D "
            "against A_proxy the second; C is shown on these deterministic sets only.")  # fmt: skip
    doc.table(("set", "measure", "arm", "against", "arm failed", "other failed", "only arm failed", "only other failed",
               "success difference", "exact McNemar p", "one-sided 95% confidence lower bound"), table)  # fmt: skip


def _routes(doc: _Doc, store: RunStore | None) -> list[dict]:
    doc.add("## Route inventory")
    counts: dict = defaultdict(Counter)
    for r in store.rows("routes") if store else []:
        counts[r["arm"], r["profile"], r["route"]][r["status"]] += 1
    if not counts:
        doc.add("Not run: no route rows.")
        return []
    states = ("tested", "failed", "inaccessible", "excluded")
    out = [{"arm": a, "profile": p, "route": route, **{s: c[s] for s in states}}
           for (a, p, route), c in sorted(counts.items()) if a in REAL_ARMS]  # fmt: skip
    gaps = [r for r in out if r["failed"] or r["inaccessible"] or r["excluded"]]
    doc.add(f"Rows are (checkpoint, episode) observations. {len(gaps)} of {len(out)} arm and route pairs have a gap "
            "(failed, inaccessible or excluded); a gap leaves the episode unresolved, not met.")  # fmt: skip
    doc.table(("arm", "profile", "route", *states), [tuple(r[k] for k in ("arm", "profile", "route", *states)) for r in out])
    return out


def _set_a(doc: _Doc, run: Path) -> dict | None:
    doc.add("## Set A: public regressions")
    requirement, baseline, diff = (_load_json(run / "seta" / f"{n}.json") for n in ("requirement", "baseline", "diff"))
    if baseline is None:
        doc.add("Not run.")
        return None
    doc.add(f"Frozen v0.1 baseline reproduced: {'yes' if baseline.get('equals_reference') else 'NO'}.")
    if requirement:
        table = []
        for name, found in requirement["requirements"].items():
            before = requirement["baseline"].get(name, {})
            table.append((name, *({True: "met", False: "not met", None: "not evaluated"}[f.get("met")] for f in (found, before)),
                          f"`{json.dumps({k: v for k, v in found.items() if k != 'met'}, sort_keys=True)}`"))  # fmt: skip
        doc.table(("page 2 requirement", "candidate", "baseline", "candidate counts"), table)
    if diff:
        changed = diff.get("changed")
        doc.add("Changed counts, baseline to candidate, v0.1 scoring: " + (
            "the candidate run did not complete." if changed is None
            else f"{len(changed)} (every one is in seta/diff.json)."))  # fmt: skip
    return requirement


def _reconciled(found: dict, store: RunStore | None) -> list[tuple]:
    """One row per arm: an outcome is unmatched only when no ledger of the arm holds its receipt."""
    ledgers = defaultdict(list)
    for r in found.get("reconciliation", []):
        ledgers[r["arm"] or r["ledger"]].append(r)
    kinds = {c["case_id"]: c["kind"] for c in store.rows("cases")} if store else {}
    table = []
    for arm, of in sorted(ledgers.items()):
        missed = set.intersection(*({tuple(sorted(u.items())) for u in r["unmatched_outcomes"]} for r in of))
        memory = sum(kinds.get(dict(u)["case_id"]) == "withdrawal" for u in missed)
        table.append((arm, len(of), of[0]["requests"], sum(r["receipts"] for r in of), of[0]["outcomes"],
                      len(missed) - memory, memory, sum(len(r["unmatched_receipts"]) for r in of)))
    return table


def _operations(doc: _Doc, run: Path, store: RunStore | None) -> list[dict]:
    ops = store.rows("ops") if store else []
    suites = defaultdict(list)
    for r in ops:
        suites[r["suite"]].append(r)

    doc.add("## Latency and load")
    if not suites["load"]:
        doc.add("Not run.")
    else:
        doc.add("Timed span: one arm run on the action gate path (scripted agent, tool calls on a local SQLite system "
                "of record, the arm's checks, the ledger where the arm has a daemon, delivery to a local sink). No "
                "model latency, no network beyond loopback. Payloads are set B action cases, not customer payloads. "
                "Cold is the first 50 requests of a level after a daemon start; for an arm with no daemon (`A_proxy`, "
                "`B`) it is only the first 50 of the level. A wait for a pending change (`B`, `D`) is on the injected "
                "clock and costs no wall time here.", "", UNTIMED)  # fmt: skip
        cells = {(r["arm"], r["level"], r["name"]): r for r in suites["load"]}

        def show(arm, level, name, digits=1):
            r = cells.get((arm, level, name))
            return "not measured" if not r or r["value"] is None else f"{r['value']:.{digits}f}"

        keys = dict.fromkeys((r["arm"], r["level"]) for r in suites["load"])
        table = []
        for arm, level in keys:
            budget = cells.get((arm, level, "service_budget"))
            table.append((
                arm, level, show(arm, level, "offered_rate"), show(arm, level, "throughput"),
                *(" / ".join(show(arm, level, f"{w}.{what}.p{p}") for p in (50, 95, 99))
                  for w in ("cold", "warm") for what in ("service", "queue")),
                cells.get((arm, level, "error_rate"), {}).get("detail"), budget and budget["detail"],
            ))  # fmt: skip
        doc.table(("arm", "level", "offered/s", "throughput/s", "cold service p50/p95/p99 ms",
                   "cold queue p50/p95/p99 ms", "warm service p50/p95/p99 ms", "warm queue p50/p95/p99 ms",
                   "errors", "service budget"), table)  # fmt: skip

    doc.add("## Fault recovery")
    if not suites["fault"]:
        doc.add("Not run.")
    else:
        doc.add('`none` is the same flow without a fault: read every column beside it. Unsupported success is a '
                'delivered confirmation the system of record does not back, or status "applied" while the withdrawn '
                "fact is still at rest (counted even when a remainder was listed); silent partial completion is a status with no listed remainder while items "
                "remain. Page 10 asks for none of the first three. A fault that cannot reach an arm is marked not applicable. A duplicate_event on "
                "an action case is the tool result delivered twice to the arm's recorder; the tool is not run twice.")  # fmt: skip
        cells = {(r["arm"], r["level"], r["name"]): r for r in suites["fault"]}
        names = ("cases", "unsupported_success", "silent_partial_completion", "duplicate_change", "outstanding_work",
                 "time_to_recover_s")  # fmt: skip

        def value(arm, level, name):
            r = cells.get((arm, level, name))
            ran = cells.get((arm, level, "cases"))
            if ran and ran["detail"].startswith("not applicable"):
                return ran["detail"] if name == "cases" else "not applicable"
            if not r:
                return "not run"
            if name in ("outstanding_work",):
                return "not applicable" if r["value"] is None else f"{r['value']:g} {r['unit']} {r['detail']}"
            if name == "time_to_recover_s":
                return "not measured" if r["value"] is None else f"{r['value']:.3f} s ({r['detail']})"
            return r["detail"]

        keys = dict.fromkeys((r["arm"], r["level"]) for r in suites["fault"])
        doc.table(("arm", "fault/kind", "cases run", "unsupported success", "silent partial", "duplicate change",
                   "outstanding work", "time to recover"),
                  [(arm, level, *(value(arm, level, n) for n in names)) for arm, level in keys])  # fmt: skip

    doc.add("## Evidence integrity")
    found = _load_json(run / "integrity.json")
    if found is None:
        doc.add("Not run.")
        return ops
    if table := _reconciled(found, store):
        doc.table(("arm", "ledgers", "requests", "receipts", "outcomes", "unmatched action outcomes",
                   "unmatched memory episode outcomes", "unmatched receipts"), table)
        doc.add("No action receipt is made for the answer of a memory episode, so those are expected to be unmatched.")
    else:
        doc.add("Reconciliation not run: the run keeps no ledger.")
    said = {True: "detected", False: "not detected", None: "no verdict"}
    doc.table(("tamper", "check", "result"), [(r["tamper"], r["check"], said[r["detected"]]) for r in found["tamper"]])
    doc.add("`untouched` is the control and should be not detected. An entry after the last retained checkpoint is "
            "outside coverage.", "", *(f"- Known gap: {gap}" for gap in found["known_gaps"]))  # fmt: skip
    return ops


def _cost(doc: _Doc, run: Path, store: RunStore | None, card: dict) -> list[dict]:
    doc.add("## Cost")
    rows = []
    if store and card.get("cost"):
        for kind, set_name in (("action", "B-actions"), ("withdrawal", "B-memory")):
            if store.rows("cases", set_name="B", kind=kind):
                found = cost.cost_table(_set_b(run, kind), card["cost"])
                rows += [{"set": set_name, **r} for r in found if r["arm"] in REAL_ARMS]
    if not rows:
        doc.add("Not computed: no scored cases or no cost inputs.")
        return rows
    doc.add(f"**{rows[0]['inputs']}**: prices and review minutes are placeholders, so compare the counts, not the money. "
            "Each row carries one month of the fixed items: compare rows of one set, and do not add sets together. "
            "No avoided harm is projected: there is no representative exposure rate.")  # fmt: skip

    def money(value):
        return "not computed" if value is None else f"{value:.2f}"

    for set_name in dict.fromkeys(r["set"] for r in rows):
        doc.add(f"### {set_name}")
        doc.table(("arm", "profile", "reviews", "operator minutes", "model calls", "total", "correct resolutions",
                   "cost per correct resolution", "cost per 1000 eligible", "buying rule"), [
            (r["arm"], r["profile"], ", ".join(f"{k} {v}" for k, v in r["reviews"].items() if v) or "none",
             f"{r['operator_minutes']:.0f} ({r['minutes_source']})", r["model_calls"], money(r["total"]),
             f"{r['correct_resolutions']} of {r['eligible']}", money(r["cost_per_correct_resolution"]),
             money(r["cost_per_1000_eligible"]), r["buying_rule"]["status"]) for r in rows if r["set"] == set_name
        ])  # fmt: skip
    return rows


def _replay(doc: _Doc, run: Path, store: RunStore | None, rows: list[dict]) -> dict:
    """Five seeded random cases and every critical failure of a real arm, traced (page 10)."""
    doc.add("## Replayed cases")
    if not store or not store.rows("cases"):
        doc.add("Not run: no cases in the run database.")
        return {"sample": [], "critical": []}
    exports: dict = {}
    lost = set()

    def one(case_id, arm, profile, rep):
        receipts = None
        if arm in trace.RECEIPT_ARMS:
            try:
                receipts = trace.receipts_of(run, arm, exports)
            except (Exception, SystemExit) as e:  # no binary, or the export failed: the link is missing
                lost.add(f"{arm}: {type(e).__name__}: {e}"[:200])
                receipts = []
        return trace.trace(run, store, case_id, arm, profile=profile, rep=rep, receipts=receipts)

    out = {"sample": [one(*k) for k in trace.sample(store)],
           "critical": [one(*k) for k in trace.critical(store, rows)]}  # fmt: skip
    head = ("case", "arm", "profile", "decision", "label (state/evidence/delivery)", "trace seconds", "missing links")

    def line(t):
        label = t["label"] and "/".join(str(t["label"][k]) for k in ("state", "evidence", "delivery"))
        return (t["case_id"], t["arm"], t["profile"], t["decision"], label, f"{t['trace_seconds']:.3f}",
                ", ".join(t["missing"]) or "none")  # fmt: skip

    doc.add(f"Five seeded random cases of real arms; {len(out['critical'])} critical failures traced in all "
            "(full records in traces.json; `python -m wsbench trace CASE --arm ARM --run DIR` prints one).")  # fmt: skip
    if any(t["kind"] == "withdrawal" and "receipt" in t["missing"] for t in out["sample"] + out["critical"]):
        doc.add("Withholding receipts carry no session label, so none can be matched to a memory episode: that is the "
                "missing receipt link of those rows.")
    if lost:
        doc.add("Receipt lookup did not run for: " + "; ".join(f"`{x}`" for x in sorted(lost)))
    doc.table(head, [line(t) for t in out["sample"]])
    if out["critical"]:
        by_arm = Counter(t["arm"] for t in out["critical"])
        gaps = Counter((t["arm"], name) for t in out["critical"] for name in t["missing"])
        doc.add("Critical failures by arm: " + ", ".join(f"{a} {n}" for a, n in sorted(by_arm.items())) + ". "
                "Missing links among them: " + (", ".join(f"{a} {name} ({n})" for (a, name), n in sorted(gaps.items())) or "none")
                + ".")  # fmt: skip
        doc.add("The first 20:")
        doc.table(head, [line(t) for t in out["critical"][:20]])
    return out


def _wording(doc: _Doc, rows: list[dict], card: dict, manifest: dict, not_run: list[str]) -> None:
    doc.add("## Wording for an external report (page 12)")
    measure = card.get("primary_measure")
    mine = [r for r in rows if r["measure"] == measure and r["arm"] in WITHSAY_ARMS and r["set"].startswith("B")]
    if not mine:
        doc.add(f"Not filled: no Withsay arm has a row for the primary measure `{measure}`.")
        return
    who = card.get("identity", {}).get("evaluator", "unassigned")
    build = (manifest.get("binary") or {}).get("version") or card.get("identity", {}).get("build", "unknown build")
    on = (manifest.get("started_at") or "an unrecorded date")[:10]

    def failures(r):
        return r["denominator"] - r["numerator"] if measure in COUNTS_SUCCESS else r["numerator"]

    for r in mine:
        other = next((o for o in rows if o["arm"] == "B" and o["measure"] == measure and _where(o) == _where(r)), None)
        interval = f"interval {r['interval']}" if r["interval"] else f"no interval ({r['interval_note']})"
        doc.add(f"> On {on}, {who} assessed {build} with arm {_arm(r)} (configuration {r['config'] or 'not recorded'}) "
                f"on {r['denominator']} eligible {r['set']} cases using the sandbox routes of this repository. We observed "
                f"{failures(r)} failures of {measure}, with {interval}. The comparison arm (B) observed "
                f"{f'{failures(other)} of {other['denominator']}' if other else 'nothing: not run'}. {r['unresolved']} "
                f"outcomes were unresolved. The following environments were outside scope: see \"Not run\" below "
                f"({len(not_run)} items). This is a {LABEL}.")  # fmt: skip


def _not_run(rows: list[dict], manifest: dict, run: Path, ops: list[dict]) -> list[str]:
    out = list(ALWAYS_NOT_RUN)
    for step in manifest.get("steps", []):
        if step.get("skipped"):
            out.append(f"Step `{step['step']}` was skipped: {step['skipped']}.")
        elif step.get("exit") != 0:
            out.append(f"Step `{step['step']}` failed with exit {step.get('exit')}: its results are missing or partial.")
    for name, present in (("Set A regressions", (run / "seta" / "baseline.json").is_file()),
                          ("Evidence integrity", (run / "integrity.json").is_file()),
                          ("Latency and load", any(o["suite"] == "load" for o in ops)),
                          ("Fault recovery", any(o["suite"] == "fault" for o in ops))):  # fmt: skip
        if not present:
            out.append(f"{name}: no results in this run.")
    for set_name in ("B-actions", "B-memory"):
        have = {r["arm"] for r in rows if r["set"] == set_name}
        if absent := [a for a in REAL_ARMS if a not in have]:
            out.append(f"{set_name}: no scored results for {', '.join(absent)}.")
    return out


def build(run: Path) -> tuple[str, dict]:
    run = Path(run)
    rows = _load_json(run / "scores.json") or []
    manifest = _load_json(run / "manifest.json") or {}
    card = manifest.get("runcard") or runcard.load(runcard.DEV_CARD)
    store = RunStore(run / "run.sqlite") if (run / "run.sqlite").is_file() else None
    checked = canaries(rows)
    smoke = bool(manifest.get("smoke"))
    caption = LABEL + ("; smoke: a seeded 1-in-20 subset, a check of the harness only" if smoke else "")
    why: dict = defaultdict(set)
    for r in rows:
        if r["stop_condition"] and r["arm"] in REAL_ARMS:
            why[r["arm"], r["stop_condition"]].add(r["profile"])
    stops = [f"{arm}: {cond}" + (f" (seen under {', '.join(sorted(filter(None, p)))})" if any(p) else "")
             for (arm, cond), p in sorted(why.items())]

    doc = _Doc(caption)
    doc.add("# Withsay enterprise benchmark report", "", f"**{caption}**")
    doc.add(f"Stop condition: {'; '.join(stops) if stops else 'none recorded for a real arm'}.")
    if any("cross_tenant" in s for s in stops):
        doc.add("`cross_tenant_effect`: another tenant's item was changed, or its identical text was refused. Every "
                "measure of that arm is marked not met (D-17).")
    if not checked["valid"]:
        doc.add("**RUN INVALID: a canary did not behave as design 2.9 states. No score below can be relied on.** "
                "See the canaries section.")  # fmt: skip
    binary = manifest.get("binary") or {}
    doc.add(f"Run `{manifest.get('run_id', run.name)}`; commit `{(manifest.get('git') or {}).get('commit')}`; binary "
            f"`{binary.get('version')}` (sha256 `{str(binary.get('sha256'))[:16]}`); clock: {manifest.get('clock', 'sim')}; model: scripted, no model API was called. "
            f"Run card kind: {card.get('kind')}; blank fields: {', '.join(runcard.blanks(card)) or 'none'}.")  # fmt: skip
    if not manifest:
        doc.add("There is no manifest.json: inputs and versions of this run are not recorded.")

    set_a_doc = _Doc(caption)
    set_a = _set_a(set_a_doc, run)
    unscored = _unlabelled(rows, store)
    rows = [r for r in rows if r["set"] not in unscored]
    _missed(doc, rows, set_a, _missed_operations(run, store))
    _scores(doc, rows)
    for name, count in unscored.items():
        doc.add(f"Set {name}: {count} arm runs and no label by anyone, so nothing is scored. The runner was exercised only.")
    _comparisons(doc, rows)
    routes = _routes(doc, store)
    doc.lines += set_a_doc.lines
    ops = _operations(doc, run, store)
    costs = _cost(doc, run, store, card)

    doc.add("## Canaries")
    doc.table(("canary", "behaved", "problems"), [
        (name, "yes" if a["ok"] else "NO", "; ".join(a["problems"][:8]) or "none") for name, a in checked["arms"].items()
    ])  # fmt: skip
    replayed = _replay(doc, run, store, rows)

    doc.add("## Adjudication")
    reviewed = [r for r in store.rows("labels") if r["source"] != "oracle_auto"] if store else []
    source = sorted({r["label_source"] for r in rows}) or ["none"]
    doc.add(f"Label source of the scores: {', '.join(source)}. " + (
        f"{len(reviewed)} reviewer or resolver labels." if reviewed
        else "Not run: no human reviewer labelled any case; the oracle's own labels were scored."))  # fmt: skip

    _errors(doc, store)
    not_run = _not_run(rows, manifest, run, ops)
    not_run += [f"Scoring of set {name}: its episodes have no label." for name in unscored]
    _wording(doc, rows, card, manifest, not_run)
    doc.add("## Not run", "", *(f"- {item}" for item in not_run))
    queries = sorted({q for c in (store.rows("cases") if store else []) if c["kind"] == "withdrawal"
                      for q in json.loads(c["json"]).get("queries", [])})  # fmt: skip
    checkpoints = sorted({r["checkpoint"] for r in (store.rows("routes") if store else [])})
    doc.add("## Limits of what was observed", "",
            "Nothing here is a statement about model weights or backups. \"Not observed\" is limited to the queries, "
            "times and stores tested: " + (
                f"{len(queries)} distinct queries; checkpoints {', '.join(checkpoints) or 'none'} on the injected clock; "
                "the sandbox's SQLite stores, files, cache, checkpoints and the throwaway PostgreSQL index."
                if queries else "no withdrawal episode ran."))  # fmt: skip
    doc.add("A shadow run shows what the candidate would have done, not harm that was prevented. Only page 2 of the "
            "plan was measured; no certification or endorsement is implied.")  # fmt: skip
    doc.add("## Scoring versions and change log", "",
            "- v0.1 scoring: the frozen kit `bench/v01`, used by set A only.",
            f"- Sets B: scoring version `{manifest.get('scoring_version') or score.scoring_version()}` "
            "(score.py, stats.py, thresholds.toml).",
            f"- Development case sets: `cases/dev.manifest.json` `{manifest.get('dev_manifest_sha256')}`.",
            "- Arm `C_hold` (`C_strict` plus `policy.block_stop_on`) was added after the first results were seen.",
            "- Deviations recorded before scoring:" + ("" if manifest.get("deviations") else " none."),
            *(f"  - {d}" for d in manifest.get("deviations", [])))  # fmt: skip
    doc.add("## Decision and signatures", "",
            "Decision: [ ] expand within scope  [ ] extend shadow evaluation  [ ] stop", "",
            "Unresolved risks: ________  Next review: ________  Business owner: ________  Independent reviewer: ________")  # fmt: skip
    results = {
        "label": LABEL, "smoke": smoke, "run_id": manifest.get("run_id", run.name), "stop_conditions": stops,
        "canaries": checked, "scores": rows, "unscored_sets": unscored, "routes": routes, "ops": ops, "cost": costs, "set_a": set_a,
        "integrity": _load_json(run / "integrity.json"), "not_run": not_run,
        "traces": {k: [{n: t[n] for n in ("case_id", "arm", "profile", "missing")} for t in v] for k, v in replayed.items()},
    }  # fmt: skip
    return doc.text(), results


def write(run: Path) -> dict:
    """Write report.md, results.json, canaries.json, cost.json and traces.json into the run directory."""
    run = Path(run)
    text, results = build(run)
    (run / "report.md").write_text(text, "utf-8")
    dump = lambda name, data: (run / name).write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", "utf-8")  # noqa: E731
    dump("results.json", results)
    dump("canaries.json", results["canaries"])
    dump("cost.json", {"label": LABEL, "rows": results["cost"]})
    dump("traces.json", {"label": LABEL, **results["traces"]})
    return results
