"""--date / --days-ago resolution for check/today."""

import argparse
from datetime import date, timedelta

import pytest

from cybervidya_checker.cli import _resolve_day


def _args(**kw) -> argparse.Namespace:
    ns = argparse.Namespace()
    ns.date = kw.get("date")
    ns.days_ago = kw.get("days_ago", 0)
    return ns


def test_default_is_today():
    assert _resolve_day(_args()) == date.today()


def test_days_ago_one_is_yesterday():
    assert _resolve_day(_args(days_ago=1)) == date.today() - timedelta(days=1)


def test_date_flag_takes_precedence_over_days_ago():
    assert _resolve_day(_args(date="2026-08-27", days_ago=1)) == date(2026, 8, 27)


def test_invalid_date_raises_clear_error():
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        _resolve_day(_args(date="not-a-date"))
