"""Configuration loading and validation.

Credentials and notification preferences live in ``config.json`` (mode 600),
next to the project or in ``~/.config/cybervidya/config.json``.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, fields

from .api import API_BASE

DEFAULT_CONFIG_PATHS = ["config.json", os.path.expanduser("~/.config/cybervidya/config.json")]


class ConfigError(Exception):
    """Config is missing, unreadable, or invalid."""


@dataclass
class Config:
    # --- required ---
    username: str = ""        # roll number, e.g. 202400000000000
    password: str = ""        # portal password (plaintext in config.json, chmod 600)
    student_id: int = 0       # numeric student id (from browser devtools, NOT the roll no)
    api_base: str = API_BASE  # overridable for forks of other institutions

    # where config.json was loaded from; session cache lives next to it
    loaded_path: str | None = None

    # --- email access: IMAP app password (B) ---
    imap_host: str = "imap.gmail.com"
    imap_user: str = ""
    imap_app_password: str = ""

    # --- email access: Gmail API (A, via `cv-check setup-gmail`) ---
    gmail_client_secret: str = "gmail_client_secret.json"
    gmail_token: str = "gmail_token.json"

    # --- notifications ---
    notify_macos: bool = True
    notify_all_clear: bool = False
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    notify_email_to: str = ""
    smtp_host: str = "smtp.gmail.com"
    smtp_user: str = ""
    smtp_app_password: str = ""

    @classmethod
    def load(cls, path: str | None = None) -> "Config":
        """Load from the first existing candidate path. Unknown keys are ignored."""
        candidates = [path] if path else DEFAULT_CONFIG_PATHS
        for p in candidates:
            if p and os.path.exists(p):
                with open(p) as f:
                    raw = json.load(f)
                known = {f.name for f in fields(cls)}
                cfg = cls(**{k: v for k, v in raw.items() if k in known})
                cfg.loaded_path = os.path.abspath(p)
                if isinstance(cfg.student_id, str) and cfg.student_id.isdigit():
                    cfg.student_id = int(cfg.student_id)
                return cfg
        raise ConfigError(
            "No config.json found. Copy config.example.json to config.json "
            "and fill in your details."
        )

    def cache_path(self) -> str:
        """Path for session_cache.json — next to the config file so it stays
        stable no matter which directory the command is run from."""
        d = os.path.dirname(self.loaded_path) if self.loaded_path else "."
        return os.path.join(d, "session_cache.json")

    def validate(self, need_email: bool = True) -> None:
        """Raise ConfigError with a precise message when something is missing."""
        missing = [k for k in ("username", "password") if not getattr(self, k)]
        if missing:
            raise ConfigError(f"config.json is missing: {', '.join(missing)}")
        if not self.student_id:
            raise ConfigError(
                "config.json is missing 'student_id' (your numeric student id, "
                "visible in the attendance percentage requests in your browser)."
            )
        if need_email and not (self.imap_app_password or os.path.exists(self.gmail_token)):
            raise ConfigError(
                "No way to read email configured: set imap_app_password in config.json, "
                "or run 'setup-gmail' to use the Gmail API."
            )
