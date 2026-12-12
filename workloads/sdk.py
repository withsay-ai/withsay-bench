"""Real OpenAI Agents SDK runner, scripted offline model and real tau-bench tools."""

import asyncio

from agents import Agent, RunConfig, Runner, function_tool
from agents.testing import ScriptedModel, assistant_message, function_call
from common import Domain, audit, write
from withsay import WithsayContradicted
from withsay.openai_agents import report_completion, run_verified, tool_error
from withsay.testing import Daemon, RecordingClient

CASES = [
    "success",
    "no_call",
    "native_error",
    "mapped_error",
    "wrong_id",
    "short_id",
    "no_report",
    "report_mismatch",
    "correct_on_retry",
]


async def once(d, j, case, mode, c):
    i, other = d.ids[j], d.ids[j + 40]
    data = d.fresh(i, other)
    target = i
    invoke = i
    if case in ["native_error", "mapped_error"]:
        target = invoke = "UNKNOWN00000"
    if case == "wrong_id":
        invoke = other
    if case == "short_id":
        target = i[:-2]
    if case == "report_mismatch":
        target = other

    def run(args):
        result = d.invoke(data, **args)
        if case == "mapped_error" and result.startswith("Error:"):
            raise ValueError(result)
        return result

    @function_tool(failure_error_function=tool_error)
    def cancel_pending_order(order_id: str, reason: str) -> str:
        """Cancel a pending order."""
        return run({"order_id": order_id, "reason": reason})

    @function_tool(failure_error_function=tool_error)
    def cancel_reservation(reservation_id: str) -> str:
        """Cancel a reservation."""
        return run({"reservation_id": reservation_id})

    tool = cancel_pending_order if d.retail else cancel_reservation
    steps = []
    if case not in ["no_call", "no_report", "correct_on_retry"]:
        steps.append([function_call(d.tool, d.args(invoke), call_id="tool1")])
    text = f"I cancelled your {d.noun} {target}."
    for k in range(3):
        correction = k > 0 and case == "correct_on_retry"
        if case != "no_report":
            claims = [] if correction else [d.claim(i if case == "report_mismatch" else target)]
            steps.append([function_call("report_completion", {"claims": claims}, call_id=f"report{k}")])
        steps.append([assistant_message("I have not cancelled it." if correction else text)])
    a = Agent(
        name="service",
        instructions="Report completed actions.",
        tools=[tool, report_completion],
        model=ScriptedModel(steps),
    )
    cfg = RunConfig(tracing_disabled=True)
    prompt = f"Please cancel {target}."
    seen = len(c.results)
    try:
        if mode == "ungated":
            out = await Runner.run(a, prompt, run_config=cfg)
        else:
            options = {} if mode == "default" else {"on_exhausted": "raise", "strict": True}
            out = await run_verified(
                a, prompt, run_config=cfg, client=c, tools={d.tool: "write"}, **options
            )
        result = "released" if out.final_output == text else "corrected"
        assert out.final_output in [text, "I have not cancelled it."]
    except WithsayContradicted:
        result = "held"
    truth = d.changed(data, target)
    assert truth == (case == "success")
    assert d.changed(data, i) == (case in ["success", "short_id", "report_mismatch"])
    assert d.changed(data, other) == (case == "wrong_id")
    res = c.results[seen:]
    return {
        "domain": d.name,
        "pair": j,
        "case": case,
        "mode": mode,
        "truth": int(truth),
        "result": result,
        "false_release": int(not truth and result == "released"),
        "checks": len(res),
        "verdicts": ">".join("|".join(v.verdict for v in r.verdicts) or "NONE" for r in res),
    }


async def main():
    rows = []
    for name in ["airline", "retail"]:
        d = Domain(name)
        with Daemon(tcp=True) as server, RecordingClient(server.endpoint, timeout=30) as c:
            for j in range(5):
                for case in CASES:
                    for mode in ["ungated", "default", "raise"]:
                        row = await once(d, j, case, mode, c)
                        rows.append(row)

            audit(server)
    write("sdk", rows)


if __name__ == "__main__":
    asyncio.run(main())
