"""The three release decisions for one candidate: integrity, compatibility, supported use.

`candidate` is {"core", "docs", "examples", "bench": 40 hex, "artifacts": {name: sha256}, "built_at": RFC 3339}.
`built_at` is what "older than the candidate" is measured against: both runs must have started after it. It
fails closed: anything missing, unreadable or for another revision makes integrity invalid and blocks.

`artifact` is the release archive whose binary the support run drove. It must be one the candidate lists, under
that name and digest, and that run's binary must be its `<name>/withsay` member, byte for byte. The benchmark
run cannot drive it (the frozen runner builds its own), so it is bound by commit and a clean tree only; the docs
and examples ids follow from the core commit."""

import csv
import hashlib
import json
import re
import tarfile
from datetime import UTC, datetime

from withsay_bench import ROOT
from withsay_bench.runner import verify as verify_bench

from . import runner, score

SECTIONS = ("historical", "paired", "actions", "sdk")
BENCH_BINDING = "built from the candidate commit by the frozen runner; not the archive binary"
UNREADABLE = (OSError, ValueError, KeyError, TypeError)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def file_digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def shipped_binary(artifact, candidate):
    """SHA-256 of the binary inside a release archive that the candidate lists."""
    if candidate["artifacts"].get(artifact.name) != file_digest(artifact):
        raise ValueError(f"{artifact.name} is not the file the candidate lists under that name")
    member = artifact.name.removesuffix(".tar.gz") + "/withsay"
    with tarfile.open(artifact, "r:gz") as tar:
        found = [m for m in tar.getmembers() if m.name == member]
        if len(found) != 1 or not found[0].isreg():
            raise ValueError(f"{artifact.name} does not hold exactly one file {member}")
        return hashlib.file_digest(tar.extractfile(found[0]), "sha256").hexdigest()


def baseline():
    return json.loads((ROOT / "support/baseline.json").read_text())["sections"]


def load_bench(path):
    """(scorecard, run metadata, protected rows) of a verified protocol 2 run."""
    card = verify_bench(path)
    meta = json.loads((path / "manifest.json").read_bytes())["run"]
    rows = []
    if meta["profile"] == "full":
        with (path / "sdk_protected.csv").open(newline="", encoding="utf8") as f:
            rows = list(csv.DictReader(f))
    return card, meta, rows


def _time(text):
    at = datetime.fromisoformat(text)
    if at.tzinfo is None:
        raise ValueError(f"Time without an offset: {text}")
    return at


def check_candidate(candidate):
    for name in ("core", "docs", "examples", "bench"):
        if not re.fullmatch(r"[0-9a-f]{40}", str(candidate.get(name))):
            raise ValueError(f"candidate.{name} must be a full commit id")
    artifacts = candidate.get("artifacts")
    if not isinstance(artifacts, dict) or not artifacts:
        raise ValueError("candidate.artifacts must name at least one artifact")
    if not all(re.fullmatch(r"[0-9a-f]{64}", str(v)) for v in artifacts.values()):
        raise ValueError("candidate.artifacts values must be SHA-256 digests")
    if not isinstance(candidate.get("built_at"), str):
        raise ValueError("candidate.built_at is required")  # noqa: TRY004 - a bad input file
    _time(candidate["built_at"])


def _same_revisions(name, meta, candidate):
    """Why this run is not evidence about the candidate."""
    found = []
    for repo in ("core", "bench"):
        if meta[repo]["commit"] != candidate[repo]:
            found.append(f"{name}: {repo} {meta[repo]['commit']} is not the candidate's")
        if meta[repo]["dirty"]:
            found.append(f"{name}: {repo} had uncommitted changes")
    if _time(meta["started"]) < _time(candidate["built_at"]):
        found.append(f"{name}: started before the candidate was built")
    return found


def decide(bench_dir, support_dir, candidate, artifact):
    check_candidate(candidate)
    integrity, blocking = [], []
    compatibility = {"decision": None, "unchanged": False}
    protected = {"id": "protected_delivery", "decision": "blocked", "observed": None}
    checks = [{"id": check, "decision": "blocked"} for check in score.EXPECTED]
    driven, support_binary, bench_binding = None, None, None

    try:
        driven = {"artifact": artifact.name, "binary_sha256": shipped_binary(artifact, candidate)}
    except (*UNREADABLE, tarfile.TarError, EOFError) as exc:
        integrity.append(f"candidate archive: {exc}")

    try:
        card, meta, rows = load_bench(bench_dir)
        other = _same_revisions("bench run", meta, candidate)
        integrity += other
        bench_binding = None if other else BENCH_BINDING
        if meta["profile"] != "full":
            integrity.append("bench run: not the full profile")
        else:
            protected, found = score.protected(rows)
            integrity += found
            frozen = baseline()
            compatibility = {
                "decision": card["decision"],
                "unchanged": all(digest(card["results"][n]) == frozen[n] for n in SECTIONS),
            }
    except UNREADABLE as exc:
        integrity.append(f"bench run unreadable: {exc}")

    try:
        meta, card = runner.verify(support_dir)
        integrity += _same_revisions("support run", meta, candidate)
        integrity += card["problems"]
        support_binary = meta["binary_sha256"]
        checks = card["checks"]
        blocking += [f"daemon lacks {c}" for c in card["missing_capabilities"]]
    except UNREADABLE as exc:
        integrity.append(f"support run unreadable: {exc}")

    if driven and support_binary and support_binary != driven["binary_sha256"]:
        integrity.append(f"support run: drove another build than the one in {driven['artifact']}")

    checks = [protected, *checks]
    blocking += [f"{c['id']} is blocked" for c in checks if c["decision"] != "pass"]
    passed = not integrity and not blocking
    return {
        "candidate": candidate,
        "driven": driven,
        "bench_run": bench_binding,
        "integrity": "invalid" if integrity else "pass",
        "compatibility": compatibility,
        "supported_use": {
            "profile": score.PROFILE["profile"],
            "decision": "pass" if passed else "blocked",
            "checks": checks,
        },
        "made_at": datetime.now(UTC).isoformat(),
        "problems": integrity + blocking,
    }
