"""Login flow and session management for kiet.cybervidya.net.

Auth flow (decoded from the site's Angular bundle):
  1. POST /auth/encrypt/login  -- username/password AES-128-CBC encrypted
  2. OTP arrives by email      -- read via IMAP or the Gmail API
  3. POST /auth/verify/otp     -- returns the JWT + session metadata

Sessions last ~5h (JWT exp) and are cached in session_cache.json (mode 600).
Note: only ONE session exists per user — any new login (web UI or this tool)
revokes the previous token. Callers retry once on 401.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import time
from dataclasses import dataclass

from . import crypto
from .api import ApiClient, ApiError
from .config import Config
from .email_reader import fetch_otp_candidates

log = logging.getLogger(__name__)

LOGIN_PATH = "/auth/encrypt/login"
VERIFY_PATH = "/auth/verify/otp"

SESSION_CACHE = "session_cache.json"
# JWT is HS512-signed; exp lives in the unverified payload. ~5h validity.
SESSION_TTL_S = 18000
MIN_SESSION_LEFT_S = 60
OTP_VERIFY_DEADLINE_S = 180


class AuthError(Exception):
    """Login or OTP verification failed."""


@dataclass
class Session:
    user_id: int
    token: str
    auth_pref: str = "GlobalEducation "  # trailing space is part of the header value

    @property
    def headers(self) -> dict[str, str]:
        """The headers the Angular app sends: Authorization + UID."""
        return {
            "Authorization": self.auth_pref + self.token,
            "UID": str(self.user_id),
        }

    def to_cache(self) -> dict:
        return {"id": self.user_id, "token": self.token, "auth_pref": self.auth_pref}

    @classmethod
    def from_cache(cls, raw: dict) -> "Session":
        return cls(
            user_id=raw["id"],
            token=raw["token"],
            auth_pref=raw.get("auth_pref") or "GlobalEducation ",
        )


# ---------------------------------------------------------------- session cache

def _jwt_exp(token: str) -> int | None:
    """Decode the (unverified) JWT payload to read the exp claim."""
    try:
        payload_b64 = token.split(".")[1]
        payload_b64 += "=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64))
        return payload.get("exp")
    except (IndexError, ValueError, json.JSONDecodeError):
        return None


def load_cached_session(path: str = SESSION_CACHE) -> Session | None:
    """Return the cached session if it still has >1min of life, else None."""
    if not os.path.exists(path):
        return None
    try:
        with open(path) as f:
            raw = json.load(f)
        exp = raw.get("exp")
        if exp and exp - time.time() > MIN_SESSION_LEFT_S:
            return Session.from_cache(raw)
    except (json.JSONDecodeError, KeyError, TypeError):
        log.warning("Ignoring unreadable %s", path)
    return None


def save_cached_session(session: Session, path: str = SESSION_CACHE) -> None:
    cache = session.to_cache()
    cache["exp"] = _jwt_exp(session.token)
    with open(path, "w") as f:
        json.dump(cache, f)
    os.chmod(path, 0o600)


def drop_cached_session(path: str = SESSION_CACHE) -> None:
    """Remove the cached session (used after a 401 / forced re-login)."""
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


# ---------------------------------------------------------------- login

def login(cfg: Config, code: str | None = None, verbose: bool = False) -> Session:
    """Full login: encrypted creds -> OTP from email -> session token."""
    client = ApiClient(cfg.api_base, headers={})
    payload = {
        "userName": crypto.encrypt_site(cfg.username),
        "password": crypto.encrypt_site(cfg.password),
        "device": "WEB",
        "version": None,
        "reCaptchaToken": None,
    }
    try:
        data = client.post(LOGIN_PATH, json_body=payload).get("data") or {}
    except ApiError as e:
        # The portal rate-limits OTP generation per hour — likely after several
        # logins (web UI + this tool). Relay the server's reason, e.g.
        # "OTP generation limit reached. Please try again after 36 min(s) 8 sec(s)."
        if "OTP generation limit" in e.body:
            try:
                reason = json.loads(e.body).get("error", {}).get("reason")
            except json.JSONDecodeError:
                reason = None
            raise AuthError(reason or "OTP generation limit reached — try again later.") from e
        raise AuthError(f"Login request failed: {e.body or e}") from e

    if data.get("tfaEnable"):
        log.info("OTP sent to %s (transaction %s)", data.get("maskEmail"), data.get("transactionId"))
        data = _verify_otp_with_retry(client, cfg, data["transactionId"], code, verbose)
    else:
        log.info("No OTP required for this account")

    session = Session(
        user_id=data.get("id") or 0,
        token=data.get("token") or "",
        auth_pref=data.get("auth_pref") or "GlobalEducation ",
    )
    if not session.token:
        raise AuthError(f"Login response had no token: {data}")
    return session


def _verify_otp_with_retry(
    client: ApiClient, cfg: Config, transaction_id: str,
    manual_code: str | None, verbose: bool,
) -> dict:
    """Try candidate OTPs (manual code first, then newest email first) until one verifies."""
    candidates: list[str] = [manual_code] if manual_code else []
    seen: set[str] = set()
    deadline = time.time() + OTP_VERIFY_DEADLINE_S
    while time.time() < deadline:
        if not candidates:
            candidates = [
                c for c in fetch_otp_candidates(cfg, verbose=verbose) if c not in seen
            ]
            seen.update(candidates)
        if not candidates:
            time.sleep(3)
            continue
        code = candidates.pop(0)
        try:
            data = client.post(
                VERIFY_PATH,
                json_body={"otp": code, "transactionId": transaction_id,
                           "device": "WEB", "version": None},
            ).get("data") or {}
        except ApiError as e:
            data = {}
            if verbose:
                log.info("OTP %s rejected: %s", code, e.body or e)
        if data.get("token"):
            return data
        candidates = []  # refetch — there may be a newer/other code by now
        time.sleep(2)
    raise TimeoutError(
        "Could not verify OTP in time — try --otp CODE manually."
    )
