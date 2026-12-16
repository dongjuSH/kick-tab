"""Every minute on the collecting server: send the waiting review notices and tell the
operator, with counts only, that something waits for them. Not a sync job (no `sync_runs`
row each minute); the scheduler adds it directly.
"""

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.models.moderation import ReviewStrike
from app.models.review import Review
from app.notifications.discord import notify_moderation
from app.services.mailer import get_email_sender
from app.services.moderation import (
    NEED_HAND,
    end_rights_holds,
    needs_correction,
    rights_to_tell,
)
from app.services.review_mail import send_due
from app.services.review_policy import DECIDE_WITHIN

logger = logging.getLogger(__name__)

# The daily reminder starts this long after a review was hidden (30 days to decide).
REMIND_AFTER = timedelta(days=23)


def _need_hand(db: Session) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(ReviewStrike)
            .where(
                ReviewStrike.mail_state.in_(NEED_HAND),
                ReviewStrike.voided_at.is_(None),
            )
        )
        or 0
    )


def alert_new_holds(db: Session, now: datetime) -> int:
    """One alert per hidden review (grouped). A failed alert is not repeated: the list on
    the admin page stays the source of truth."""
    found = db.scalars(
        update(Review)
        .where(Review.visibility == "hidden", Review.hold_alerted_at.is_(None))
        .values(hold_alerted_at=now)
        .returning(Review.id)
    ).all()
    db.commit()
    if found:
        notify_moderation(f"확인할 경기 평가 {len(found)}건이 생겼습니다.", now)
    return len(found)


def end_rights(db: Session, now: datetime) -> int:
    """A rights request hides a review for thirty days at most: write down the end and tell the
    operator, with the switches off too."""
    shown, kept = end_rights_holds(db, now)
    if shown or kept:
        notify_moderation(
            f"권리 침해 요청으로 숨긴 지 30일이 지난 경기 평가 {shown + kept}건의 임시조치를 "
            f"끝냈습니다(다시 공개 {shown}건, 일반 검수로 남김 {kept}건). "
            "신청인과 작성자에게 알려 주세요.",
            now,
        )
    return shown + kept


def remind_due_holds(db: Session, now: datetime) -> int:
    """Once a day (with the clean-up job), every day until it is done: reviews with seven days
    or less left, those past the thirty days, people not told yet about a rights request, and
    mails that need a correction."""

    def hidden(since: datetime, *more) -> int:
        query = select(func.count()).select_from(Review)
        query = query.where(Review.visibility == "hidden", Review.held_since <= since, *more)
        return db.scalar(query) or 0

    due, late = hidden(now - REMIND_AFTER), hidden(now - DECIDE_WITHIN)
    rights = hidden(now - REMIND_AFTER, Review.hold_reason == "rights")
    untold = len(rights_to_tell(db))
    outdated = select(func.count()).select_from(ReviewStrike).where(needs_correction())
    corrections = db.scalar(outdated) or 0
    lines = []
    if due > late:
        lines.append(f"확인 기한(30일)이 7일 이하로 남은 경기 평가가 {due - late}건 있습니다.")
    if rights:
        lines.append(f"그 가운데 권리 침해 요청 {rights}건은 기한이 되면 저절로 다시 공개됩니다.")
    if late:
        lines.append(
            f"확인 기한이 지난 경기 평가가 {late}건 있습니다. 오늘 해제하거나 삭제해 주세요."
        )
    if untold:
        lines.append(f"신청인이나 작성자에게 알리지 않은 권리 침해 조치가 {untold}건 있습니다.")
    if corrections:
        lines.append(f"바로잡은 횟수·제한을 회원에게 알려야 하는 조치가 {corrections}건 있습니다.")
    if lines:
        notify_moderation(" ".join(lines), now)
    return due


def run(sessions: sessionmaker[Session] | None = None) -> None:
    """Never raises: a failure here must not stop the scheduler thread."""
    from app.db.session import get_sessionmaker

    sessions = sessions or get_sessionmaker()
    try:
        with sessions() as db:
            end_rights(db, datetime.now(UTC))
            alert_new_holds(db, datetime.now(UTC))
            before = _need_hand(db)
            db.rollback()
        send_due(sessions, get_email_sender())
        with sessions() as db:
            more = _need_hand(db) - before
        if more > 0:
            notify_moderation(
                f"보내지 못했거나 직접 처리할 안내 메일이 {more}건 생겼습니다.",
                datetime.now(UTC),
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Review notices failed: %s", type(exc).__name__)
