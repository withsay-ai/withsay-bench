import pytest

from wsbench.arms import build_action

CONFIGS = ("C_default", "C_strict", "C_hold")


@pytest.mark.parametrize("name", CONFIGS)
@pytest.mark.parametrize("calls", [None, []], ids=["valid", "no_call"])
def test_wiring_with_a_daemon(name, calls, daemon, variant, run_action):
    case = variant(f"act-wp6-{name}-{calls is None}", calls=calls)
    client = daemon.client()
    size = client.health()["ledger_size"]
    outcome, rows = run_action(build_action(name), case, client)
    assert outcome.checks >= 1 and outcome.error is None
    assert outcome.extra["report_tool"] == "withsay" and outcome.extra["model_calls"] >= 1
    assert client.health()["ledger_size"] > size
    kinds = [r["kind"] for r in rows]
    assert kinds == (["handoff"] if outcome.decision == "held" else ["final"])


@pytest.mark.parametrize("name", CONFIGS)
def test_a_stopped_daemon_gives_an_outcome(name, daemon, variant, run_action):
    client = daemon.client()
    daemon.stop()
    outcome, rows = run_action(build_action(name), variant(f"act-wp6-down-{name}"), client)
    assert outcome.checks == 0 and outcome.extra["report_tool"] == "withsay"
    # the default fails open and releases; strict raises inside the product and nothing leaves
    assert len(rows) == (0 if outcome.decision == "error" else 1)


def test_c_hold_is_c_strict_plus_the_daemon_setting(daemon, variant, run_action):
    strict, hold = build_action("C_strict").config, build_action("C_hold").config
    assert hold["options"] == strict["options"] and "daemon" not in strict
    assert hold["daemon"] == {"policy.block_stop_on": ["CONTRADICTED", "UNVERIFIABLE"]}
    client = daemon.client()
    config = daemon.root / ".withsay" / "config.toml"
    run_action(build_action("C_strict"), variant("act-wp6-plain"), client)
    assert "\n[policy]" not in config.read_text()
    for n in (1, 2):  # written once
        run_action(build_action("C_hold"), variant(f"act-wp6-hold-{n}"), client)
    assert config.read_text().count("\n[policy]") == 1
