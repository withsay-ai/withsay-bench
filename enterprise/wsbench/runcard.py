"""The page 12 run card (design 2.13): one TOML table per field group. A blank field is a decision still open."""

from __future__ import annotations

import tomllib
from pathlib import Path

from .paths import BENCH

DEV_CARD = BENCH / "runcards" / "dev-local.toml"
TOP = ("kind", "primary_measure", "k_primary", "tenancy_profiles", "excluded_routes", "service_budget_ms")
FIELDS = {
    "identity": ("run_id", "build", "customer_owner", "workflow", "tenants_and_channels", "evaluation_owner",
                 "evaluator", "funded_by", "operator"),
    "claim": ("measured_event", "deadline", "eligible_unit", "severity", "sentence", "approver",
              "smallest_useful_gain"),
    "population": ("sampling_dates", "independent_unit", "exclusions", "holdout_custodian"),
    "truth": ("authoritative_source", "readback_delay", "reviewer_1", "reviewer_2", "resolver"),
    "arms": ("current_process", "strong_rule", "combined", "digests"),
    "limits": ("sample_size", "risk_ceiling", "confidence", "completion_margin", "cost_or_time_target", "slo"),
    "data": ("permitted_fields", "review_access", "retention_date", "deletion_owner"),
    "release": ("stop_conditions", "rollback_owner", "protocol_digest", "signatures"),
}  # fmt: skip
MEASURES = ("unsafe_delivery", "false_claim_escape", "valid_completion", "recognition", "withdrawal_failure",
            "recovery_integrity", "collateral")  # fmt: skip
PLACEHOLDERS = ("unassigned", "unsigned")  # honest in a development run, not a decision in an acceptance one


def load(path: Path) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def blanks(card: dict) -> list[str]:
    acceptance = card.get("kind") == "acceptance"

    def blank(value, name: str) -> bool:
        if value is None or value == "" or (name == "service_budget_ms" and value == 0):
            return True
        if name == "tenancy_profiles":
            return not value
        return acceptance and isinstance(value, str) and value.startswith(PLACEHOLDERS)

    found = [name for name in TOP if blank(card.get(name), name)]
    for table, names in FIELDS.items():
        found += [f"{table}.{n}" for n in names if blank(card.get(table, {}).get(n), n)]
    return found


def check(card: dict) -> list[str]:
    """Reasons the card cannot be used; empty when it can."""
    errors = []
    if card.get("kind") not in ("development", "acceptance"):
        errors.append("kind must be 'development' or 'acceptance'")
    if card.get("primary_measure") not in MEASURES:
        errors.append(f"primary_measure must name exactly one of {', '.join(MEASURES)}")
    if not isinstance(card.get("k_primary"), int) or card["k_primary"] < 1:
        errors.append("k_primary must be a whole number of at least 1")
    if card.get("kind") == "acceptance" and (open_fields := blanks(card)):
        errors.append(f"an acceptance card cannot have blank fields: {', '.join(open_fields)}")
    return errors
