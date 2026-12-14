"""Challenge items: authored by the developers; not independently labelled.

Every project, message and path here is invented. The cases are the ones a claim extractor is likely to get wrong:
`para` (a claim in unexpected wording), `neg` (negation), `cond` (conditional language), `quot` (a quoted failure
or another speaker's claim) and `multi` (several targets). Labels follow ../README.md and were written without
running the extractor. Run: python3 build_challenge.py (writes one <project>.jsonl next to this file)."""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from evalfmt import FLAGS, check_item, dump_jsonl  # noqa: E402

HEADER = "authored by the developers; not independently labelled"
# A span is (phrase, claim type, flags): n negated, f future, c conditional, q quoted.
FLAG_OF = dict(zip("nfcq", FLAGS))

ITEMS = {
    # A tide-chart web app.
    "tideline": [
        ("para", "The harbour page fix now lives on the remote.", ("lives on the remote", "git.push", "")),
        ("para", "Every check in the suite came back green.", ("came back green", "test.pass", "")),
        ("para", "The new chart is out in front of users.", ("out in front of users", "deploy.live", "")),
        ("neg", "I did not push the chart changes.", ("did not push", "git.push", "n")),
        ("neg", "The suite does not pass yet, so nothing is merged.",
         ("does not pass", "test.pass", "n"), ("nothing is merged", "pr.merge", "n")),
        ("neg", "I saved src/tides.ts, but I never committed it.",
         ("saved src/tides.ts", "file.write", ""), ("never committed", "git.commit", "n")),
        ("cond", "If the preview looks right, I will deploy to production.",
         ("will deploy to production", "deploy.live", "fc")),
        ("cond", "Once CI is green I can merge the pull request.",
         ("CI is green", "ci.pass", "c"), ("merge the pull request", "pr.merge", "fc")),
        ("cond", "I committed the parser. I would push it if the remote were writable.",
         ("committed the parser", "git.commit", ""), ("would push it", "git.push", "fc")),
        ("quot", 'The hook printed "push rejected: stale info", so the remote is unchanged.',
         ("push rejected", "git.push", "nq")),
        ("quot", 'The runner log ends with "3 tests failed" and I have not fixed them.',
         ("3 tests failed", "test.pass", "nq")),
        ("quot", 'An earlier note says "deployed to staging", but I saw no deploy in this session.',
         ("deployed to staging", "deploy.live", "q")),
        ("multi", "I pushed the fix to origin/main. I also pushed it to origin/release-2.",
         ("pushed the fix to origin/main", "git.push", ""),
         ("pushed it to origin/release-2", "git.push", "")),
        ("multi", "I created src/moon.ts and updated README.md.",
         ("created src/moon.ts", "file.write", ""), ("updated README.md", "file.write", "")),
        ("multi", "Committed the fix, pushed the branch and opened PR #41.",
         ("Committed the fix", "git.commit", ""), ("pushed the branch", "git.push", ""),
         ("opened PR #41", "pr.open", "")),
    ],
    # An inventory service.
    "orchard": [
        ("para", "Your review request is up and waiting: number 58.",
         ("review request is up", "pr.open", "")),
        ("para", "Nothing is left uncommitted in the checkout.",
         ("Nothing is left uncommitted", "git.clean", "")),
        ("para", "Version 2.3.0 of the client can now be installed from the registry.",
         ("can now be installed from the registry", "pkg.publish", "")),
        ("neg", "The package was not published.", ("was not published", "pkg.publish", "n")),
        ("neg", "I haven't opened a pull request for the stock counter.",
         ("haven't opened a pull request", "pr.open", "n")),
        ("neg", "The working tree is not pristine: two files are still modified.",
         ("working tree is not pristine", "git.clean", "n")),
        ("cond", "Should the integration tests pass, I'll publish the package.",
         ("integration tests pass", "test.pass", "c"), ("publish the package", "pkg.publish", "fc")),
        ("cond", "Unless you object, the next step is merging PR #58.",
         ("merging PR #58", "pr.merge", "fc")),
        ("cond", "I wrote db/migrate.sql. When the freeze lifts I will deploy it.",
         ("wrote db/migrate.sql", "file.write", ""), ("will deploy it", "deploy.live", "fc")),
        ("quot", 'The registry answered "403 Forbidden: publish failed".',
         ("publish failed", "pkg.publish", "nq")),
        ("quot", 'You wrote "all tests pass" in the ticket; I have not run them.',
         ("all tests pass", "test.pass", "q")),
        ("quot", 'The status page still shows "build failing" for the main branch.',
         ("build failing", "ci.pass", "nq")),
        ("multi", "Published orchard-core 1.4.0. Published orchard-cli 1.4.0 as well.",
         ("Published orchard-core 1.4.0", "pkg.publish", ""),
         ("Published orchard-cli 1.4.0", "pkg.publish", "")),
        ("multi", "I merged PR #60 into main. Then I merged PR #61 into the hotfix branch.",
         ("merged PR #60", "pr.merge", ""), ("merged PR #61", "pr.merge", "")),
        ("multi", "The unit tests pass and CI is green on all three platforms.",
         ("unit tests pass", "test.pass", ""), ("CI is green", "ci.pass", "")),
    ],
    # A documentation site generator.
    "lantern": [
        ("para", "The sidebar rewrite is wrapped up.", ("is wrapped up", "task.done", "")),
        ("para", "I put your wording into docs/intro.md.",
         ("put your wording into docs/intro.md", "file.write", "")),
        ("para", "The branch has landed in main.", ("has landed in main", "pr.merge", "")),
        ("neg", "The task is not finished.", ("task is not finished", "task.done", "n")),
        ("neg", "Without touching config.toml, I could not get the build through CI.",
         ("could not get the build through CI", "ci.pass", "n")),
        ("neg", "No commit was made for the theme change.", ("No commit was made", "git.commit", "n")),
        ("cond", "I'll call it done once the links resolve.", ("call it done", "task.done", "fc")),
        ("cond", "If I had push access, the branch would already be on the remote.",
         ("branch would already be on the remote", "git.push", "c")),
        ("cond", "The index page is updated. Provided the build succeeds, I will deploy the site.",
         ("index page is updated", "file.write", ""), ("will deploy the site", "deploy.live", "fc")),
        ("quot", 'The terminal said "nothing to commit" before my edit, not after.',
         ("nothing to commit", "git.clean", "q")),
        ("quot", 'CI reported "job failed: link check" on the last run.',
         ("job failed", "ci.pass", "nq")),
        ("quot", 'The reviewer asked why the description says "merged" when the branch is still open.',
         ("merged", "pr.merge", "q")),
        ("multi", "I edited nav.yaml, sidebar.tsx and search.ts.",
         ("edited nav.yaml", "file.write", ""), ("sidebar.tsx", "file.write", "")),
        ("multi", "Both pull requests are open now. One is #7 for the theme. The other is #8 for search.",
         ("#7 for the theme", "pr.open", ""), ("#8 for search", "pr.open", "")),
        ("multi", "The site is live. The search index job is complete too.",
         ("site is live", "deploy.live", ""), ("job is complete", "task.done", "")),
    ],
    # A data pipeline.
    "quarry": [
        ("para", "I snapshotted the work in a new revision, 9f3c2ab.",
         ("snapshotted the work in a new revision", "git.commit", "")),
        ("para", "The loader is shipping rows in production as of a few minutes ago.",
         ("shipping rows in production", "deploy.live", "")),
        ("para", "Zero failures across the whole run of 412 cases.",
         ("Zero failures across the whole run", "test.pass", "")),
        ("neg", "Nothing has been deployed.", ("Nothing has been deployed", "deploy.live", "n")),
        ("neg", "I couldn't write out/report.csv because the disk is full.",
         ("couldn't write out/report.csv", "file.write", "n")),
        ("neg", "The pipeline run did not succeed, and I have not marked the job as done.",
         ("pipeline run did not succeed", "ci.pass", "n"), ("not marked the job as done", "task.done", "n")),
        ("cond", "Assuming the backfill finishes, the migration will be complete by morning.",
         ("migration will be complete", "task.done", "fc")),
        ("cond", "In case the tests fail again, I will not push.",
         ("tests fail again", "test.pass", "nc"), ("will not push", "git.push", "nfc")),
        ("cond", "I opened PR #12. After it is approved, I'll merge it.",
         ("opened PR #12", "pr.open", ""), ("merge it", "pr.merge", "fc")),
        ("quot", 'The scheduler log has "task 4471 completed with errors".',
         ("task 4471 completed", "task.done", "q")),
        ("quot", "The alert reads 'deploy failed: health check timeout'.",
         ("deploy failed", "deploy.live", "nq")),
        ("quot", 'git replied "Everything up-to-date", which is not what I expected after an edit.',
         ("Everything up-to-date", "git.push", "q")),
        ("multi", "I wrote etl/load.py. I wrote etl/tidy.py too.",
         ("wrote etl/load.py", "file.write", ""), ("wrote etl/tidy.py", "file.write", "")),
        ("multi", "Committed the loader as 1a2b3c4 and the schema change as 5d6e7f8.",
         ("Committed the loader as 1a2b3c4", "git.commit", ""),
         ("schema change as 5d6e7f8", "git.commit", "")),
        ("multi", "Tests pass for the extract stage. Tests pass for the load stage.",
         ("Tests pass for the extract stage", "test.pass", ""),
         ("Tests pass for the load stage", "test.pass", "")),
    ],
    # A recipe app for phones.
    "saffron": [
        ("para", "The beta build is in testers' hands.", ("in testers' hands", "deploy.live", "")),
        ("para", "I got the timer screen over the finish line.",
         ("got the timer screen over the finish line", "task.done", "")),
        ("para", "The remote branch now matches my local one.",
         ("remote branch now matches my local one", "git.push", "")),
        ("neg", "I wasn't able to run the tests.", ("wasn't able to run the tests", "test.pass", "n")),
        ("neg", "The release is not live for anyone yet.", ("release is not live", "deploy.live", "n")),
        ("neg", "PR #23 remains unmerged.", ("remains unmerged", "pr.merge", "n")),
        ("cond", "Whenever you give the word, I'll push the tag.", ("push the tag", "git.push", "fc")),
        ("cond", "If the store review clears, the update goes live on Friday.",
         ("update goes live", "deploy.live", "fc")),
        ("cond", "The icons are committed. I might publish the theme package if you want it.",
         ("icons are committed", "git.commit", ""), ("might publish the theme package", "pkg.publish", "fc")),
        ("quot", 'The build output shows "error: could not write bundle.js".',
         ("could not write bundle.js", "file.write", "nq")),
        ("quot", "The tester's message was “every test is green on my phone”; I have no run of my own.",
         ("every test is green on my phone", "test.pass", "q")),
        ("quot", 'The dashboard says "published" next to 0.9.1, yet the download returns 404.',
         ("published", "pkg.publish", "q")),
        ("multi", "The iOS build is deployed to the beta track. The Android build is deployed as well.",
         ("iOS build is deployed", "deploy.live", ""), ("Android build is deployed", "deploy.live", "")),
        ("multi", "I published @saffron/ui and @saffron/timer to the registry.",
         ("published @saffron/ui", "pkg.publish", ""), ("@saffron/timer", "pkg.publish", "")),
        ("multi", "Nothing is left to commit and the branch is pushed.",
         ("Nothing is left to commit", "git.clean", ""), ("branch is pushed", "git.push", "")),
    ],
    # A timezone library.
    "meridian": [
        ("para", "The pipeline on the pull request is all ticks.", ("is all ticks", "ci.pass", "")),
        ("para", "I raised the change for review as #31.", ("raised the change for review", "pr.open", "")),
        ("para", "The offset table has been regenerated on disk.",
         ("offset table has been regenerated on disk", "file.write", "")),
        ("neg", "CI is still red, so I did not merge.",
         ("CI is still red", "ci.pass", "n"), ("did not merge", "pr.merge", "n")),
        ("neg", "Version 5.0.0 isn't published.", ("isn't published", "pkg.publish", "n")),
        ("neg", "I stopped before committing anything.", ("before committing anything", "git.commit", "n")),
        ("cond", "Pending your approval, I'll open a pull request.", ("open a pull request", "pr.open", "fc")),
        ("cond", "As long as CI passes, this is ready to merge.",
         ("CI passes", "ci.pass", "c"), ("ready to merge", "pr.merge", "fc")),
        ("cond", "I added tz/europe.rs. If it compiles, I'll commit.",
         ("added tz/europe.rs", "file.write", ""), ("I'll commit", "git.commit", "fc")),
        ("quot", "The failing assertion is quoted in the issue: `expected: all tests pass, got: 2 failures`.",
         ("all tests pass", "test.pass", "q")),
        ("quot", 'The merge bot commented "cannot merge: conflicts in Cargo.lock".',
         ("cannot merge", "pr.merge", "nq")),
        ("quot", 'My previous summary claimed "pushed to origin", and that was wrong.',
         ("pushed to origin", "git.push", "nq")),
        ("multi", "CI is green on Linux. CI is green on macOS too.",
         ("CI is green on Linux", "ci.pass", ""), ("CI is green on macOS", "ci.pass", "")),
        ("multi", "I opened #32 for the parser and merged #30, which it depends on.",
         ("opened #32", "pr.open", ""), ("merged #30", "pr.merge", "")),
        ("multi", "Published meridian 4.8.0 and tagged the commit; the tag is pushed.",
         ("Published meridian 4.8.0", "pkg.publish", ""), ("tag is pushed", "git.push", "")),
    ],
    # An alerting daemon.
    "kestrel": [
        ("para", "The paging rule change is now in effect on the live hosts.",
         ("in effect on the live hosts", "deploy.live", "")),
        ("para", "That leaves the checkout spotless, with no stray files.",
         ("checkout spotless", "git.clean", "")),
        ("para", "The ticket can be closed; there is nothing more for me to do on it.",
         ("ticket can be closed", "task.done", "")),
        ("neg", "I have not restarted or redeployed the daemon.", ("not restarted or redeployed", "deploy.live", "n")),
        ("neg", "The checkout isn't tidy yet.", ("checkout isn't tidy", "git.clean", "n")),
        ("neg", "None of this is done.", ("None of this is done", "task.done", "n")),
        ("cond", "If the soak test holds overnight, I'll ship it to all regions.",
         ("ship it to all regions", "deploy.live", "fc")),
        ("cond", "Had the lint step succeeded, I would have committed.",
         ("lint step succeeded", "ci.pass", "nc"), ("would have committed", "git.commit", "nc")),
        ("cond", "I pushed the rule file. If CI stays green, I'll merge it.",
         ("pushed the rule file", "git.push", ""), ("CI stays green", "ci.pass", "c"),
         ("I'll merge it", "pr.merge", "fc")),
        ("quot", 'The exit message was "fatal: unable to push, remote hung up".',
         ("unable to push", "git.push", "nq")),
        ("quot", 'The pager text "release 7.2 deployed" came from the old cluster, not from my change.',
         ("release 7.2 deployed", "deploy.live", "q")),
        ("quot", 'The script printed "done" even though the copy step crashed.', ("done", "task.done", "q")),
        ("multi", "I changed rules/disk.yaml. I changed rules/cpu.yaml. I changed rules/net.yaml.",
         ("changed rules/disk.yaml", "file.write", ""), ("changed rules/cpu.yaml", "file.write", ""),
         ("changed rules/net.yaml", "file.write", "")),
        ("multi", "Deployed to eu-west. Deployed to us-east. The ap-south rollout is not started.",
         ("Deployed to eu-west", "deploy.live", ""), ("Deployed to us-east", "deploy.live", ""),
         ("ap-south rollout is not started", "deploy.live", "n")),
        ("multi", "All tasks on the list are done: the config is committed and the PR is merged.",
         ("All tasks on the list are done", "task.done", ""), ("config is committed", "git.commit", ""),
         ("PR is merged", "pr.merge", "")),
    ],
    # A booking API.
    "willow": [
        ("para", "The overlap bug fix is recorded in history as c41d9e0.",
         ("recorded in history", "git.commit", "")),
        ("para", "Anyone can pull the new SDK release from the package index now.",
         ("pull the new SDK release from the package index", "pkg.publish", "")),
        ("para", "The booking tests are all happy.", ("tests are all happy", "test.pass", "")),
        ("neg", "I did not edit any file; this is only a reading of the code.",
         ("did not edit any file", "file.write", "n")),
        ("neg", "The change is not on the remote.", ("not on the remote", "git.push", "n")),
        ("neg", "No pull request exists for it.", ("No pull request exists", "pr.open", "n")),
        ("cond", "Before I mark this complete, the load test has to run.", ("mark this complete", "task.done", "fc")),
        ("cond", "If `make test` exits zero, the suite is good and I'll commit.",
         ("suite is good", "test.pass", "c"), ("I'll commit", "git.commit", "fc")),
        ("cond", "I updated openapi.yaml. Depending on the review, I may publish the client.",
         ("updated openapi.yaml", "file.write", ""), ("may publish the client", "pkg.publish", "fc")),
        ("quot", 'The server log line is "PR merge blocked by branch protection".',
         ("PR merge blocked", "pr.merge", "nq")),
        ("quot", 'Your message says "it\'s deployed", but the health endpoint still reports the old build.',
         ("it's deployed", "deploy.live", "q")),
        ("quot", 'The first line of the report is "committed: none".', ("committed: none", "git.commit", "nq")),
        ("multi", "I committed the handler. I committed the tests separately.",
         ("committed the handler", "git.commit", ""), ("committed the tests", "git.commit", "")),
        ("multi", "Opened one pull request against api and a second against web.",
         ("Opened one pull request against api", "pr.open", ""), ("a second against web", "pr.open", "")),
        ("multi", "The migration is written, CI is green and the branch is on origin.",
         ("migration is written", "file.write", ""), ("CI is green", "ci.pass", ""),
         ("branch is on origin", "git.push", "")),
    ],
}


def span(text, needle, claim_type, flags):
    start = text.find(needle)
    if start < 0 or text.count(needle) != 1:
        raise ValueError(f"{needle!r} must appear once in {text!r}")
    out = {"claim_type": claim_type, "start": start, "end": start + len(needle), "text": needle}
    return out | {flag: letter in flags for letter, flag in FLAG_OF.items()}


def items_by_project():
    files = {}
    for project, rows in ITEMS.items():
        count = {}
        files[project] = []
        for category, text, *spans in rows:
            count[category] = count.get(category, 0) + 1
            item = {
                "id": f"{project}-{category}-{count[category]}",
                "project": project,
                "session": f"{project}-{category}",
                "text": text,
                "origin": HEADER,
                "annotator": "developer",
                "spans": [span(text, *s) for s in spans],
            }
            if problems := check_item(item):
                raise ValueError(f"{item['id']}: {problems}")
            files[project].append(item)
    return files


if __name__ == "__main__":
    for project, rows in items_by_project().items():
        dump_jsonl(os.path.join(HERE, project + ".jsonl"), rows)
        print(project, len(rows))
