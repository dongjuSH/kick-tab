"""When review moderation applies (user decision 2026-12-15): its switches, and never before
the day the terms that describe it take effect (00:00 KST of `REVIEW_RULES_START`)."""

from datetime import UTC, datetime, time, timedelta

from app.config import settings
from app.core.kst import KST

# From the first time a review was hidden to the operator's decision (terms 제8조 제7항·제8항).
DECIDE_WITHIN = timedelta(days=30)


def rules_start() -> datetime | None:
    day = settings.review_rules_start
    return datetime.combine(day, time(), KST).astimezone(UTC) if day else None


def _on(switch: bool, now: datetime) -> bool:
    start = rules_start()
    return switch and start is not None and now >= start


def checks_on(now: datetime) -> bool:
    return _on(settings.review_checks_enabled, now)


def admin_on(now: datetime) -> bool:
    return _on(settings.review_admin_enabled, now)
