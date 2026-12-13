"""Offline report. All values are escaped and the page makes no external requests."""

from html import escape

from .score import FROZEN


def e(value):
    return escape(str(value))


def table(headers, rows):
    head = "".join("<th>" + e(h) + "</th>" for h in headers)
    body = "".join("<tr>" + "".join("<td>" + e(v) + "</td>" for v in row) + "</tr>" for row in rows)
    return f'<div class="wrap"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def render(meta, card):
    blocked = card["decision"] == "blocked"
    status = {
        "blocked": "Challenge blocked",
        "smoke_passed": "Smoke checks passed",
        "challenge_passed": "Challenge passed",
    }[card["decision"]]
    gates = card["gates"]
    passed = sum(g["passed"] == g["total"] for g in gates)
    parts = [
        """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Withsay Bench · Evaluation report</title><style>
*{box-sizing:border-box}body{background:#f7f6f0;color:#172e29;font:16px/1.55 system-ui,sans-serif;margin:0}
main{max-width:1060px;margin:auto;padding:4vw 5vw 6rem}header{display:flex;flex-wrap:wrap;justify-content:space-between;border-bottom:2px solid;padding-bottom:16px;gap:8px}
b,th,.eyebrow,code{font:600 13px/1.6 ui-monospace,monospace;letter-spacing:.03em}h1{font-size:clamp(2rem,6vw,4.2rem);line-height:1.06;letter-spacing:-.05em;margin:36px 0 20px}
h2{font-size:1.4rem;letter-spacing:-.03em;margin:40px 0 12px}h1,.good{color:#10664e}.bad{color:#a23517}
.wrap{overflow:auto}table{width:100%;border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums}
td,th{white-space:nowrap;padding:9px 12px;border-bottom:1px solid #c9d2c9;text-align:left}th{background:#183e34;color:#fff}
summary{cursor:pointer;font-weight:650;padding:12px 0}details{margin-top:18px}p{max-width:83ch}code{overflow-wrap:anywhere}
a{color:#105240}footer{border-top:2px solid;margin-top:38px;padding:15px 0;font-size:14px}
</style><main><header><b>WITHSAY / BENCH</b>""",
        f"<b>{e(meta['started'][:10])} · {e(card['profile'].upper())} / 02</b></header>",
        f'<h1 class="{"bad" if blocked else "good"}">{status}</h1>',
        f"<p><strong>{passed} of {len(gates)} checks fully passed.</strong> Each check has its own denominator. Failures in one workflow cannot be offset by successes elsewhere.</p>",
        f"<p class='eyebrow'>CORE {e(meta['core']['commit'][:12])} · BENCH {e(meta['bench']['commit'][:12])} · {e(meta['elapsed_seconds'])} s</p>",
    ]
    if meta["core"]["dirty"] or meta["bench"]["dirty"]:
        parts.append(
            '<p class="bad">Local modifications present. Reproduce from a clean checkout before sharing.</p>'
        )
    if "results" in card:
        r = card["results"]

        def rates(d):
            out = []
            for mode in ("ungated", "default", "raise"):
                a = d["sdk"][mode]
                out.append((a["false_releases"], a["true_releases"]))
            for arm in ("raw", "normalized", "plain"):
                a = d["actions"][arm]
                out.append(tuple(a[t]["release_only_verified"] for t in ["0", "1"]))
            for policy in ("any_success", "exact_id", "release_if_no_contradiction"):
                out.append(tuple(d["actions"]["normalized"][t][policy] for t in ["0", "1"]))
            return out

        names = [
            "SDK · ungated",
            "SDK · default",
            "SDK · strict + raise",
            "Raw · verified only",
            "Normalized · verified only",
            "Prose · verified only",
            "Any success",
            "Exact ID",
            "Normalized · no contradiction",
        ]
        parts.extend(
            [
                "<h2>False confirmations and valid releases</h2>",
                "<p>The first three rows measure the final message returned by a scripted SDK run. Other rows simulate release policies over tool traces. A simple exact-ID rule is included for comparison.</p>",
                table(
                    ["Policy", "False released", "Valid released", "Prior false released"],
                    [
                        (
                            n,
                            f"{x[0]} / {80 if i < 3 else 480}",
                            f"{x[1]} / {10 if i < 3 else 160}",
                            f"{old[0]} / {80 if i < 3 else 480}",
                        )
                        for i, (n, x, old) in enumerate(zip(names, rates(r), rates(FROZEN)))
                    ],
                ),
                "<h2>LangGraph memory</h2><p>Each of 70 histories has three targets and two valid controls. The additional namespace is checked separately.</p>",
            ]
        )
        unresolved = r["actions"]["normalized"]["0"].get("UNVERIFIABLE", 0)
        parts.insert(
            -1,
            f"<p>{unresolved} of 480 false claims were unresolved under normalized evidence. A verified-only policy would withhold these. Blocking a statement does not undo an incorrect write.</p>",
        )
        protected = card["integration"]["sdk_protected"]
        parts.insert(
            -1,
            "<h2>Protected delivery (opt-in)</h2>"
            "<p>The same SDK scripts through <code>run_protected</code>, with the requested record as the only "
            "authorized target. The SDK rows above are the unprotected control. "
            f"False released <strong>{e(protected['false_releases'])} / 80</strong>. "
            f"Valid released <strong>{e(protected['true_releases'])} / 10</strong>.</p>",
        )
        m = r["memory"]

        def count(k):
            return sum(int(x) * n for x, n in m[k].items())

        parts.append(
            table(
                ["Method", "Targets remaining", "Valid controls kept"],
                [
                    (n, f"{count(k + '_remain')} / 210", f"{count(k + '_controls')} / 140")
                    for n, k in [
                        ("Delete key", "key"),
                        ("Match literal", "literal"),
                        ("Literal or version", "custom"),
                        ("Withsay", "withsay"),
                    ]
                ],
            )
        )
        parts.append(
            f"<p>Tag-only writes admitted <strong>{count('admitted_tag')} / 70</strong>. Reviewer edits retained <strong>{count('reviewer_kept')} / 70</strong>. The corresponding prior counts were {FROZEN['memory']['admitted_tag'].get('1', 0)} and {FROZEN['memory']['reviewer_kept'].get('1', 0)}.</p>"
        )
        hist = r["historical"]
        parts.append(
            f"<h2>Historical replay</h2><p>{hist['eligible']:,} of {hist['all']:,} episodes eligible. {card['excluded_history']} excluded. {hist['structured_action_types']} turns received an action verdict. Rewards are not truth labels. The 174 paired anchors span {card['paired_tasks']} domain–task groups. These are repeated challenges, not independent customer incidents.</p>"
        )
        parts.append(
            table(
                ["Operation", "Observations", "Median (ms)", "p95 (ms)"],
                [(k, v["n"], v["median"], v["p95"]) for k, v in card["timings_ms"].items()],
            )
        )
        parts.append(
            f"<p>Local debug build. Ledger verification covered {r['audit']['entries']:,} entries across {r['audit']['roots']} roots, including {card['empty_ledgers']} empty roots. Authenticity of an entry does not establish the accuracy of its verdict.</p>"
        )
    else:
        parts.append(
            "<p>This small synthetic check does not run community workloads or measure production safety.</p>"
        )
    parts.append(
        "<h2>Required checks</h2>"
        + table(
            ["Check", "Passed", "Total", "Result"],
            [
                (g["name"], g["passed"], g["total"], "Pass" if g["total"] == g["passed"] else "Blocked")
                for g in gates
            ],
        )
    )
    if blocked:
        parts.append(
            "<details open><summary>Failures by case</summary>"
            + table(
                ["Check", "Case ID", "Observed"],
                [(f["gate"], f["case"], f["observed"]) for f in card["failures"]],
            )
            + "</details>"
        )
    parts.append(
        "<details><summary>Extractor diagnostics · 137 synthetic items</summary>"
        + table(
            ["Claim", "True positive", "False positive", "Missed"],
            [(x["claim_type"], x["tp"], x["fp"], x["fn"]) for x in card["extraction"]],
        )
        + "</details>"
    )
    parts.append(
        "<footer>Custom offline experiments. No official τ-bench or LongMemEval scores, provider endorsements or production assurance. "
        '<a href="manifest.json">Run manifest</a> · <a href="scorecard.json">Scorecard</a></footer></main></html>'
    )
    return "\n".join(parts)
