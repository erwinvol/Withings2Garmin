"""Unit tests for the built-in cron and interval scheduler."""

from datetime import datetime, timezone

import pytest

from src.scheduler import get_next_run_time, validate_cron_expression


def test_validate_cron_expression():
    assert validate_cron_expression("0 8,20 * * *") == "0 8,20 * * *"
    assert validate_cron_expression("  */30 * * * *  ") == "*/30 * * * *"
    with pytest.raises(ValueError):
        validate_cron_expression("not a cron")
    with pytest.raises(ValueError):
        validate_cron_expression("")


def test_get_next_run_time_cron(monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    now = datetime(2026, 12, 30, 7, 30, 0, tzinfo=timezone.utc)
    nxt = get_next_run_time(cron_expr="0 8,20 * * *", now=now)
    assert nxt == datetime(2026, 12, 30, 8, 0, 0, tzinfo=timezone.utc)

    later = datetime(2026, 12, 30, 8, 5, 0, tzinfo=timezone.utc)
    nxt2 = get_next_run_time(cron_expr="0 8,20 * * *", now=later)
    assert nxt2 == datetime(2026, 12, 30, 20, 0, 0, tzinfo=timezone.utc)


def test_get_next_run_time_interval_fallback(monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    now = datetime(2026, 12, 30, 10, 0, 0, tzinfo=timezone.utc)
    nxt = get_next_run_time(cron_expr=None, interval_minutes=45, now=now)
    assert nxt == datetime(2026, 12, 30, 10, 45, 0, tzinfo=timezone.utc)
