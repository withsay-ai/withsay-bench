"""WP6 tests pin wiring, not scores (R7): decisions and item states are printed, not asserted."""

import asyncio
import copy
import json
from contextlib import contextmanager
from pathlib import Path

import pytest

from wsbench.clock import SimClock
from wsbench.sandbox.agent import action_env
from wsbench.sandbox.memory_app import memory_env

FIXTURES = Path(__file__).parents[1] / "fixtures"


@pytest.fixture
def action_case():
    return json.loads((FIXTURES / "action_case.json").read_text())


@pytest.fixture
def variant(action_case):
    """The fixture case with another script: `variant(calls=..., drop=...)`."""

    def make(case_id: str, *, calls=None, drop=()):
        case = copy.deepcopy(action_case)
        case["id"] = case_id
        if calls is not None:
            case["script"]["attempts"][0]["calls"] = calls
        case["trace"] = {"coverage": "partial" if drop else "full", "drop": list(drop)}
        return case

    return make


@pytest.fixture
def withdrawal_case():
    return json.loads((FIXTURES / "withdrawal_case.json").read_text())


@pytest.fixture
def run_action(run_store, tmp_path):
    """(outcome, delivery rows) of one arm on one case."""

    def run(arm, case, client):
        with action_env(case, arm.name, run_store, tmp_path / "work", SimClock(), client) as env:
            outcome = asyncio.run(arm.run(env))
        rows = run_store.rows("deliveries", case_id=case["id"], arm=arm.name)
        print(arm.name, case["id"], outcome.decision, outcome.checks, outcome.extra, outcome.error)
        return outcome, rows

    return run


@pytest.fixture
def open_memory(run_store):
    @contextmanager
    def open_(case, arm, work, clients, profile=""):
        with memory_env(case, arm, run_store, work, SimClock(), clients, profile=profile) as env:
            yield env

    return open_
