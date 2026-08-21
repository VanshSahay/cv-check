"""Notification channels: macOS, Telegram, email.

A channel that fails (network down, bad token, …) is logged and never fatal —
the report is always printed to stdout regardless.
"""

from __future__ import annotations

import logging
import smtplib
import subprocess

import requests

from .config import Config

log = logging.getLogger(__name__)


def notify_macos(title: str, message: str) -> None:
    subprocess.run(
        ["osascript", "-e",
         f'display notification "{message}" with title "{title}" sound name "Sosumi"'],
        capture_output=True,
        check=False,
    )


def notify_telegram(cfg: Config, message: str) -> None:
    if not cfg.telegram_bot_token or not cfg.telegram_chat_id:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{cfg.telegram_bot_token}/sendMessage",
            json={"chat_id": cfg.telegram_chat_id, "text": message},
            timeout=20,
        )
    except requests.RequestException as e:
        log.warning("telegram notify failed: %s", e)


def notify_email(cfg: Config, subject: str, message: str) -> None:
    if not cfg.notify_email_to:
        return
    smtp_user = cfg.smtp_user or cfg.imap_user
    smtp_pass = cfg.smtp_app_password or cfg.imap_app_password
    text = f"From: {smtp_user}\nTo: {cfg.notify_email_to}\nSubject: {subject}\n\n{message}"
    try:
        with smtplib.SMTP_SSL(cfg.smtp_host, 465, timeout=20) as s:
            s.login(smtp_user, smtp_pass)
            s.sendmail(smtp_user, [cfg.notify_email_to], text)
    except smtplib.SMTPException as e:
        log.warning("email notify failed: %s", e)


def notify(cfg: Config, title: str, message: str) -> None:
    """Send via every configured channel, and always print the report."""
    if cfg.notify_macos:
        notify_macos(title, message)
    notify_telegram(cfg, f"{title}\n{message}")
    notify_email(cfg, title, message)
    print(f"\n{title}\n{message}")
