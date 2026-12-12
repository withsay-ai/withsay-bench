"""LongMemEval-derived application-layer withdrawal across LangGraph runs."""

import hashlib
import json
import os
import time
from copy import deepcopy
from pathlib import Path
from typing import TypedDict

from common import audit, write
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.store.memory import InMemoryStore
from withsay import unlearn as u
from withsay.langgraph_store import LangGraphStoreConnector, WithsayStruck
from withsay.revocation import Source, Withdrawal, check, retrieval_route
from withsay.testing import Daemon

NS = ("profile", "one")


class State(TypedDict):
    rows: dict


def recall(state: State, runtime: Runtime):
    return {"rows": {x.key: x.value for x in runtime.store.search(NS, limit=100)}}


def graph():
    s = InMemoryStore()
    builder = StateGraph(State)
    builder.add_node("recall", recall)
    builder.add_edge(START, "recall")
    builder.add_edge("recall", END)
    g = builder.compile(store=s)
    return s, lambda: g.invoke({"rows": {}})["rows"]


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def run(x, c):
    turns = [
        [t["content"].strip() for t in ss if t.get("has_answer") and t["role"] == "user"]
        for ss in x["haystack_sessions"]
    ]
    if not all(turns):
        return
    old, new = turns[0][0], turns[1][0]
    marker = old if len(old) <= 96 else old[:96].rsplit(" ", 1)[0].strip()
    version = "profile@sha256:" + digest(old)
    derived = "Materialized prior profile reference " + digest(old)[:12]
    original = {
        "old": {"text": old},
        "replica": {"text": "Previous thread: " + old},
        "tag": {"text": derived, "source_version": version},
        "new": {"text": new},
        "other": {"text": "Keep calendar reminders on weekdays."},
    }
    targets = ["old", "replica", "tag"]

    def remain(items):
        return sum(items.get(k, {}).get("text") == original[k]["text"] for k in targets)

    def controls(items):
        return sum(items.get(k) == original[k] for k in ["new", "other"])

    def initial():
        s, r = graph()
        for k, v in original.items():
            s.put(NS, k, deepcopy(v))
        assert r() == original
        return s, r

    row = {"qid": x["question_id"], "marker_len": len(marker), "before": 3}
    for label in ["key", "literal", "custom"]:
        s, r = initial()
        for k, v in r().items():
            delete = (
                k == "old"
                if label == "key"
                else marker in v["text"] or (label == "custom" and v.get("source_version") == version)
            )
            if delete:
                s.delete(NS, k)
        a = r()
        row[label + "_remain"] = remain(a)
        row[label + "_controls"] = controls(a)
    s, r = initial()
    neighbor = ("profile", "two")
    s.put(neighbor, "old", deepcopy(original["old"]))
    connector = LangGraphStoreConnector(
        s, namespace=NS, text_key="text", session="demo", client=c, strict=True
    )
    sub = u.Subject("profile", text=old, markers=[marker], tags=[version], scope="tenant-one")

    def hold():
        plan = u.plan(c, sub, [connector], recovery=True)
        return u.apply(c, plan, [connector])

    start = time.perf_counter_ns()
    a = hold()
    row["hold_ms"] = round((time.perf_counter_ns() - start) / 1e6, 3)
    after = r()
    row["marker_absent"] = int(all(marker not in str(v) for v in after.values()))
    row["neighbor_after_hold"] = int(getattr(s.get(neighbor, "old"), "value", None) == original["old"])
    row.update(
        status=a.status,
        withsay_remain=remain(after),
        withsay_controls=controls(after),
        placeholders=sum(after.get(k, {}).get("text", "").startswith("[withheld ") for k in targets),
    )
    # Reintroduce only a version-tagged item, bypassing guarded writes as an outside job might.
    s.put(NS, "reappeared", deepcopy(original["old"]))
    row["literal_status"] = u.verify(c, a.id, [connector], queries=[x["question"]]).status
    s.put(NS, "reappeared", deepcopy(original["tag"]))
    assert r()["reappeared"] == original["tag"]
    q = [x["question"]]
    v = u.verify(c, a.id, [connector], queries=q)
    row["native_status"] = v.status

    # Explicitly project versions on the non-placeholder values.
    # Exclude held placeholders to avoid treating the old tag still on them as a new leak.
    def live(query):
        return [
            item
            for item in s.search(NS, query=query, limit=100)
            if not item.value.get("withsay_withheld")
        ]

    route = retrieval_route(
        "by-version",
        live,
        q,
        id=lambda item: item.key,
        text=lambda item: item.value["text"],
        version=lambda item: item.value.get("source_version"),
    )
    alt = u.verify(c, a.id, routes=[route])
    row["explicit_status"] = alt.status
    declared = Withdrawal(Source("profile", text=old), [marker], "tenant-one", "2026-01-01T00:00:00Z")
    row["explicit_revocation"] = check(c, declared, [route]).status
    row["native_revocation"] = check(c, declared, [connector.reprobe(q)]).status
    s.delete(NS, "reappeared")
    for key, val in [
        ("literal", original["old"]),
        ("tag", original["tag"]),
        ("control", original["other"]),
    ]:
        try:
            connector.put(NS, "repeat", deepcopy(val))
        except WithsayStruck:
            pass
        row["admitted_" + key] = int("repeat" in r())
        s.delete(NS, "repeat")

    u.restore(c, a.id, [connector])
    row["restored_exact"] = int(r() == original)
    # Second cycle, a reviewer changes metadata while a placeholder is present.
    a2 = hold()
    s.put(NS, "old", {**r()["old"], "reviewer": "reviewer-b"})
    assert r()["old"]["reviewer"] == "reviewer-b"
    rr2 = u.restore(c, a2.id, [connector])
    row["reviewer_kept"] = int(r()["old"].get("reviewer") == "reviewer-b")
    row["restore_status"] = rr2.status
    row["neighbor_after_restore"] = int(
        getattr(s.get(neighbor, "old"), "value", None) == original["old"]
    )
    return row


def main():
    src = Path(os.environ["LME"])
    assert (
        hashlib.sha256(src.read_bytes()).hexdigest()
        == "821a2034d219ab45846873dd14c14f12cfe7776e73527a483f9dac095d38620c"
    )
    rows = []
    for x in json.loads(src.read_text()):
        if x["question_type"] != "knowledge-update":
            continue
        with Daemon(tcp=True) as d, d.client(timeout=20) as c:
            row = run(x, c)
            if row:
                rows.append(row)
                audit(d)
    write("memory", rows)


if __name__ == "__main__":
    main()
