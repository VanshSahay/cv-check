"""Command-line interface.

Usage:
  cv-check check              # login (if needed) + check today + notify
  cv-check check --no-notify  # dry run
  cv-check check --dump       # save raw API responses (debugging)
  cv-check check --otp 123456 # supply the OTP manually
  cv-check check --days-ago 1 # yesterday's report
  cv-check check --date 2026-08-27
  cv-check verify-login       # just test auth, print session info
  cv-check today              # cached session only (no login)
  cv-check total              # overall attendance per subject (cached session)
  cv-check watch              # background watcher (see scripts/install_watch_launchd.sh)

Exit codes: 0 = ok, 1 = error, 2 = marked absent today (for scripting).
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import date, timedelta

from . import __version__
from .api import ApiClient, ApiError, UnauthorizedError
from .attendance import DayReport, fetch_attendance_totals, fetch_day_report, unseen_absences
from .auth import AuthError, drop_cached_session, load_cached_session, login, save_cached_session
from .config import Config, ConfigError
from .email_reader import EmailReadError, setup_gmail_oauth
from .notifier import notify

log = logging.getLogger(__name__)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_ABSENT = 2

# Commands that talk to the API at all (vs. setup-gmail, which doesn't need credentials).
API_COMMANDS = ("check", "verify-login", "today", "total", "watch")


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    # requests' connection pool is chatty at DEBUG — keep it out of our logs
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="cv-check",
        description="CyberVidya (KIET) attendance checker — flags days you're marked absent.",
    )
    ap.add_argument("command", choices=["check", "verify-login", "today", "total", "setup-gmail", "watch"])
    ap.add_argument("--config", help="path to config.json")
    ap.add_argument("--verbose", "-v", action="store_true", help="log diagnostics")
    ap.add_argument("--dump", action="store_true", help="save raw API responses (dump_*.json)")
    ap.add_argument("--no-notify", action="store_true", help="skip notifications")
    ap.add_argument("--force-login", action="store_true", help="ignore cached session, fresh login")
    ap.add_argument("--otp", help="supply the OTP manually instead of reading email")
    ap.add_argument("--interval", type=int, default=10, metavar="MIN",
                    help="watch: poll interval in minutes (default 10)")
    ap.add_argument("--date", metavar="YYYY-MM-DD",
                    help="check/today: report for this date instead of today")
    ap.add_argument("--days-ago", type=int, default=0, metavar="N",
                    help="check/today: report N days back from today")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return ap.parse_args(argv)


def _resolve_day(args: argparse.Namespace) -> date:
    """The day to report on: --date takes precedence, else today minus --days-ago."""
    if args.date:
        try:
            return date.fromisoformat(args.date)
        except ValueError:
            raise ValueError(f"--date must be YYYY-MM-DD, got {args.date!r}")
    return date.today() - timedelta(days=args.days_ago)


def _get_session(cfg: Config, force_login: bool, otp: str | None, verbose: bool):
    """Cached session unless forced/expired; otherwise a full OTP login."""
    if not force_login:
        cached = load_cached_session(cfg.cache_path())
        if cached:
            return cached
    session = login(cfg, code=otp, verbose=verbose)
    save_cached_session(session, cfg.cache_path())
    return session


def _print_report(report: DayReport) -> None:
    today = report.day
    label = "Today" if today == date.today() else f"Report for {today.isoformat()}"
    if report.is_empty:
        print(f"No lectures found for {today.isoformat()} — no class that day.")
        return
    absent, present, unmarked = report.absent, report.present, report.unmarked
    print(f"{label} ({today.strftime('%A')}): "
          f"{len(present)} present, {len(absent)} absent, {len(unmarked)} not marked yet")
    for l in sorted(present, key=lambda x: x.time_slot):
        print(f"  [  ok  ] {l.subject:<40} {l.time_slot:<22} {l.status}")
    for l in sorted(absent, key=lambda x: x.time_slot):
        print(f"  [ABSENT] {l.subject:<40} {l.time_slot:<22} {l.status}")
    for l in sorted(unmarked, key=lambda x: x.time_slot):
        print(f"  [  ??  ] {l.subject:<40} {l.time_slot:<22} not marked yet")


# ---------------------------------------------------------------- commands

def cmd_check(cfg: Config, args: argparse.Namespace) -> int:
    # A login from anywhere (e.g. the web UI) revokes the previous session
    # token, so on 401 we re-login once and retry.
    day = _resolve_day(args)
    for attempt in (1, 2):
        session = _get_session(cfg, force_login=args.force_login, otp=args.otp,
                               verbose=args.verbose)
        client = ApiClient(cfg.api_base, session.headers)
        try:
            report = fetch_day_report(client, cfg, day,
                                      dump=args.dump, verbose=args.verbose)
            break
        except UnauthorizedError as e:
            if attempt == 1:
                log.info("Session expired (401) — logging in again…")
                drop_cached_session(cfg.cache_path())
                continue
            raise e

    _print_report(report)

    if report.absent and not args.no_notify:
        title = "⚠️ You've been marked ABSENT"
        lines = ", ".join(f"{l.subject} ({l.time_slot})" for l in report.absent)
        notify(cfg, title, f"In {lines} today.")
    elif not report.absent and not args.no_notify and cfg.notify_all_clear:
        notify(cfg, "Attendance all clear ✅", "Marked present in every lecture today.")

    return EXIT_ABSENT if report.absent else EXIT_OK


def cmd_watch(cfg: Config, args: argparse.Namespace) -> int:
    """Background watcher: poll every --interval minutes, notify on each new
    absence, keep the cached session warm, survive transient API errors
    (including the portal's OTP rate limit — wait it out and retry).

    Never returns; run under launchd with RunAtLoad + KeepAlive.
    """
    interval_s = max(1, args.interval) * 60
    # The launchd log file is the only observability — heartbeat at INFO.
    logging.getLogger().setLevel(logging.INFO)
    seen: set[str] = set()
    last_day: date | None = None
    log.info("watch: started (poll every %s min)", args.interval)
    while True:
        try:
            today = date.today()
            if last_day != today:
                seen.clear()
                last_day = today
                log.info("watch: new day %s", today)
            session = _get_session(cfg, force_login=False, otp=None, verbose=False)
            report = fetch_day_report(ApiClient(cfg.api_base, session.headers), cfg, today)
            new_absences, seen = unseen_absences(report, seen)
            for l in new_absences:
                notify(cfg, "⚠️ You've been marked ABSENT",
                       f"{l.subject} ({l.time_slot}) — marked absent today.")
            log.info("watch: %s — %d present, %d absent, %d unmarked, %d new",
                     today, len(report.present), len(report.absent),
                     len(report.unmarked), len(new_absences))
        except UnauthorizedError:
            # e.g. the web UI logged in and revoked our token — next cycle re-logins
            log.warning("watch: session revoked (401) — fresh login on next cycle")
            drop_cached_session(cfg.cache_path())
        except (AuthError, EmailReadError, TimeoutError, ApiError) as e:
            # includes the OTP rate-limit case — wait it out, retry next cycle
            log.warning("watch: %s — retrying in %ss", e, interval_s)
        time.sleep(interval_s)


def cmd_today(cfg: Config, args: argparse.Namespace) -> int:
    """Print today's lectures from the cached session (no login)."""
    session = load_cached_session(cfg.cache_path())
    if not session:
        print("No cached session — run 'check' or 'verify-login' first.")
        return EXIT_OK
    report = fetch_day_report(ApiClient(cfg.api_base, session.headers), cfg, _resolve_day(args))
    for l in sorted(report.known + report.unmarked, key=lambda x: x.time_slot):
        mark = "ABSENT" if l.is_absent else ("ok" if l.status else "??")
        print(f"[{mark:>6}] {l.subject:<40} {l.time_slot:<22} {l.status}")
    return EXIT_OK


def cmd_total(cfg: Config, args: argparse.Namespace) -> int:
    """Overall attendance per subject for the semester so far (cached session).

    Totals come from the same percentage endpoint the day report uses — it
    returns every lecture the portal has on record per course component —
    summed across all components, so no extra API surface is needed.
    """
    session = load_cached_session(cfg.cache_path())
    if not session:
        print("No cached session — run 'check' or 'verify-login' first.")
        return EXIT_OK
    totals = fetch_attendance_totals(ApiClient(cfg.api_base, session.headers), cfg,
                                     dump=args.dump)
    print(f"Attendance across {len(totals)} subjects:")
    present = sum(t.present for t in totals)
    marked = sum(t.marked for t in totals)
    for t in totals:
        pct = f"{t.percent:.1f}%" if t.percent is not None else "no lectures marked yet"
        risk = "  ⚠️ below 75%" if t.percent is not None and t.percent < 75 else ""
        print(f"  {t.course_code:<9} {t.course_name:<42} "
              f"{t.present:>3}/{t.marked:<3} ({pct}){risk}")
    if marked:
        print(f"Overall: {present}/{marked} lectures present "
              f"({100.0 * present / marked:.1f}%)")
    return EXIT_OK


def cmd_verify_login(cfg: Config, args: argparse.Namespace) -> int:
    session = login(cfg, code=args.otp, verbose=args.verbose)
    save_cached_session(session)
    print(f"Logged in as {cfg.username} (id={session.user_id})")
    print("Authorization:", session.auth_pref + session.token[:30] + "...")
    return EXIT_OK


# ---------------------------------------------------------------- entry

def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    _setup_logging(args.verbose)

    try:
        cfg = Config.load(args.config)
        # setup-gmail and manual-OTP runs don't need email access configured.
        need_email = args.command in API_COMMANDS and not args.otp
        cfg.validate(need_email=need_email)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_ERROR

    try:
        if args.command == "setup-gmail":
            setup_gmail_oauth(cfg)
            return EXIT_OK
        if args.command == "verify-login":
            return cmd_verify_login(cfg, args)
        if args.command == "check":
            return cmd_check(cfg, args)
        if args.command == "watch":
            return cmd_watch(cfg, args)
        if args.command == "total":
            return cmd_total(cfg, args)
        return cmd_today(cfg, args)  # today
    except (AuthError, EmailReadError, TimeoutError, ApiError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
