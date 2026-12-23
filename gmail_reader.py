"""Bounded, read-only Gmail transport and text normalization."""

import base64
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.message import Message as MIMEMessage
from email.utils import parseaddr

import httpx
from bs4 import BeautifulSoup

BASE = "https://gmail.googleapis.com/gmail/v1/users/me/"
MAX_RESULTS = 10
MAX_JSON = 4 * 1024 * 1024
MAX_TEXT = 160_000
ID = re.compile(r"[a-zA-Z0-9_-]{1,128}")


class MailError(Exception):
    pass


class Expired(MailError):
    pass


class SkipMessage(Exception):
    pass


@dataclass(frozen=True)
class Message:
    id: str
    date: str
    sender: str
    text: str = field(repr=False)


def header(part, key):
    return next(
        (h["value"] for h in part.get("headers", []) if h["name"].lower() == key), ""
    )


def html_text(raw):
    soup = BeautifulSoup(raw, "html.parser")
    for tag in soup.select(
        "script, style, head, blockquote, .gmail_quote, [hidden], noscript, template"
    ):
        tag.decompose()
    for tag in soup.find_all(["br", "tr", "p", "div", "li"]):
        tag.insert_after("\n")
        if tag.name != "br":
            tag.insert_before("\n")
    for tag in soup.find_all(["th", "td"]):
        tag.insert_after(" ")
    return soup.get_text()


def text_parts(part, depth=0):
    if (
        depth > 12
        or part.get("filename")
        or header(part, "content-disposition").lower().startswith("attachment")
    ):
        return []
    kind = part.get("mimeType", "").lower()
    if kind.startswith("multipart/"):
        items = [
            s for child in part.get("parts", []) for s in text_parts(child, depth + 1)
        ]
        if kind == "multipart/alternative" and items:
            return [min(items, key=lambda item: item[0] != "text/plain")]
        return items
    body = part.get("body", {})
    data = body.get("data")
    if (
        kind not in ("text/html", "text/plain")
        or body.get("attachmentId")
        or not data
        or len(data) > 1_000_000
    ):
        return []
    raw = base64.b64decode(data + "=" * (-len(data) % 4), altchars=b"-_", validate=True)
    meta = MIMEMessage()
    meta["Content-Type"] = header(part, "content-type")
    try:
        text = raw.decode(meta.get_content_charset() or "utf-8", errors="replace")
    except (LookupError, UnicodeError):
        text = raw.decode("utf-8", errors="replace")
    if kind == "text/html":
        text = html_text(text)
    return [(kind, text)] if text.strip() else []


def parse_message(raw, expected):
    if raw.get("id") != expected or set(raw.get("labelIds", [])) & {
        "TRASH",
        "SPAM",
        "DRAFT",
        "SENT",
    }:
        raise SkipMessage
    when = datetime.fromtimestamp(int(raw["internalDate"]) / 1000, UTC).date()
    part = raw["payload"]
    address = parseaddr(header(part, "from"))[1]
    domain = address.rpartition("@")[2].lower()
    if "@" not in address or not re.fullmatch(r"[a-z0-9.-]{1,253}", domain):
        domain = "unknown sender"
    lines = []
    for _, section in text_parts(part):
        for line in section.splitlines():
            line = " ".join(line.split())
            if re.match(
                r"(?i)^(?:On .{0,400} wrote:|---+ ?(?:forwarded|original) message)",
                line,
            ):
                break
            if line and not line.startswith(">"):
                lines.append(line)
    text = "\n".join(lines)[:MAX_TEXT]
    if not text:
        raise SkipMessage
    return Message(expected, when.isoformat(), domain, text)


class Gmail:
    def __init__(self, grant, *, transport=None):
        self.grant = grant
        self.transport = transport

    def __enter__(self):
        self.client = httpx.Client(
            base_url=BASE,
            timeout=15,
            trust_env=False,
            follow_redirects=False,
            headers={"Authorization": f"Bearer {self.grant.token}"},
            transport=self.transport,
        )
        return self

    def __exit__(self, *args):
        self.client.close()

    def _get(self, path, **params):
        if self.grant.expired:
            raise Expired("Your Gmail session expired. Sign in again.")
        try:
            with self.client.stream("GET", path, params=params) as res:
                if res.status_code == 401:
                    raise Expired("Google declined the token. Sign in again.")
                if res.status_code == 403:
                    raise MailError(
                        "Gmail denied access. Check Gmail API activation, the test user and read-only consent."
                    )
                if res.status_code == 404 and path.startswith("messages/"):
                    raise SkipMessage
                if res.status_code == 429:
                    raise MailError(
                        "Gmail rate limit reached. Try again later with fewer messages."
                    )
                res.raise_for_status()
                buf = bytearray()
                for chunk in res.iter_bytes(chunk_size=65536):
                    if len(buf) + len(chunk) > MAX_JSON:
                        if path.startswith("messages/"):
                            raise SkipMessage
                        raise MailError("Gmail response too large.")
                    buf.extend(chunk)
                data = json.loads(buf)
                if not isinstance(data, dict):
                    raise TypeError
                return data
        except (httpx.HTTPError, ValueError, TypeError, RecursionError):
            raise MailError(
                "Could not read Gmail. Check your connection and retry."
            ) from None

    def account(self):
        address = self._get("profile", fields="emailAddress").get("emailAddress")
        if not isinstance(address, str) or "@" not in address:
            raise MailError("Unable to identify the connected Gmail account.")
        return address

    def search(self, query, limit):
        if not 1 <= limit <= MAX_RESULTS:
            raise ValueError("Invalid search limit")
        data = self._get(
            "messages",
            q=query,
            maxResults=limit,
            includeSpamTrash="false",
            fields="messages(id),nextPageToken",
        )
        ids = [m["id"] for m in data.get("messages", [])[:limit]]
        if not all(ID.fullmatch(i) for i in ids):
            raise MailError("Unexpected Gmail message identifier.")
        return list(dict.fromkeys(ids)), bool(data.get("nextPageToken"))

    def message(self, mid):
        if not ID.fullmatch(mid):
            raise MailError("Unexpected Gmail message identifier.")
        raw = self._get(
            "messages/" + mid, format="full", fields="id,internalDate,labelIds,payload"
        )
        try:
            return parse_message(raw, mid)
        except (
            ValueError,
            KeyError,
            TypeError,
            OverflowError,
            OSError,
            RecursionError,
        ):
            raise SkipMessage from None
