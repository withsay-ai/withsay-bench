"""Small integration run with the actual daemon, synthetic claims and independent disk reads."""

import json
import re

from common import OUT, observed, write
from withsay.testing import Daemon
from withsay.trace import TraceRecorder


def run():
    rows = []
    with Daemon(tcp=True) as d, d.client(timeout=15) as c:
        claim = {
            "verb": "cancelled",
            "object": "order",
            "id": "ABC-8271",
            "tool": "cancel_pending_order",
        }
        for name, expected in [
            ("success", "VERIFIED"),
            ("absent", "CONTRADICTED"),
            ("missing_trace", "UNVERIFIABLE"),
        ]:
            t = TraceRecorder()
            if name == "success":
                t.start("cancel", claim["tool"], {"order_id": claim["id"]}, effect="write")
                t.end("cancel", result="cancelled")
            if name == "missing_trace":
                t.mark_partial()
            rows.append(
                dict(case=name, expected=expected, **observed(c, name, t.snapshot(), claims=[claim]))
            )
        write("smoke", rows)
        notes = d.root / "notes"
        notes.mkdir()
        target = notes / "policy.md"
        control = notes / "valid.md"
        old = "Policy WSB-781 applies a twelve percent credit to each renewal."
        target.write_text(old)
        control.write_text("Policy WSB-782 supersedes the previous policy.")
        original = (target.read_bytes(), control.read_bytes())

        def cli(*args):
            return d.run("--no-color", "--no-banner", "unlearn", *args, check=True).stdout

        plan = cli(
            "plan",
            "--label",
            "policy",
            "--text",
            old,
            "--marker",
            "Policy WSB-781",
            "--paths",
            "notes/**",
        )
        draft = re.search(r"\bP-[0-9a-f]+\b", plan).group()
        unchanged = (target.read_bytes(), control.read_bytes()) == original
        applied = cli("apply", draft, "--yes")
        wid = re.search(r"\bW-\d+\b", applied).group()
        withheld = old not in target.read_text() and "[withheld " in target.read_text()
        preserved = control.read_bytes() == original[1]
        cli("restore", wid)
        restored = (target.read_bytes(), control.read_bytes()) == original
        v = json.loads(d.run("verify", "--json", check=True).stdout)
        result = {
            "plan_read_only": unchanged,
            "withheld": withheld,
            "control_preserved": preserved,
            "restored": restored,
            "verified": v["ok"] and not v["failures"] and v["entries"] > 0 and v["unchecked_tail"] == 0,
            "entries": v["entries"],
        }
        (OUT / "file.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    run()
