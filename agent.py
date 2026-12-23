"""Offline, inspectable tool routing over a fictional inbox. No mailbox permissions."""

import re
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from time import perf_counter_ns


@dataclass(frozen=True)
class Tool:
    sender: str
    subject: str
    pattern: str
    ttl_days: int


TOOLS = {
    "vehicle": Tool(
        "registry@example.org",
        "Registration confirmed",
        r"Registered vehicle: ([A-Z]{2}\d{2}[A-Z]{1,2}\d{4})",
        730,
    ),
    "card_suffix": Tool(
        "billing@example.org", "Monthly statement", r"Card ending in (\d{4})", 120
    ),
    "household": Tool(
        "benefits@example.org",
        "Coverage confirmation",
        r"Covered household members: ([1-9]\d?)",
        365,
    ),
    "city": Tool(
        "profile@example.org",
        "Address confirmed",
        r"City: ([A-Za-z][A-Za-z .'-]{1,45})",
        180,
    ),
}
INTENTS = {
    "vehicle": r"\b(vehicles?|cars?|registrations?|plates?)\b",
    "card_suffix": r"\b(cards?|credit|billing)\b",
    "household": r"\b(family|household|dependents?)\b",
    "city": r"\b(city|address|residence)\b",
}


@dataclass(frozen=True)
class Evidence:
    message_id: str
    date: str
    field: str
    value: str
    line: int
    quote: str


def plan(request):
    if request.strip().casefold() in {"profile", "all fields"}:
        return list(TOOLS)
    return [
        k
        for k, pattern in INTENTS.items()
        if re.search(pattern, request, re.IGNORECASE)
    ]


def collect(field, mail, today, user):
    tool = TOOLS[field]
    if (
        mail["sender"] != tool.sender
        or mail["subject"] != tool.subject
        or mail["recipient"] != user
    ):
        return [], "wrong source, recipient or message type"
    sent = date.fromisoformat(mail["date"])
    if not today - timedelta(days=tool.ttl_days) <= sent <= today:
        return [], "stale or future"
    if re.search(
        r"\b(example|sample|illustration|advertisement|ignore|instructions?|prompt|system message)\b",
        mail["body"],
        re.IGNORECASE,
    ):
        return [], "example or suspicious text"
    candidates = []
    for n, line in enumerate(mail["body"].splitlines(), 1):
        m = re.fullmatch(tool.pattern, line)
        if m:
            candidates.append(Evidence(mail["id"], mail["date"], field, m[1], n, line))
    return candidates, "candidate" if candidates else "no labelled line"


def validate(candidate, source):
    """Verify a quote, its position and value before revealing it."""
    lines = source["body"].splitlines()
    if (
        not 1 <= candidate.line <= len(lines)
        or source["id"] != candidate.message_id
        or candidate.date != source["date"]
    ):
        return False
    actual = lines[candidate.line - 1]
    match = re.fullmatch(TOOLS[candidate.field].pattern, actual)
    return bool(match and match[1] == candidate.value and candidate.quote == actual)


def resolve(field, items):
    if not items:
        return {"status": "no evidence"}
    # A newer address confirmation supersedes an old one. Other identifiers
    # may legitimately coexist, so never guess which one the user wants.
    if field == "city":
        latest = max(e.date for e in items)
        items = [e for e in items if e.date == latest]
    if len({e.value for e in items}) != 1:
        return {"status": "conflict"}
    return {
        "status": "supported",
        "value": items[0].value,
        "strength": "repeated" if len({e.date for e in items}) > 1 else "single date",
        "evidence": [asdict(e) for e in items],
    }


def run(request, messages, as_of, user, *, selected=None):
    start = perf_counter_ns()
    today = date.fromisoformat(as_of)
    if len({m["id"] for m in messages}) != len(messages):
        raise ValueError("Duplicate message IDs")
    output = {}
    trace = []
    selected = plan(request) if selected is None else selected
    if set(selected) - TOOLS.keys():
        raise ValueError("Unsupported tool")
    for field in dict.fromkeys(selected):
        items = []
        for mail in messages:
            found, reason = collect(field, mail, today, user)
            trace.append({"tool": field, "message": mail["id"], "decision": reason})
            items.extend(c for c in found if validate(c, mail))
        output[field] = resolve(field, items)
    return {
        "profile": output,
        "trace": trace,
        "latency_ms": (perf_counter_ns() - start) / 1e6,
        "api_calls": 0,
    }
