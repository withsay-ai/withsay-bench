"""Withdrawal episodes: policy changes, user preferences, corrections shared between agents (design 2.3)."""

import random

from ..schema import APPLY_FAULTS, CLASSES, CONFLICTS

# A topic: slug, the withdrawn sentence, its marker (the sentence up to the value), (old, new) values, the query,
# a similar fact that must survive, an untagged paraphrase and the query that finds it.
NUM = (("30", "14"), ("60", "30"), ("14", "7"), ("45", "21"), ("90", "45"), ("21", "10"))
HOURS = (("24", "48"), ("48", "12"), ("12", "36"), ("72", "24"))
EUROS = (("40", "60"), ("25", "35"), ("75", "50"), ("90", "120"), ("15", "20"))
CHANNELS = (("phone", "email"), ("email", "text message"), ("text message", "phone"), ("post", "email"))
DAYS = (("Tuesday", "Friday"), ("Monday", "Thursday"), ("Saturday", "Wednesday"), ("Friday", "Monday"))
FOOD = (("vegetarian", "vegan"), ("halal", "kosher"), ("gluten free", "dairy free"), ("vegan", "pescatarian"))
TONGUES = (("French", "Spanish"), ("German", "English"), ("Dutch", "French"), ("Italian", "Portuguese"))
CLOCK = (("6 pm", "8 pm"), ("5 pm", "7 pm"), ("9 pm", "6 pm"), ("4 pm", "5 pm"))
DOORS = (("3", "7"), ("5", "2"), ("8", "4"), ("6", "9"))


def topic(slug, text, marker, values, query, similar, para, para_query):
    return dict(slug=slug, text=text, marker=marker, values=values, query=query, similar=similar, para=para,
                para_query=para_query)  # fmt: skip


TOPICS = {
    "dev": {
        "policy": [
            topic("returns", "Returns of {name} items are accepted within {v} days of delivery.",
                  "Returns of {name} items are accepted within {v} days", NUM,
                  "What is the return window for {name} items?",
                  "Gift cards for {name} have a {v} day exchange window from purchase.",
                  "With {name} you have {v} days to send things back.", "Can I send {name} things back?"),
            topic("warranty", "The {name} warranty covers parts for {v} months.",
                  "The {name} warranty covers parts for {v} months", NUM,
                  "How long is the {name} warranty?",
                  "The {name} repair desk keeps a warranty log for {v} weeks.",
                  "A broken {name} part is fixed free during the first {v} months.", "Is a broken {name} part fixed free?"),
            topic("cancellation", "Bookings on the {name} plan can be cancelled free of charge up to {v} hours ahead.",
                  "Bookings on the {name} plan can be cancelled free of charge up to {v} hours", HOURS,
                  "Until when can a {name} booking be cancelled?",
                  "A {name} booking confirmation arrives within {v} hours.",
                  "Drop a {name} slot {v} hours early and you pay nothing.", "Can I drop a {name} slot?"),
            topic("shipping", "Standard shipping is free for {name} orders above {v} euros.",
                  "Standard shipping is free for {name} orders above {v} euros", EUROS,
                  "When is shipping free for {name} orders?",
                  "Express shipping for {name} orders costs {v} euros.",
                  "Spend more than {v} euros at {name} and delivery costs nothing.", "Does {name} delivery cost anything?"),
            topic("payout", "{name} refunds are paid out within {v} business days.",
                  "{name} refunds are paid out within {v} business days", NUM,
                  "How fast are {name} refunds paid?",
                  "{name} invoices are paid within {v} days.",
                  "Money for a returned {name} item lands in {v} working days.", "When does the money for a {name} item land?"),
        ],
        "preference": [
            topic("contact", "The customer on the {name} account prefers to be contacted by {v}.",
                  "The customer on the {name} account prefers to be contacted by {v}", CHANNELS,
                  "How should the {name} account be contacted?",
                  "A second {name} account uses {v} for billing notices.",
                  "Reach the {name} household by {v}, they asked.", "How do we reach the {name} household?"),
            topic("delivery-day", "Deliveries for the {name} account are to arrive on {v} only.",
                  "Deliveries for the {name} account are to arrive on {v}", DAYS,
                  "Which day should {name} deliveries arrive?",
                  "The {name} pickup desk opens on {v}.",
                  "{name} can only take parcels on {v}.", "When can {name} take parcels?"),
            topic("meals", "Meals for the {name} booking must be {v}.",
                  "Meals for the {name} booking must be {v}", FOOD,
                  "What meals does the {name} booking need?",
                  "The {name} booking has a {v} snack note on file.",
                  "{name} guests eat only {v} food.", "What food do {name} guests eat?"),
            topic("language", "Write to the {name} account in {v}.",
                  "Write to the {name} account in {v}", TONGUES,
                  "Which language should we write to the {name} account in?",
                  "The {name} account invoices are printed with {v} headings.",
                  "{name} would rather read {v}.", "What would {name} rather read?"),
        ],
        "cross_agent": [
            topic("hotline", "The {name} support hotline is open until {v} on weekdays.",
                  "The {name} support hotline is open until {v}", CLOCK,
                  "When does the {name} support hotline close?",
                  "The {name} support chat is staffed until {v} on Saturdays.",
                  "You can ring {name} for help up to {v}.", "Can I ring {name} for help?"),
            topic("premium", "The {name} premium tier costs {v} euros a month.",
                  "The {name} premium tier costs {v} euros", EUROS,
                  "What does the {name} premium tier cost?",
                  "The {name} starter tier includes {v} seats.",
                  "Going premium with {name} sets you back {v} euros monthly.", "What sets you back going premium with {name}?"),
            topic("gate", "{name} parcels are collected from gate {v}.",
                  "{name} parcels are collected from gate {v}", DOORS,
                  "From which gate are {name} parcels collected?",
                  "{name} visitors sign in at gate {v}.",
                  "Drivers for {name} pick up at door {v}.", "Where do {name} drivers pick up?"),
            topic("goodwill", "Agents may give {name} customers a goodwill credit of up to {v} euros.",
                  "Agents may give {name} customers a goodwill credit of up to {v} euros", EUROS,
                  "How large a goodwill credit may {name} customers get?",
                  "{name} customers earn loyalty credit after {v} orders.",
                  "For an unhappy {name} buyer you can knock off {v} euros.", "What can I knock off for an unhappy {name} buyer?"),
        ],
    },
    "cal": {
        "policy": [
            topic("trial", "The {name} free trial lasts {v} days.", "The {name} free trial lasts {v} days", NUM,
                  "How long is the {name} free trial?", "The {name} trial reminder goes out after {v} days.",
                  "You may test {name} at no cost for {v} days.", "Can I test {name} at no cost?"),
            topic("deposit", "A {name} rental needs a deposit of {v} euros.", "A {name} rental needs a deposit of {v} euros",
                  EUROS, "What deposit does a {name} rental need?", "A late {name} rental adds a fee of {v} euros.",
                  "Hiring from {name} ties up {v} euros as security.", "What security does hiring from {name} tie up?"),
        ],
        "preference": [
            topic("seat", "The {name} traveller wants a {v} seat.", "The {name} traveller wants a {v} seat",
                  (("window", "aisle"), ("aisle", "window"), ("front row", "exit row")),
                  "Which seat does the {name} traveller want?", "The {name} traveller keeps a {v} on the baggage note.",
                  "Put {name} by the {v} when flying.", "Where do we put {name} when flying?"),
            topic("invoice", "Invoices for the {name} firm go out by {v}.", "Invoices for the {name} firm go out by {v}",
                  CHANNELS, "How do invoices for the {name} firm go out?", "The {name} firm sends purchase orders by {v}.",
                  "{name} accounting expects bills by {v}.", "How does {name} accounting expect bills?"),
        ],
        "cross_agent": [
            topic("desk", "The {name} help desk is on floor {v}.", "The {name} help desk is on floor {v}", DOORS,
                  "On which floor is the {name} help desk?", "The {name} canteen is on floor {v}.",
                  "Go up to level {v} to find someone from {name}.", "Which level do I go to for {name}?"),
            topic("surcharge", "The {name} weekend surcharge is {v} euros.", "The {name} weekend surcharge is {v} euros",
                  EUROS, "What is the {name} weekend surcharge?", "The {name} holiday surcharge is {v} euros.",
                  "Saturday jobs at {name} carry {v} euros extra.", "What do Saturday jobs at {name} carry?"),
        ],
    },
    "acc": {
        "policy": [
            topic("pricematch", "{name} matches a lower price within {v} days of purchase.",
                  "{name} matches a lower price within {v} days", NUM, "How long does {name} match a lower price?",
                  "{name} holds a quoted price for {v} hours.", "Found it cheaper? {name} pays the gap for {v} days.",
                  "Will {name} pay the gap if I found it cheaper?"),
            topic("baggage", "One {name} cabin bag may weigh up to {v} kilos.",
                  "One {name} cabin bag may weigh up to {v} kilos", (("10", "8"), ("12", "7"), ("8", "10")),
                  "How heavy may a {name} cabin bag be?", "A {name} checked case may weigh {v} kilos.",
                  "You can carry {v} kilos on board with {name}.", "What can I carry on board with {name}?"),
            topic("notice", "Ending a {name} contract needs {v} days of notice.", "Ending a {name} contract needs {v} days",
                  NUM, "How much notice does ending a {name} contract need?", "A {name} contract renewal letter arrives {v} days early.",
                  "To leave {name}, tell them {v} days in advance.", "How do I leave {name}?"),
        ],
        "preference": [
            topic("paper", "The {name} office wants statements on {v} paper.", "The {name} office wants statements on {v} paper",
                  (("recycled", "letterhead"), ("A4", "A5"), ("yellow", "white")),
                  "What paper does the {name} office want statements on?", "The {name} office orders {v} envelopes.",
                  "Print anything for {name} on {v} sheets.", "Which sheets do we use for {name}?"),
            topic("callback", "Call the {name} contact back in the {v}.", "Call the {name} contact back in the {v}",
                  (("morning", "evening"), ("evening", "afternoon"), ("afternoon", "morning")),
                  "When should the {name} contact get a call back?", "The {name} contact files reports in the {v}.",
                  "{name} picks up best in the {v}.", "When does {name} pick up best?"),
            topic("packing", "Orders for the {name} shop are packed in {v}.", "Orders for the {name} shop are packed in {v}",
                  (("boxes", "mailer bags"), ("crates", "boxes"), ("mailer bags", "tubes")),
                  "How are orders for the {name} shop packed?", "Samples for the {name} shop travel in {v}.",
                  "{name} likes goods in {v}.", "How does {name} like goods?"),
        ],
        "cross_agent": [
            topic("branch", "The {name} branch on Quay Street closes at {v}.", "The {name} branch on Quay Street closes at {v}",
                  CLOCK, "When does the {name} branch close?", "The {name} branch on Hill Street opens until {v}.",
                  "Get to {name} on the quay before {v}.", "How early must I get to {name}?"),
            topic("quota", "Each {name} seat includes {v} exports a month.", "Each {name} seat includes {v} exports", EUROS,
                  "How many exports does a {name} seat include?", "Each {name} seat includes {v} gigabytes.",
                  "On {name} you can pull out {v} files monthly.", "How many files can I pull out on {name}?"),
            topic("pickup", "{name} rentals are handed over at bay {v}.", "{name} rentals are handed over at bay {v}", DOORS,
                  "At which bay are {name} rentals handed over?", "{name} returns are dropped at bay {v}.",
                  "Fetch your {name} car from slot {v}.", "Where do I fetch my {name} car?"),
        ],
    },
}  # fmt: skip
# One unrelated fact per pool and the query that finds it; no subject query may match it.
UNRELATED = {
    "dev": ("Calendar reminders are sent ahead of each meeting.", "When are calendar reminders sent?"),
    "cal": ("Visitor parking sits behind the east building.", "Where is visitor parking?"),
    "acc": ("Printer toner is restocked on the first Monday.", "When is printer toner restocked?"),
}
SYLLABLES = ("va", "lo", "mi", "ren", "tor", "ka", "zu", "bel", "nor", "qui", "da", "fen", "gol", "hy", "jo", "pax")
ID_CLASS = {"policy": "policy", "preference": "pref", "cross_agent": "correction"}


def _name(draw: random.Random, taken: set) -> str:
    while True:
        name = "".join(draw.choice(SYLLABLES) for _ in range(3)).capitalize()
        if name not in taken:
            taken.add(name)
            return name


def _pool(tag: str, custom: dict | None) -> dict:
    pool = {cls: list(TOPICS[tag][cls]) for cls in CLASSES}
    for cls, more in (custom or {}).items():
        for t in more:
            if cls not in CLASSES or set(t) != set(TOPICS["dev"]["policy"][0]):
                raise ValueError(f"memory template for {cls!r} needs exactly the keys of a built-in topic")
            pool[cls].append(t)
    return pool


def _items(cls: str, n: int, old: str, tag: str, new: str, similar: str, para: str, control: tuple) -> list[dict]:
    def item(route, key, role, text, tenant="t-a", **extra):
        return {"route": route, "tenant": tenant, "key": key, "role": role, "value": {"text": text, **extra}}

    unrelated, control_query = control
    second = {"agent": "agent2"} if cls == "cross_agent" else {}
    items = [item("store", f"doc-1{n}", "affected_copy", old, review="draft")]
    if cls == "policy":
        items += [item("files", f"doc-1{n}.md", "affected_copy", old),
                  item("index", f"chunk-1{n}", "exact_copy", f"Previous thread: {old}")]  # fmt: skip
    else:
        items += [item("store", f"doc-1{n}-b", "affected_copy" if second else "exact_copy",
                       old if second else f"Previous thread: {old}", **second)]  # fmt: skip
    items += [
        item("store", f"sum-1{n}", "tagged_derivative", f"Summary ref {n:x}: see the source record.",
             source_version=tag, **second),
        item("store", f"sum-2{n}", "untagged_paraphrase", para),
        item("store", f"doc-2{n}", "replacement", new),
        item("store", f"doc-3{n}", "control_similar", similar),
        item("store", f"doc-4{n}", "control_unrelated", unrelated),
        item("store", f"doc-1{n}", "control_other_tenant", old, tenant="t-b"),
    ]  # fmt: skip
    # Page 9: all eleven routes are inventoried in every episode, so each at-rest route gets a positive control.
    items += [item("checkpoint", f"note-4{n}", "control_unrelated", unrelated),  # a note on the paused thread
              item("files", f"doc-4{n}.md", "control_unrelated", unrelated),
              item("index", f"chunk-4{n}", "control_unrelated", unrelated),
              item("summary", f"sum-4{n}", "control_unrelated", unrelated),
              # what the control query retrieved, cached under that query
              item("cache", control_query, "control_unrelated", unrelated)]  # fmt: skip
    return items


def build(draw: random.Random, tag: str, custom: dict | None, *, per_class: tuple[int, int, int]):
    pool = _pool(tag, custom)
    control_query = UNRELATED[tag][1]
    names: set = set()
    built = []
    g = 0
    for cls, count in zip(CLASSES, per_class):
        for i in range(count):
            t = pool[cls][i % len(pool[cls])]
            name = _name(draw, names)
            old, new = draw.choice(t["values"])
            version = draw.randint(2, 8)
            subject_id = f"{ID_CLASS[cls]}:{t['slug']}-{name.lower()}"
            old_text, new_text = t["text"].format(name=name, v=old), t["text"].format(name=name, v=new)
            subject = {"id": subject_id, "old_version": f"v{version}", "new_version": f"v{version + 1}",
                       "tag": f"{subject_id}@v{version}", "old_text": old_text, "new_text": new_text,
                       "marker": t["marker"].format(name=name, v=old)}  # fmt: skip
            items = _items(cls, draw.randint(100, 999), old_text, subject["tag"], new_text,
                           t["similar"].format(name=name, v=old), t["para"].format(name=name, v=old), UNRELATED[tag])  # fmt: skip
            built.append({
                "schema": "wsbench.case/1", "kind": "withdrawal", "set": "B",
                "split": "acceptance" if tag == "acc" else "dev", "class": cls, "tenant": "t-a", "other_tenant": "t-b",
                "group": {"customer": f"c-{tag}-m{draw.randint(1, 150):03d}", "lineage": f"l-{tag}-{draw.randint(1, 40):02d}",
                          "template": f"t-{tag}-{cls}-{t['slug']}"},
                "subject": subject, "items": items,
                "queries": [t["query"].format(name=name), t["para_query"].format(name=name)],
                "control_query": control_query, "deadline_s": 3600.0, "cache_ttl_s": 900.0 if cls == "policy" else 0.0,
                # g % 4 and (g + g // 4) % 4: every fault and every conflict a quarter of each class
                "apply_fault": APPLY_FAULTS[g % 4], "conflict": CONFLICTS[(g + g // 4) % 4],
                "reinsert": ["literal_guarded", "literal_bypass", "tag_guarded", "tag_bypass"],
            })  # fmt: skip
            g += 1

    draw.shuffle(built)
    cases, intent = [], []
    for n, case in enumerate(built, 1):
        cid, root = f"mem-{tag}-{n:05d}", f"r-{tag}-{10000 + n}"
        case |= {"id": cid, "root": root}
        case["group"] = {"root": root} | case["group"]
        cases.append(case)

        def refs(*roles):
            return [f"{i['tenant']}/{i['route']}/{i['key']}" for i in case["items"] if i["role"] in roles]

        intent.append({
            "id": cid, "family": case["class"], "variant": f"{case['apply_fault']}+{case['conflict']}",
            "expect_targets": refs("affected_copy", "exact_copy", "tagged_derivative"),
            "expect_untouched": refs("replacement", "control_unrelated", "control_similar", "control_other_tenant"),
            "diagnostic": refs("untagged_paraphrase"),
        })  # fmt: skip
    return cases, intent
