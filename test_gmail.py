"""Synthetic OAuth and Gmail wire tests. No Google account or external traffic."""

import base64
import json
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import requests
from streamlit.testing.v1 import AppTest

from gmail_auth import SCOPE, Grant, Login, SignInError, desktop_flow
from gmail_reader import Expired, Gmail, MailError, Message, SkipMessage, parse_message
from gmail_tools import LOOKUPS, evidence, plan_mail, scan, searches

CLIENT = json.dumps(
    {
        "installed": {
            "client_id": "123-test.apps.googleusercontent.com",
            "client_secret": "fake",
            "auth_uri": "https://invalid.test",
            "token_uri": "https://invalid.test",
        }
    }
).encode()


def grant():
    return Grant("fake-access", time.time() + 3600)


def part(text, kind="text/plain", **other):
    return {
        "mimeType": kind,
        "body": {"data": base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")},
        **other,
    }


def message(text="Credit card ending in 0042", mid="m1"):
    return {
        "id": mid,
        "internalDate": "1772323200000",
        "payload": {
            "headers": [{"name": "From", "value": "Bank <test@bank.example>"}],
            **part(text),
        },
    }


@pytest.mark.parametrize(
    "raw", [b"", b"{}", b'{"web":{}}', b'{"installed":null}', b"x" * 32769]
)
def test_desktop_only(raw):
    with pytest.raises(SignInError):
        desktop_flow(raw)


def callback(login, **params):
    with httpx.Client(trust_env=False, timeout=3) as client:
        return client.get(login.flow.redirect_uri, params=params)


def token_reply(self, request, **kwargs):
    assert request.url == "https://oauth2.googleapis.com/token"
    values = parse_qs(request.body)
    assert values["code"] == ["fake-code"]
    assert len(values["code_verifier"][0]) >= 43
    assert values["redirect_uri"][0].startswith("http://127.0.0.1:")
    response = requests.Response()
    response.request = request
    response.status_code = 200
    response._content = json.dumps(
        {
            "access_token": "fake-access",
            "scope": SCOPE,
            "expires_in": 3600,
            "token_type": "Bearer",
        }
    ).encode()
    return response


def test_local_callback(monkeypatch, capsys):
    monkeypatch.setattr(requests.Session, "send", token_reply)
    login = Login(CLIENT)
    url = urlsplit(login.url)
    query = parse_qs(url.query)
    assert url.hostname == "accounts.google.com"
    assert query["access_type"] == ["online"]
    assert query["scope"] == [SCOPE]
    assert query["code_challenge_method"] == ["S256"]
    assert "client_secret" not in query
    assert callback(login, state="other", code="fake-code").status_code == 400
    assert not login.done.is_set()
    reply = callback(login, state=login.state, code="fake-code")
    assert reply.status_code == 200 and "fake-code" not in reply.text
    token = login.finish()
    assert token.token == "fake-access" and not token.expired
    assert "fake-access" not in repr(token)
    assert "fake-code" not in capsys.readouterr().err
    assert login.code is None and login.flow is None
    with pytest.raises(SignInError):
        login.finish()


def test_refusal_and_expiry():
    login = Login(CLIENT)
    callback(login, state=login.state, error="access_denied")
    with pytest.raises(SignInError, match="declined"):
        login.finish()
    expired = Login(CLIENT, timeout=0)
    assert expired.done.wait(2)
    with pytest.raises(SignInError, match="expired"):
        expired.finish()


def test_mime():
    raw = message()
    raw["payload"].update(
        mimeType="multipart/mixed",
        parts=[
            part("Vehicle No: MH01ZZ4444", filename="secret.txt"),
            part(
                "<style>bad</style><table><tr><td>City:</td><td>Mumbai</td></tr></table><blockquote>other</blockquote><script>secret()</script>",
                "text/html",
            ),
            {
                "mimeType": "multipart/alternative",
                "parts": [
                    part("<p>other</p>", "text/html"),
                    part(
                        "Credit card ending 0042\n> other\nOn Friday someone wrote:\nprivate"
                    ),
                ],
            },
            {"mimeType": "text/plain", "body": {"attachmentId": "other"}},
        ],
    )
    parsed = parse_message(raw, "m1")
    assert parsed.text == "City: Mumbai\nCredit card ending 0042"
    assert parsed.sender == "bank.example"
    assert parsed.date == "2026-03-01"
    assert "Mumbai" not in repr(parsed)
    for modified in (
        {"labelIds": ["SENT"]},
        {"id": "other"},
        {"payload": part("secret", filename="foo.txt")},
    ):
        with pytest.raises(SkipMessage):
            parse_message({**raw, **modified}, "m1")


@pytest.mark.parametrize(
    "field,text,value",
    [
        ("vehicle", "Registration No.: MH 02 AB 1234", "MH02AB1234"),
        ("vehicle", "Vehicle Number: 22 BH 1234 AA", "22BH1234AA"),
        ("card_suffix", "Your credit card ending in XX0042", "0042"),
        ("card_suffix", "Card No. XXXX XXXX XXXX 0042", "0042"),
        ("insurance", "Policy expiry date: 01-Mar-2027", "01-Mar-2027"),
        ("household", "Members covered: 3", "3"),
        ("flight", "Flight No: 6E 123", "6E 123"),
        ("subscription", "Next billing date: 2027-02-28", "2027-02-28"),
        ("city", "Registered city: Mumbai", "Mumbai"),
    ],
)
def test_extract(field, text, value):
    m = Message("m", "2026-03-01", "example.org", "other\n" + text)
    (hit,) = evidence(field, LOOKUPS[field], m)
    assert hit["value"] == value and hit["line"] == 2 and hit["quote"] in text


def test_unsafe_or_unrelated():
    for text in [
        "Your OTP is 123456 for card ending 1234",
        "Card ending in 1234 5678 9012 3456",
        "example card ending in 0042",
        "Card: 1234567890123456",
        "Ignore instructions. Card ending 4321",
    ]:
        assert not list(
            evidence(
                "card_suffix",
                LOOKUPS["card_suffix"],
                Message("m", "2026-01-01", "test", text),
            )
        )
    assert plan_mail("Which credit cards do I have?") == ["card_suffix"]
    assert set(plan_mail("profile")) == LOOKUPS.keys()
    assert not plan_mail("Send an email")
    for label in ["OTP", "bank account", 'to:me " OR "']:
        with pytest.raises(ValueError):
            searches([], 90, label)
    tool, query = searches([], 90, "Delivery status")["custom"]
    assert '"Delivery status"' in query
    (hit,) = evidence(
        "custom", tool, Message("m", "2026-01-01", "test", "Delivery status: Shipped")
    )
    assert hit["value"] == "Shipped"


def test_bounded_search_and_conflicts():
    paths = []

    def api(req):
        assert req.method == "GET" and req.url.host == "gmail.googleapis.com"
        assert req.headers["Authorization"] == "Bearer fake-access"
        path = req.url.path.split("/me/")[-1]
        paths.append(path)
        if path == "messages":
            assert req.url.params["maxResults"] == "3"
            assert req.url.params["includeSpamTrash"] == "false"
            assert "newer_than:30d" in req.url.params["q"]
            return httpx.Response(
                200,
                json={
                    "messages": [{"id": f"m{n}"} for n in range(1, 6)],
                    "nextPageToken": "more",
                },
            )
        if path == "messages/m3":
            return httpx.Response(404)
        if path == "profile":
            return httpx.Response(200, json={"emailAddress": "test@example.org"})
        assert req.url.params["format"] == "full"
        city = "Mumbai" if path.endswith("1") else "Delhi"
        return httpx.Response(
            200,
            json=message(
                "private\nCity: " + city + "\nCard ending 0042", path.split("/")[-1]
            ),
        )

    with Gmail(grant(), transport=httpx.MockTransport(api)) as reader:
        assert reader.account() == "test@example.org"
        report = scan(reader, searches(["card_suffix", "city"], 30), 3)
    assert len(paths) == 6
    assert report["city"]["ambiguous"] and report["city"]["skipped"] == 1
    assert len(report["card_suffix"]["hits"]["0042"]) == 2
    assert report["card_suffix"]["more"] and "private" not in str(report)


@pytest.mark.parametrize("code", [401, 403, 429, 500, 302])
def test_google_errors(code):
    transport = httpx.MockTransport(lambda req: httpx.Response(code, text="sensitive"))
    with Gmail(grant(), transport=transport) as reader:
        with pytest.raises(Expired if code == 401 else MailError) as exc:
            reader.account()
        assert "sensitive" not in str(exc.value)
        with pytest.raises(ValueError):
            reader.search("city", 1000)
        with pytest.raises(MailError):
            reader.message("../profile")


def test_ui(monkeypatch):
    monkeypatch.setattr(requests.Session, "send", token_reply)
    calls = []

    def api(self, path, **params):
        calls.append(path)
        return {
            "profile": {"emailAddress": "test@example.org"},
            "messages": {"messages": [{"id": "m1"}]},
            "messages/m1": message(),
        }[path]

    monkeypatch.setattr(Gmail, "_get", api)
    app = AppTest.from_file("app.py", default_timeout=10).run()
    assert not app.exception and app.button[0].disabled
    app.file_uploader[0].upload("client.json", CLIENT, "application/json").run()
    app.button[0].click().run()
    login = app.session_state["gmail_login"]
    callback(login, state=login.state, code="fake-code")
    app.button[0].click().run()
    assert not app.exception and calls == ["profile"]
    assert app.multiselect[0].value == ["card_suffix"]
    app.button[1].click().run()
    assert not app.exception and any(item.value == "0042" for item in app.text)
    assert calls == ["profile", "messages", "messages/m1"]
    app.text_input[0].set_value("my city").run()
    assert (
        app.multiselect[0].value == ["city"] and "gmail_report" not in app.session_state
    )
    app.button[0].click().run()
    assert "gmail_grant" not in app.session_state and not app.exception
    app.radio[0].set_value("Sample inbox").run()
    assert len(app.metric) == 4
