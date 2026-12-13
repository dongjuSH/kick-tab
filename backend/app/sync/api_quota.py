"""Reconcile the shared API-Football budget with the provider's own count (10 SEO A).

Run at the switch to the shared budget (`uv run python -m app.sync api_quota_seed`, after every
process still on the old code has stopped and before the new ones start) and every hour at
:50. The day's total is our own count of reservations; this adds what the provider counted
beyond it (use outside the shared budget: an old process, a test on the provider's site).

It is a check, not a limit: use outside the shared budget between two runs is not stopped, so
data requests go only through the new code (Codex 설계 검토 2026-12-05).

- /status is not counted against the provider's quota and takes no budget here.
- Correction = max(0, provider - total read just before asking), added to the total as it is
  when applied, so reservations made while waiting for the answer are kept (some may be
  counted twice: the safe side).
- The day is the database's, read before and after the provider's answer; within two minutes
  of 00:00 UTC nothing is stored (the provider's reset may lag ours) and the run fails, so a
  switch seed is never recorded as done when it was not.
"""

import logging
from datetime import datetime, timedelta

from app.config import settings
from app.providers.api_football import ApiFootballBudgetUnavailable
from app.providers.api_quota import QuotaUnavailable, default_quota
from app.sync.registry import JobContext, register_job

logger = logging.getLogger(__name__)

MIDNIGHT_GUARD = timedelta(minutes=2)


def _near_midnight(moment: datetime) -> bool:
    since = moment - moment.replace(hour=0, minute=0, second=0, microsecond=0)
    return since < MIDNIGHT_GUARD or since > timedelta(days=1) - MIDNIGHT_GUARD


def _not_reconciled(reason: str) -> ApiFootballBudgetUnavailable:
    return ApiFootballBudgetUnavailable(f"API-Football budget not reconciled: {reason}")


@register_job(
    "api_quota_seed",
    description="Reconcile today's shared API-Football budget with the provider (/status): "
    "at the switch and hourly",
    schedule={"trigger": "cron", "minute": 50},
)
def seed_api_quota(ctx: JobContext) -> None:
    client = ctx.api_football()
    quota = default_quota()
    try:
        for _ in range(2):
            start = quota.db_now()
            if _near_midnight(start):
                raise _not_reconciled("too close to 00:00 UTC")
            day = start.date()
            before = quota.total(day)
            used, limit = client.provider_usage()
            end = quota.db_now()
            if _near_midnight(end):
                raise _not_reconciled("too close to 00:00 UTC")
            if end.date() == day:
                break
        else:
            raise _not_reconciled("the day changed")
        if limit < settings.api_football_daily_budget:
            raise _not_reconciled(
                f"provider limit {limit} is below the budget {settings.api_football_daily_budget}"
            )
        ctx.guard()
        if ctx.guard_write is None:
            result = quota.reconcile(day, used, before)
        else:
            result = quota.reconcile(day, used, before, guard_write=ctx.guard_write)
    except QuotaUnavailable as exc:
        raise _not_reconciled(str(exc)) from None
    if result.stored < used:
        raise _not_reconciled(f"stored {result.stored} < provider {used}")
    ctx.recorded.update(
        day=day.isoformat(), total_before=before, provider_used=used, provider_limit=limit,
        total_at_apply=result.total_at_apply, added=result.added, stored_total=result.stored,
    )
    log = logger.warning if result.added else logger.info
    log("API-Football budget reconciled: provider %d, ours %d, added %d, stored %d",
        used, before, result.added, result.stored)
