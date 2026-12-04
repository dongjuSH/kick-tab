"""Seed today's shared API-Football budget with the provider's own count (10 SEO A).

Run once when switching to the shared budget (`uv run python -m app.sync api_quota_seed`),
after every process still on the old code has stopped and before the new ones start: an empty
api_quota_days row does not mean the provider has counted nothing today. /status is not
counted against the provider's quota and takes no budget here; the day's total only rises.
"""

import logging
from datetime import UTC, datetime

from app.providers.api_quota import default_quota
from app.sync.registry import JobContext, register_job

logger = logging.getLogger(__name__)


@register_job(
    "api_quota_seed",
    description="Raise today's shared API-Football budget to the provider's count (/status)",
)
def seed_api_quota(ctx: JobContext) -> None:
    client = ctx.api_football()
    used, limit = client.provider_usage()
    default_quota().observe(datetime.now(UTC).date(), limit, limit - used)
    ctx.recorded["provider_used"] = used
    logger.info("API-Football budget seeded: provider counted %d of %d today", used, limit)
