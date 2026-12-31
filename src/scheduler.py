"""Built-in cron and interval scheduling helpers for Withings2Garmin."""

import logging
from datetime import datetime, timedelta
from typing import Optional

from croniter import croniter

from src.garmin_client import get_host_timezone

logger = logging.getLogger(__name__)


def validate_cron_expression(expr: str) -> str:
    """Validate a standard 5-field cron expression and return it stripped."""
    cleaned = (expr or "").strip()
    if not cleaned:
        raise ValueError("Cron expression cannot be empty.")
    if not croniter.is_valid(cleaned):
        raise ValueError(
            f"Invalid cron expression: {cleaned!r} (expected 5-field cron like '0 8 * * *')"
        )
    return cleaned


def get_next_run_time(
    cron_expr: Optional[str] = None,
    interval_minutes: int = 60,
    now: Optional[datetime] = None,
) -> datetime:
    """Calculate the next scheduled run time in the host local timezone.

    Uses `cron_expr` when provided; otherwise falls back to `interval_minutes`.
    """
    tz = get_host_timezone()
    base = now.astimezone(tz) if now is not None else datetime.now(tz)

    if cron_expr and cron_expr.strip():
        validated = validate_cron_expression(cron_expr)
        return croniter(validated, base).get_next(datetime)

    minutes = max(int(interval_minutes), 1)
    return base + timedelta(minutes=minutes)
