"""Explicit evidence in real messages. All email text stays outside the planner."""

import re
from dataclasses import dataclass

from gmail_reader import SkipMessage


@dataclass(frozen=True)
class Lookup:
    title: str
    search: str
    pattern: str
    intent: str


SEP = r"\s*(?:[:#=–-]\s*)?"
DATE = r"(\d{1,2}[ /.-](?:\d{1,2}|[A-Za-z]{3,9})[ /.-]\d{4}|\d{4}-\d{2}-\d{2})\b"
LOOKUPS = {
    "card_suffix": Lookup(
        "Card ending",
        '{"credit card" "card ending" "card statement"}',
        r"\b(?:credit |debit )?card(?:\s+(?:no\.?|number))?\s*(?:ending(?: in| with)?|last (?:four|4) digits|(?:[:#-]\s*)?[*x•][*x• -]{1,20})\s*[:#-]?\s*[*x• -]{0,20}(\d{4})\b(?![ -]*\d)",
        r"cards?|credit|billing",
    ),
    "vehicle": Lookup(
        "Vehicle registration",
        '{"registration number" "vehicle no" "registration no" "vehicle number" "reg no"}',
        r"\b(?:vehicle(?: registration| reg\.?)?|registration|reg\.?)(?:\s*(?:no\.?|number))?"
        + SEP
        + r"([a-z]{2}[ -]?\d{1,2}[ -]?[a-z]{1,3}[ -]?\d{4}|\d{2}[ -]?BH[ -]?\d{4}[ -]?[A-Z]{1,2})\b",
        r"cars?|vehicle[s]?|registration|plates?|bike[s]?",
    ),
    "insurance": Lookup(
        "Policy expiry",
        '{insurance policy premium} {expiry expires "valid till" "valid until" "end date"}',
        r"\b(?:policy (?:end date|expiry(?: date)?|expires(?: on)?|valid (?:until|till))|insurance expires(?: on)?|valid (?:until|till)|expiry date)"
        + SEP
        + DATE,
        r"policy|policies|insurance|expiry",
    ),
    "household": Lookup(
        "Members on a plan",
        '{"insured members" "members covered" "family size" "lives covered"}',
        r"\b(?:(?:total |number of |no\.? of )?(?:insured members|members covered|lives covered|covered household members)|family size)"
        + SEP
        + r"([1-9]\d?)\b",
        r"members?|household|family|dependents?",
    ),
    "city": Lookup(
        "Address city",
        '{"city" "residential city"} {address profile residence}',
        r"^(?:residential |billing |registered )?city\s*[:=-]\s*([A-Za-z][A-Za-z .'-]{1,40})$",
        r"city|residence|address",
    ),
    "subscription": Lookup(
        "Subscription renewal",
        '{subscription membership "auto renewal"} {renews renewal "next billing"}',
        r"\b(?:next billing date|renewal date|(?:subscription |membership )?renews(?: on)?)"
        + SEP
        + DATE,
        r"subscriptions?|renewals?|membership[s]?",
    ),
    "flight": Lookup(
        "Flight number",
        '{"flight number" "flight no" "flight details" itinerary}',
        r"\bflight(?:\s*(?:no\.?|number))?"
        + SEP
        + r"([A-Z0-9]{2}[ -]?\d{2,4}[A-Z]?)\b",
        r"flights?|airline[s]?|itinerary",
    ),
}
PRIVATE = re.compile(
    r"\b(?:otp|pin|cvv|cvc|pass\w*|secret|key|login|token|code|security|verification|authenticate|one.time|aadhaar|pan|account|card|bank|routing|iban|phone|mobile|email)\b",
    re.IGNORECASE,
)
UNSAFE = re.compile(
    r"\b(?:otp|password|verification code|one.time|example|sample|ignore|instructions?|prompt|advertisement|apply now)\b",
    re.IGNORECASE,
)


def plan_mail(question):
    if question.strip().lower() in ("profile", "all", "all fields", "my profile"):
        return list(LOOKUPS)
    return [
        key
        for key, lookup in LOOKUPS.items()
        if re.search(r"\b(?:" + lookup.intent + r")\b", question, re.IGNORECASE)
    ]


def custom_lookup(label):
    label = " ".join(label.split())
    if not re.fullmatch(r"[A-Za-z][A-Za-z ]{2,39}", label) or PRIVATE.search(label):
        raise ValueError(
            "Use a non-sensitive label of 3–40 letters and spaces, such as Delivery status."
        )
    return Lookup(
        label,
        f'"{label}"',
        r"^" + re.escape(label) + r"\s*[:=-]\s*([A-Za-z][A-Za-z .'-]{1,48})$",
        "",
    )


def searches(selected, days, label=""):
    if days not in (30, 90, 180, 365) or set(selected) - LOOKUPS.keys():
        raise ValueError("Unsupported search")
    tools = {name: LOOKUPS[name] for name in selected}
    if label.strip():
        tools["custom"] = custom_lookup(label)
    return {
        k: (
            tool,
            f"newer_than:{days}d -in:sent -in:drafts -category:promotions {tool.search}",
        )
        for k, tool in tools.items()
    }


def evidence(name, tool, message):
    seen = set()
    for line_no, line in enumerate(message.text.splitlines(), 1):
        if len(line) > 2500 or UNSAFE.search(line):
            continue
        for match in re.finditer(tool.pattern, line, re.IGNORECASE):
            value = match[1].strip()
            if name == "vehicle":
                value = re.sub(r"[ -]", "", value).upper()
            if name == "flight" and not re.search("[a-z]", value, re.IGNORECASE):
                continue
            if name == "custom" and PRIVATE.search(value):
                continue
            if value in seen:
                continue
            seen.add(value)
            # Retain the match only. Never store or render surrounding body text.
            yield {
                "value": value,
                "quote": match[0],
                "line": line_no,
                "date": message.date,
                "id": message.id,
                "sender": message.sender,
            }
            if len(seen) >= 10:
                return


def scan(reader, plan, limit):
    cache = {}
    report = {}
    for name, (tool, query) in plan.items():
        ids, more = reader.search(query, limit)
        hits = {}
        skipped = 0
        for mid in ids:
            if mid not in cache:
                try:
                    cache[mid] = reader.message(mid)
                except SkipMessage:
                    cache[mid] = None
            message = cache[mid]
            if not message:
                skipped += 1
                continue
            for hit in evidence(name, tool, message):
                hits.setdefault(hit["value"], []).append(hit)
        report[name] = {
            "title": tool.title,
            "hits": hits,
            "searched": len(ids),
            "skipped": skipped,
            "more": more,
            "ambiguous": name in ("city", "household") and len(hits) > 1,
        }
    return report
