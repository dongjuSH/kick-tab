"""The service-wide mail counts (Resend free tier: 100 a day), in this process's memory.

Verification codes and review notices share one count. A few mails are set aside for the
operator's own code, so the admin page opens even when the shared count is used up.
"""

from app.config import settings
from app.core.rate_limit import Limit, RateLimiter

HOUR, DAY = 60 * 60, 24 * 60 * 60
ADMIN_HOURLY, ADMIN_DAILY = 4, 8

mail_quota = RateLimiter(
    [
        Limit(max(1, settings.email_hourly_limit - ADMIN_HOURLY), HOUR),
        Limit(max(1, settings.email_daily_limit - ADMIN_DAILY), DAY),
    ]
)
admin_mail_quota = RateLimiter([Limit(ADMIN_HOURLY, HOUR), Limit(ADMIN_DAILY, DAY)])
MAIL_QUOTA_KEY = "verification-mail"
