"""One short-lived Desktop OAuth attempt per local Streamlit session."""

import json
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

from google_auth_oauthlib.flow import InstalledAppFlow
from oauthlib.oauth2 import OAuth2Error
from requests.exceptions import RequestException

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"


class SignInError(Exception):
    """Safe, user-facing error. Never include OAuth responses."""


@dataclass(frozen=True)
class Grant:
    token: str = field(repr=False)
    expires: float

    @property
    def expired(self):
        return time.time() >= self.expires - 30


def desktop_flow(raw):
    try:
        if len(raw) > 32768:
            raise ValueError
        config = json.loads(raw)["installed"]
        client_id, secret = config["client_id"], config["client_secret"]
        if (
            not re.fullmatch(r"[a-z0-9-]+\.apps\.googleusercontent\.com", client_id)
            or not isinstance(secret, str)
            or not secret
        ):
            raise ValueError
    except (ValueError, TypeError, KeyError, RecursionError):
        raise SignInError(
            "Choose the original Desktop app JSON downloaded from Google Cloud."
        ) from None
    # Never accept hosts, extra scopes or redirects from uploaded configuration.
    flow = InstalledAppFlow.from_client_config(
        {
            "installed": {
                "client_id": client_id,
                "client_secret": secret,
                "auth_uri": "https://accounts.google.com/o/oauth2/v2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        },
        scopes=[SCOPE],
        autogenerate_code_verifier=True,
    )
    flow.oauth2session.trust_env = False
    return flow


class _Handler(BaseHTTPRequestHandler):
    timeout = 2

    def log_message(self, *args):
        # The request path can include an authorization code.
        pass

    def do_GET(self):
        attempt = self.server.attempt
        try:
            url = urlsplit(self.path)
            params = parse_qs(url.query, max_num_fields=24)
            states = params.get("state", [])
            ok = (
                self.headers.get("Host") == attempt.host
                and url.path == "/callback"
                and not url.netloc
                and not url.scheme
                and len(states) == 1
                and secrets.compare_digest(states[0], attempt.state)
                and not attempt.done.is_set()
                and time.monotonic() < attempt.deadline
            )
        except (TypeError, ValueError):
            ok = False
        if not ok:
            self.send_error(400, "Invalid or expired sign-in")
            return
        codes = params.get("code", [])
        if "error" not in params and len(codes) == 1:
            attempt.code = codes[0]
        attempt.done.set()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'")
        self.end_headers()
        self.wfile.write(
            b"<title>Inbox Evidence</title><h2>Return to Inbox Evidence</h2>"
            b"Close this tab and choose Finish sign-in in the original tab."
        )


class Login:
    def __init__(self, raw, timeout=300):
        self.flow = desktop_flow(raw)
        self.code = None
        self.done = threading.Event()
        self.deadline = time.monotonic() + timeout
        server = HTTPServer(("127.0.0.1", 0), _Handler)
        server.timeout = 0.3
        server.attempt = self
        self.host = f"127.0.0.1:{server.server_port}"
        self.flow.redirect_uri = f"http://{self.host}/callback"
        try:
            self.url, self.state = self.flow.authorization_url(
                access_type="online",
                prompt="select_account consent",
            )
            threading.Thread(target=self._listen, args=(server,), daemon=True).start()
        except Exception:
            server.server_close()
            raise

    def _listen(self, server):
        with server:
            while not self.done.is_set() and time.monotonic() < self.deadline:
                server.handle_request()
        self.done.set()

    def cancel(self):
        self.done.set()
        self.code = None
        self.flow = None

    def finish(self):
        if not self.done.is_set():
            raise SignInError("Complete the Google consent screen first.")
        try:
            if time.monotonic() >= self.deadline:
                raise SignInError("The five-minute sign-in window expired. Try again.")
            if not self.code or not self.flow:
                raise SignInError("Sign-in was cancelled or permission was declined.")
            data = self.flow.fetch_token(code=self.code, timeout=15)
            scopes = data.get("scope", [SCOPE])
            if set(scopes.split() if isinstance(scopes, str) else scopes) != {SCOPE}:
                raise SignInError(
                    "The grant did not match Gmail read-only access. Use a dedicated client."
                )
            return Grant(data["access_token"], float(data["expires_at"]))
        except SignInError:
            raise
        except (
            OAuth2Error,
            RequestException,
            ValueError,
            KeyError,
            TypeError,
            Warning,
        ):
            raise SignInError(
                "Google could not complete sign-in. Check your desktop client and try again."
            ) from None
        finally:
            self.cancel()
