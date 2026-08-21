"""Reads the login OTP from the student inbox.

Two transports, both optional:
  * IMAP with an app password (imap.gmail.com) — the simple path
  * Gmail API with OAuth (`cv-check setup-gmail`) — works where app
    passwords are unavailable

The reader only searches for CyberVidya OTP mails (from/subject filters) and
returns candidate codes newest-first so the login flow can try them in order.
"""

from __future__ import annotations

import base64
import http.server
import imaplib
import json
import logging
import os
import re
import secrets
import threading
import time
import urllib.parse
import webbrowser
from datetime import date, timedelta
from email import message_from_bytes
from email.header import decode_header
from email.utils import parsedate_to_datetime

import requests

from .config import Config

log = logging.getLogger(__name__)

GMAIL_READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
GMAIL_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GMAIL_TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_API = "https://gmail.googleapis.com/gmail/v1/users/me"

# Prefer a 6-digit number near OTP/code; fall back to any standalone 6-digit.
OTP_PATTERNS = (
    r"(?i)(?:otp|one[- ]time[- ]password|verification code|login code)[^0-9]{0,30}(\d{6})",
    r"(?<![\d])\b(\d{6})\b(?![\d])",
)

# (header, value) pairs — IMAP SEARCH matches case-insensitively, so
# "Subject OTP" also matches "KIET- Cyber Vidya Login OTP".
OTP_HEADER_SEARCHES = (
    ("From", "cybervidya"),
    ("From", "no-reply"),
    ("Subject", "OTP"),
    ("Subject", "verification"),
)

EMAIL_POLL_INTERVAL_S = 3
IMAP_FETCH_LIMIT = 10
GMAIL_RESULTS = 5


class EmailReadError(Exception):
    """Email access is misconfigured, or the OTP never arrived in time."""


# ---------------------------------------------------------------- extraction

def extract_otp(text: str) -> str | None:
    """Pull a 6-digit code from an email's subject+body."""
    for pat in OTP_PATTERNS:
        m = re.search(pat, text)
        if m:
            return m.group(1)
    return None


def _strip_html(text: str) -> str:
    return re.sub(r"<[^>]+>", " ", text)


# ---------------------------------------------------------------- dispatch

def fetch_otp_candidates(cfg: Config, verbose: bool = False, timeout: float = 90.0) -> list[str]:
    """Poll the student inbox for OTP codes, newest email first."""
    if cfg.gmail_token and os.path.exists(cfg.gmail_token):
        return _fetch_otp_via_gmail(cfg, verbose=verbose, timeout=timeout)
    if cfg.imap_app_password:
        return _fetch_otp_via_imap(cfg, verbose=verbose, timeout=timeout)
    raise EmailReadError(
        "No way to read email configured: set imap_app_password in config.json, "
        "or run 'setup-gmail' to use the Gmail API."
    )


# ---------------------------------------------------------------- IMAP

def _decode_mime_part(part) -> str:
    payload = part.get_payload(decode=True)
    if payload is None:
        return ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, errors="replace")
    except LookupError:
        return payload.decode("utf-8", errors="replace")


def _subject_of(msg) -> str:
    out: list[str] = []
    for text, enc in decode_header(msg.get("Subject", "")):
        if isinstance(text, bytes):
            try:
                text = text.decode(enc or "utf-8", errors="replace")
            except LookupError:
                text = text.decode("utf-8", errors="replace")
        out.append(str(text))
    return "".join(out)


def _fetch_otp_via_imap(cfg: Config, verbose: bool = False, timeout: float = 90.0) -> list[str]:
    """Return OTP codes found, newest email first."""
    deadline = time.time() + timeout
    first_attempt = True
    while time.time() < deadline:
        try:
            m = imaplib.IMAP4_SSL(cfg.imap_host, 993)
            m.login(cfg.imap_user, cfg.imap_app_password)
            m.select("INBOX")
            # Plain header searches (space-free tokens — imaplib's quoting
            # mangles anything fancier, and Gmail's X-GM-RAW rejects
            # parenthesized queries). IMAP SEARCH is a case-insensitive
            # substring match on header values.
            since = (date.today() - timedelta(days=2)).strftime("%d-%b-%Y")
            ids: list[bytes] = []
            for hdr, val in OTP_HEADER_SEARCHES:
                try:
                    status, res = m.search(None, "SINCE", since, "HEADER", hdr, val)
                    if status == "OK":
                        ids += (res or [b""])[0].split()
                except imaplib.IMAP4.error:
                    pass
            if not ids:  # last resort: everything in the window
                status, res = m.search(None, "SINCE", since)
                ids = (res or [b""])[0].split() if status == "OK" else []
            # IMAP ids ascend with time — descending = newest first
            ids = sorted(set(ids), key=int, reverse=True)

            found: list[str] = []
            for i in ids[:IMAP_FETCH_LIMIT]:  # newest first
                status, msg_data = m.fetch(i, "(RFC822)")
                if status != "OK":
                    continue
                msg = _message_from_fetch(msg_data)
                sent = parsedate_to_datetime(msg.get("Date"))
                if sent and sent.tzinfo:
                    sent = sent.astimezone()
                body = ""
                for part in msg.walk():
                    ct = part.get_content_type()
                    if ct == "text/plain":
                        body += _decode_mime_part(part) + "\n"
                    elif ct == "text/html":  # strip tags so split-up digits still match
                        body += _strip_html(_decode_mime_part(part)) + "\n"
                code = extract_otp(_subject_of(msg) + "\n" + body)
                if verbose:
                    when = f"{sent:%H:%M:%S}" if sent else "?"
                    log.info(
                        "mail %s from %s subject=%r otp=%s",
                        when, msg.get("From"), _subject_of(msg)[:50],
                        "found" if code else "none",
                    )
                if code and code not in found:
                    found.append(code)
            m.logout()
            if found:
                return found
        except imaplib.IMAP4.error as e:
            if first_attempt and "LOGIN failed" in str(e):
                raise EmailReadError(
                    "IMAP login failed. For Gmail: enable 2-Step Verification, then create an "
                    "App Password (myaccount.google.com/apppasswords) and use it as "
                    "imap_app_password. Also enable IMAP under Settings > Forwarding and IMAP."
                ) from e
            if verbose:
                log.info("imap error: %s", e)
        first_attempt = False
        time.sleep(EMAIL_POLL_INTERVAL_S)
    raise TimeoutError("Timed out waiting for the OTP email — try --otp CODE instead.")


def _message_from_fetch(msg_data) -> object:
    for part in msg_data:
        if isinstance(part, tuple):
            return message_from_bytes(part[1])
    return message_from_bytes(msg_data[0])


# ---------------------------------------------------------------- Gmail API

def _gmail_access_token(cfg: Config) -> str:
    """Return a valid access token, refreshing (and persisting) if stale."""
    tok_path = cfg.gmail_token
    with open(tok_path) as f:
        tok = json.load(f)
    if tok.get("expires_at", 0) > time.time() + 60:
        return tok["access_token"]
    r = requests.post(
        GMAIL_TOKEN_URL,
        data={
            "client_id": tok["client_id"],
            "client_secret": tok["client_secret"],
            "refresh_token": tok["refresh_token"],
            "grant_type": "refresh_token",
        },
        timeout=30,
    )
    r.raise_for_status()
    data = r.json()
    tok["access_token"] = data["access_token"]
    tok["expires_at"] = time.time() + int(data.get("expires_in", 3600))
    with open(tok_path, "w") as f:
        json.dump(tok, f)
    os.chmod(tok_path, 0o600)
    return tok["access_token"]


def _gmail_search(cfg: Config, query: str) -> list[dict]:
    token = _gmail_access_token(cfg)
    r = requests.get(
        f"{GMAIL_API}/messages",
        params={"q": query, "maxResults": GMAIL_RESULTS},
        headers={"Authorization": f"Bearer {token}"},
        timeout=30,
    )
    r.raise_for_status()
    return r.json().get("messages", [])


def _gmail_message_text(cfg: Config, msg_id: str) -> str:
    token = _gmail_access_token(cfg)
    r = requests.get(
        f"{GMAIL_API}/messages/{msg_id}",
        params={"format": "full"},
        headers={"Authorization": f"Bearer {token}"},
        timeout=30,
    )
    r.raise_for_status()
    payload = r.json().get("payload", {})

    def parts_of(node, acc):
        if node.get("mimeType") in ("text/plain", "text/html"):
            d = node.get("body", {}).get("data")
            if d:
                d += "=" * (-len(d) % 4)
                acc.append(base64.urlsafe_b64decode(d).decode("utf-8", errors="replace"))
        for p in node.get("parts", []):
            parts_of(p, acc)

    acc: list[str] = []
    parts_of(payload, acc)
    return "\n".join(acc)


def _fetch_otp_via_gmail(cfg: Config, verbose: bool = False, timeout: float = 90.0) -> list[str]:
    deadline = time.time() + timeout
    query = "newer_than:2d (from:cybervidya OR from:no-reply OR subject:otp OR subject:verification OR subject:login)"
    while time.time() < deadline:
        try:
            found: list[str] = []
            for m in _gmail_search(cfg, query):  # API returns newest first
                text = _strip_html(_gmail_message_text(cfg, m["id"]))
                code = extract_otp(text)
                if verbose:
                    snippet = re.sub(r"\s+", " ", text[:80])
                    log.info("mail %s… otp=%s | %r", m["id"][:8],
                             "found" if code else "none", snippet[:60])
                if code and code not in found:
                    found.append(code)
            if found:
                return found
        except requests.HTTPError as e:
            if verbose:
                log.info("gmail api error: %s", e)
        time.sleep(EMAIL_POLL_INTERVAL_S)
    raise TimeoutError("Timed out waiting for the OTP email — try --otp CODE instead.")


# ---------------------------------------------------------------- OAuth setup

def setup_gmail_oauth(cfg: Config) -> None:
    """One-time OAuth: open the browser, the user consents, the refresh token
    is saved to gmail_token.json (mode 600) and used from then on."""
    secret_path = cfg.gmail_client_secret or "gmail_client_secret.json"
    if not os.path.exists(secret_path):
        raise EmailReadError(
            f"Missing {secret_path}. Create it at console.cloud.google.com:\n"
            "  1. Create a project → APIs & Services → Library → enable 'Gmail API'\n"
            "  2. OAuth consent screen → External → add your @kiet.edu as a test user\n"
            "  3. Credentials → Create credentials → OAuth client ID → 'Desktop app'\n"
            "  4. Download the JSON and save it as gmail_client_secret.json in this folder"
        )
    with open(secret_path) as f:
        client = json.load(f)["installed"]

    state = secrets.token_urlsafe(16)
    params = {
        "client_id": client["client_id"],
        "redirect_uri": "http://localhost:8765/",
        "response_type": "code",
        "scope": GMAIL_READONLY_SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    }
    auth_url = GMAIL_AUTH_URL + "?" + urllib.parse.urlencode(params)

    got: dict = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.urlparse(self.path)
            if q.path != "/":
                self.send_response(404)
                self.end_headers()
                return
            got.update(urllib.parse.parse_qs(q.query))
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<h2>Authorization received - you can close this tab.</h2>")

        def log_message(self, *a):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 8765), Handler)
    threading.Thread(target=server.handle_request, daemon=True).start()
    print("Opening browser for Google authorization…")
    webbrowser.open(auth_url)
    server.handle_request()  # blocks until the callback lands
    server.server_close()

    if got.get("state", [""])[0] != state or "code" not in got:
        raise EmailReadError("Authorization failed (state mismatch or no code). Try again.")

    r = requests.post(
        GMAIL_TOKEN_URL,
        data={
            "code": got["code"][0],
            "client_id": client["client_id"],
            "client_secret": client["client_secret"],
            "redirect_uri": "http://localhost:8765/",
            "grant_type": "authorization_code",
        },
        timeout=30,
    )
    r.raise_for_status()
    data = r.json()
    if "refresh_token" not in data:
        raise EmailReadError(
            "No refresh_token returned — Google is in 'test' mode and needs re-consent."
        )
    token = {
        "client_id": client["client_id"],
        "client_secret": client["client_secret"],
        "refresh_token": data["refresh_token"],
        "access_token": data["access_token"],
        "expires_at": time.time() + int(data.get("expires_in", 3600)),
    }
    out = cfg.gmail_token
    with open(out, "w") as f:
        json.dump(token, f, indent=2)
    os.chmod(out, 0o600)
    print(f"Saved {out} — the tool will now read OTPs via the Gmail API.")
