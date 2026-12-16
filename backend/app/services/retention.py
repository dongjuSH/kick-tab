"""Personal-data retention (privacy policy 제3조, user decision 2026-11-22).

Once a day, rows past their retention are deleted for good:
- email_verifications: 30 days after the last code was sent (the resend wait and the daily
  send limit only need minutes to a day);
- refresh_tokens: 30 days after they expired or were revoked (reuse detection only needs
  the family while its tokens could still be presented);
- feedback: 1 year after it was received;
- users.review_restricted_until and review_manual_until: cleared once ended (terms 제9조);
- review_moderation_log: 1 year after the action;
- review_removals that count for nothing (or were overturned) and overturned review_strikes:
  1 year. Those behind a counted violation stay until the member leaves;
- review_mail_sends (a random key and a moment, for the daily limit): 2 days;
- admin_confirmations: 30 days after they ended.
Live sessions, unexpired codes, newer feedback and running restrictions are never touched.

Each step commits on its own, so the job never holds locks on two kinds of rows at once and
cannot form a cycle with requests that lock the account row first (guide §6.2). A resend
that reads a row the job is deleting waits for the row lock (`request_code`).
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from app.models.feedback import Feedback
from app.models.moderation import (
    AdminConfirmation,
    ReviewMailSend,
    ReviewModerationLog,
    ReviewRemoval,
    ReviewStrike,
)
from app.models.user import EmailVerification, RefreshToken, User

VERIFICATION_RETENTION = timedelta(days=30)
SESSION_RETENTION = timedelta(days=30)
FEEDBACK_RETENTION = timedelta(days=365)
MODERATION_RETENTION = timedelta(days=365)


@dataclass(frozen=True)
class Purged:
    verifications: int
    refresh_tokens: int
    feedback: int
    restrictions: int
    moderation: int


def purge_expired(session: Session, now: datetime) -> Purged:
    """Delete or clear rows past their retention. Returns the counts."""

    def step(statement) -> int:
        count = session.execute(statement).rowcount
        session.commit()
        return count

    restrictions = step(
        update(User)
        .where(User.review_restricted_until.is_not(None), User.review_restricted_until <= now)
        .values(review_restricted_until=None)
    )
    verifications = step(
        delete(EmailVerification).where(
            EmailVerification.last_sent_at < now - VERIFICATION_RETENTION
        )
    )
    cutoff = now - SESSION_RETENTION
    refresh_tokens = step(
        delete(RefreshToken).where(
            or_(RefreshToken.expires_at < cutoff, RefreshToken.revoked_at < cutoff)
        )
    )
    feedback = step(delete(Feedback).where(Feedback.created_at < now - FEEDBACK_RETENTION))
    step(
        update(User)
        .where(User.review_manual_until.is_not(None), User.review_manual_until <= now)
        .values(review_manual_until=None)
    )
    old = now - MODERATION_RETENTION
    moderation = step(delete(ReviewModerationLog).where(ReviewModerationLog.at < old))
    moderation += step(
        delete(ReviewRemoval).where(
            ReviewRemoval.removed_at < old,
            or_(
                ReviewRemoval.strike_id.is_(None),
                ReviewRemoval.overturned_at < old,
                # Left the count with the whole violation (other terms apply to the member).
                ReviewRemoval.strike_id.in_(
                    select(ReviewStrike.id).where(ReviewStrike.voided_at < old)
                ),
            ),
        )
    )
    moderation += step(delete(ReviewStrike).where(ReviewStrike.voided_at < old))
    moderation += step(delete(ReviewMailSend).where(ReviewMailSend.at < now - timedelta(days=2)))
    moderation += step(delete(AdminConfirmation).where(AdminConfirmation.expires_at < cutoff))
    return Purged(verifications, refresh_tokens, feedback, restrictions, moderation)
