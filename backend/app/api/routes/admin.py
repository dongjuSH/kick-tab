"""The operator's page: hidden reviews, deletion, notice mails that need a hand (user
decision 2026-12-15). 404 for everyone but the operator account; everything past the code
step also needs this login session to be confirmed (`admin_access.py`)."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from app.api.auth import MaybeMember, session_family
from app.api.deps import RateLimit
from app.api.errors import ApiError
from app.core.rate_limit import Limit, retry_after_header
from app.db.session import get_db
from app.models.fixture import Fixture
from app.models.moderation import ReviewStrike
from app.models.reference import Competition, Team
from app.models.review import Review
from app.models.user import User
from app.schemas.admin import (
    AdminCodeVerify,
    AdminReviews,
    AdminReviewsResponse,
    AdminSession,
    AdminSessionResponse,
    HeldReview,
    NoticeAnswer,
    NoticeItem,
    NoticeProblem,
    ReleaseRequest,
    RemovalOutcome,
    RemovalOutcomeResponse,
    RemoveRequest,
)
from app.schemas.auth import EmailCodeSent
from app.schemas.common import DataResponse
from app.services import accounts, admin_access, moderation, review_mail
from app.services.accounts import RESEND_WAIT, utcnow
from app.services.fixtures import to_summary
from app.services.mail_quota import MAIL_QUOTA_KEY, admin_mail_quota
from app.services.mailer import EmailSender, get_email_sender
from app.services.reference import team_detail_lookup
from app.services.review_policy import DECIDE_WITHIN
from app.services.reviews import hold_label, is_public

router = APIRouter(prefix="/admin", tags=["admin"])
Db = Annotated[Session, Depends(get_db)]
Sender = Annotated[EmailSender, Depends(get_email_sender)]
RowId = Annotated[int, Path(gt=0, le=9_223_372_036_854_775_807)]

PAGE = 20
NOT_CONFIRMED = "관리자 확인이 필요합니다. 인증번호를 다시 입력해 주세요."
CHANGED = "그 사이 내용이 바뀌었습니다. 새 내용을 확인한 뒤 다시 처리해 주세요."
GONE = "이미 삭제된 평가입니다."
NOTICE_CHANGED = "이미 처리된 메일입니다. 목록을 새로 불러와 주세요."
TOO_MANY = "인증번호를 너무 자주 요청했습니다. 잠시 후 다시 시도해 주세요."

code_verify_limit = RateLimit("admin-code-verify", [Limit(20, 10 * 60)])


def admin_account(request: Request, user: MaybeMember, db: Db) -> User:
    """The operator account in a live login session, before or after the code."""
    now = utcnow()
    account = admin_access.require_account(user, now)
    admin_access.require_live_session(db, account, session_family(request), now)
    return account


AdminAccount = Annotated[User, Depends(admin_account)]


def confirmed_admin(request: Request, user: AdminAccount, db: Db) -> User:
    if admin_access.confirmed_until(db, user, session_family(request), utcnow()) is None:
        raise ApiError(403, "ADMIN_CONFIRMATION_REQUIRED", NOT_CONFIRMED)
    return user


Admin = Annotated[User, Depends(confirmed_admin)]


@router.get("/session")
def read_session(request: Request, user: AdminAccount, db: Db) -> AdminSessionResponse:
    until = admin_access.confirmed_until(db, user, session_family(request), utcnow())
    return AdminSessionResponse(data=AdminSession(confirmed_until=until))


@router.post("/session/code")
def send_code(user: AdminAccount, db: Db, sender: Sender) -> DataResponse[EmailCodeSent]:
    """Mail a six-digit code to the operator account's own address (ten minutes)."""
    wait, slot = admin_mail_quota.reserve(MAIL_QUOTA_KEY)
    if slot is None:
        raise ApiError(
            429,
            "RATE_LIMITED",
            TOO_MANY,
            headers={"Retry-After": retry_after_header(wait or 1)},
        )
    now = utcnow()
    try:
        expires_at = accounts.request_code(db, user.email, admin_access.PURPOSE, sender, now)
    except ApiError:  # the resend wait or a mail that was not sent
        admin_mail_quota.release(MAIL_QUOTA_KEY, slot)
        raise
    return DataResponse(data=EmailCodeSent(expires_at=expires_at, resend_at=now + RESEND_WAIT))


@router.post("/session/verify", dependencies=[Depends(code_verify_limit)])
def verify_code(
    payload: AdminCodeVerify, request: Request, user: AdminAccount, db: Db
) -> AdminSessionResponse:
    until = admin_access.confirm(db, user, session_family(request), payload.code.strip(), utcnow())
    return AdminSessionResponse(data=AdminSession(confirmed_until=until))


@router.get("/reviews")
def read_reviews(
    _: Admin, db: Db, limit: Annotated[int, Query(ge=1, le=500)] = PAGE
) -> AdminReviewsResponse:
    """Hidden reviews, the longest waiting first, and the notice mails that need a hand."""
    home, away = aliased(Team), aliased(Team)
    hidden = ~is_public()
    rows = db.execute(
        select(Review, User.nickname, Fixture, Competition, home, away)
        .join(User, User.id == Review.user_id)
        .join(Fixture, Fixture.id == Review.fixture_id)
        .join(Competition, Competition.id == Fixture.competition_id)
        .join(home, home.id == Fixture.home_team_id)
        .join(away, away.id == Fixture.away_team_id)
        .where(hidden)
        .order_by(Review.held_since, Review.id)
        .limit(limit)
    ).all()
    total = db.scalar(select(func.count()).select_from(Review).where(hidden))
    notices = db.execute(
        select(ReviewStrike, User.nickname)
        .join(User, User.id == ReviewStrike.user_id)
        .where(ReviewStrike.mail_state.in_(moderation.NEED_HAND), ReviewStrike.voided_at.is_(None))
        .order_by(ReviewStrike.confirmed_at, ReviewStrike.id)
    ).all()
    authors = {review.user_id for review, *_ in rows}
    violations: dict[uuid.UUID, int] = {
        user_id: count
        for user_id, count in db.execute(
            select(ReviewStrike.user_id, func.count())
            .where(ReviewStrike.user_id.in_(authors), ReviewStrike.voided_at.is_(None))
            .group_by(ReviewStrike.user_id)
        )
    }
    lookup = team_detail_lookup(db)
    return AdminReviewsResponse(
        data=AdminReviews(
            total=total or 0,
            reviews=[
                HeldReview(
                    id=review.id,
                    version=review.version,
                    author_nickname=nickname,
                    match=to_summary(fixture, competition, h, a, lookup),
                    body=review.body,
                    hold_reason=hold_label(review) or "",
                    held_since=review.held_since,
                    edited=review.updated_at > max(review.held_since, review.created_at),
                    violations=violations.get(review.user_id, 0),
                    decide_by=review.held_since + DECIDE_WITHIN,
                )
                for review, nickname, fixture, competition, h, a in rows
            ],
            notices=[
                NoticeProblem(
                    id=strike.id,
                    author_nickname=nickname,
                    step=strike.step,
                    state=strike.mail_state,  # type: ignore[arg-type]
                    removals=[
                        NoticeItem(match=match, reason=reason)
                        for match, reason in review_mail.removal_lines(db, strike.id)
                    ],
                    confirmed_at=strike.confirmed_at,
                    last_attempt_at=strike.mail_last_attempt_at,
                    facts=strike.mail_facts,
                )
                for strike, nickname in notices
            ],
        )
    )


def _refused(exc: moderation.ModerationError, changed: str = CHANGED) -> ApiError:
    if isinstance(exc, moderation.ReviewGone):
        return ApiError(404, "REVIEW_GONE", GONE)
    return ApiError(409, "REVIEW_CHANGED", changed)


def _outcome(
    outcome: moderation.Outcome, nickname: str, notice: str | None = None
) -> RemovalOutcomeResponse:
    return RemovalOutcomeResponse(
        data=RemovalOutcome(
            step=outcome.step,
            joined=outcome.joined,
            uncounted=outcome.uncounted,
            restricted_until=outcome.restricted_until,
            closing=outcome.closing,
            by_hand=outcome.by_hand,
            author_nickname=nickname,
            notice=notice,
        )
    )


@router.post("/reviews/{review_id}/release", status_code=status.HTTP_204_NO_CONTENT)
def release_review(review_id: RowId, payload: ReleaseRequest, _: Admin, db: Db) -> None:
    try:
        moderation.release_review(db, review_id, payload.version)
    except moderation.ModerationError as exc:
        raise _refused(exc) from None


@router.get("/reviews/{review_id}/removal")
def preview_removal(review_id: RowId, _: Admin, db: Db) -> RemovalOutcomeResponse:
    """What deleting this review would do now: shown before the operator confirms."""
    try:
        return _outcome(*moderation.preview_removal(db, review_id, utcnow()))
    except moderation.ModerationError as exc:
        raise _refused(exc) from None


@router.post("/reviews/{review_id}/removal")
def remove_review(
    review_id: RowId, payload: RemoveRequest, _: Admin, db: Db
) -> RemovalOutcomeResponse:
    """Delete, count and queue the notice in one transaction (terms 제8조·제9조)."""
    try:
        removed = moderation.remove_review(db, review_id, payload.reason, utcnow(), payload.version)
    except moderation.ModerationError as exc:
        raise _refused(exc) from None
    return _outcome(removed.outcome, removed.author_nickname, removed.notice)


@router.post("/notices/{notice_id}/{action}", status_code=status.HTTP_204_NO_CONTENT)
def settle_notice(
    notice_id: RowId,
    action: Literal["retry", "accepted"],
    payload: NoticeAnswer,
    _: Admin,
    db: Db,
) -> None:
    """Send a failed notice again, or record that an unclear one did go out or that the
    operator sent one by hand."""
    try:
        if action == "accepted":
            moderation.accept_notice(db, notice_id, payload.facts, utcnow())
        else:
            moderation.retry_notice(
                db, notice_id, payload.confirmed_missing, payload.facts, utcnow()
            )
    except moderation.ModerationError as exc:
        raise _refused(exc, NOTICE_CHANGED) from None
