"""Signing in and up with Kakao or Google (chat 02, docs/social-login-plan.md).

A member is found by the provider's member number only, never by the email address, and the
address kept here is never replaced by a later one (D-1). A first sign-in creates nothing but
a 15-minute `social_signups` row; the account exists after `complete`.

Lock order: the provider account (`lock_social`), then the address, then rows.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.models.social import KakaoUnlinkNotice, SocialSignup
from app.models.user import AuthIdentity, User
from app.notifications.discord import notify_social
from app.providers.social_login import (
    SocialProfile,
    SocialProviderError,
    kakao_linked,
    kakao_unlink,
)
from app.services import accounts
from app.services import auth_security as sec
from app.services.accounts import CODE_TTL, MAX_CODE_FAILURES, RESEND_WAIT, SessionTokens
from app.services.mailer import EmailSender, EmailSendError
from app.services.withdrawal import WITHDRAWAL_LIMIT, lock_social, retry_waiting

logger = logging.getLogger(__name__)

SIGNUP_TTL = timedelta(minutes=15)
CONSUMED_RETENTION = timedelta(days=1)
NOTICE_RETENTION = timedelta(days=30)

REFUSED = "이 방식으로 계속할 수 없습니다. 이전에 사용한 로그인 방법을 선택해 주세요."
EXPIRED = "가입 시간이 만료되었습니다. 로그인 화면에서 다시 시작해 주세요."

# Kakao `referrer_type`: the member's account or its link with KickTab is over.
LINK_ENDED = {
    "ACCOUNT_DELETE",
    "FORCED_ACCOUNT_DELETE",
    "UNLINK_FROM_ADMIN",
    "UNLINK_FROM_APPS",
}
SIGNUP_LEFT = "INCOMPLETE_SIGN_UP"


class SocialRefused(Exception):
    """Back to the login page; `reason` is the `?error=` value shown there."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def refused_error() -> ApiError:
    return ApiError(409, "SOCIAL_REFUSED", REFUSED)


def expired_error() -> ApiError:
    return ApiError(410, "SOCIAL_SIGNUP_EXPIRED", EXPIRED)


# --- callback ----------------------------------------------------------------------------


@dataclass(frozen=True)
class SignedIn:
    tokens: SessionTokens


@dataclass(frozen=True)
class SignupStarted:
    key: str


def enter(
    db: Session, profile: SocialProfile, return_to: str, now: datetime
) -> SignedIn | SignupStarted:
    """Sign the linked member in, or keep a first sign-in for the signup page."""
    lock_social(db, profile.provider, profile.provider_user_id)
    user_id = db.scalar(
        select(AuthIdentity.user_id).where(
            AuthIdentity.provider == profile.provider,
            AuthIdentity.provider_user_id == profile.provider_user_id,
        )
    )
    user = accounts._lock_user(db, user_id) if user_id is not None else None
    if user is not None:
        if user.withdrawal_started_at is not None:
            db.rollback()
            raise SocialRefused("withdrawing")
        if user.is_admin:
            db.rollback()
            raise SocialRefused("refused")
        tokens = accounts.start_session(db, user, now)
        db.commit()
        return SignedIn(tokens)

    email = profile.email
    if email is None or sec.email_error(email):
        _let_go(db, profile, now)
        raise SocialRefused("no_email")
    if accounts._user_by_email(db, email) is not None:
        _let_go(db, profile, now)
        raise SocialRefused("refused")
    key = sec.new_token()
    db.add(
        SocialSignup(
            key_hash=sec.token_hash(key),
            provider=profile.provider,
            provider_user_id=profile.provider_user_id,
            email=email,
            email_trusted=profile.email_trusted,
            return_to=return_to,
            expires_at=now + SIGNUP_TTL,
            created_at=now,
        )
    )
    db.commit()
    return SignupStarted(key)


def _let_go(db: Session, profile: SocialProfile, now: datetime) -> None:
    """A refused Kakao sign-in leaves no link behind. The member number is kept only when
    Kakao did not end the link, for the daily clean-up. Ends the transaction."""
    if profile.provider == "kakao" and not _end_link(db, profile.provider_user_id, now):
        db.add(
            SocialSignup(
                provider="kakao",
                provider_user_id=profile.provider_user_id,
                expires_at=now,
                created_at=now,
            )
        )
    db.commit()


def _end_link(db: Session, member: str, now: datetime) -> bool:
    """End Kakao's link unless someone needs it (D-9): a member, or a sign-up still open.
    The caller holds `lock_social`. False = Kakao did not end it."""
    linked = db.scalar(
        select(AuthIdentity.id).where(
            AuthIdentity.provider == "kakao", AuthIdentity.provider_user_id == member
        )
    )
    open_signup = db.scalar(
        select(SocialSignup.id)
        .where(
            SocialSignup.provider == "kakao",
            SocialSignup.provider_user_id == member,
            SocialSignup.key_hash.is_not(None),
            SocialSignup.consumed_at.is_(None),
            SocialSignup.expires_at > now,
        )
        .limit(1)
    )
    if linked is not None or open_signup is not None:
        return True
    try:
        kakao_unlink(member)
    except SocialProviderError:
        return False
    return True


# --- signup page -------------------------------------------------------------------------


def signup_id(key: str) -> str:
    """Names the sign-up a page was opened for, without giving its key away. The cookie is
    shared by all tabs, so a form sends this along and is refused once another tab has started
    a different sign-up."""
    return sec.token_hash(f"signup-id:{key}")


def pending(
    db: Session, key: str | None, clock: Callable[[], datetime], *, lock: bool = False
) -> SocialSignup:
    """The open sign-up this browser holds the key of. The time is read after any wait for the
    row, so a request that waited past the 15 minutes is too late."""
    if key:
        query = select(SocialSignup).where(SocialSignup.key_hash == sec.token_hash(key))
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        row = db.scalar(query)
        if row is not None and row.consumed_at is None and clock() < row.expires_at:
            return row
    db.rollback()
    raise expired_error()


def code_needed(row: SocialSignup) -> bool:
    return not row.email_trusted and row.verified_at is None


def _code_purpose(row: SocialSignup) -> str:
    # Bound to this one row: the code is worth nothing anywhere else.
    return f"social:{row.key_hash}"


def request_code(
    db: Session, key: str | None, sender: EmailSender, clock: Callable[[], datetime]
) -> tuple[datetime, datetime]:
    """Mail a code to the address of this sign-up. Returns when it was sent and its expiry."""
    row = pending(db, key, clock, lock=True)
    now = clock()
    assert row.email is not None
    if not code_needed(row):
        db.rollback()
        raise ApiError(409, "CONFLICT", "이메일 인증이 필요하지 않습니다.")
    if accounts._user_by_email(db, row.email) is not None:
        db.rollback()
        raise refused_error()
    if row.last_sent_at is not None and now < row.last_sent_at + RESEND_WAIT:
        wait = int((row.last_sent_at + RESEND_WAIT - now).total_seconds()) + 1
        db.rollback()
        raise ApiError(
            429,
            "RATE_LIMITED",
            "인증번호는 1분 뒤에 다시 받을 수 있습니다.",
            details={"retryAfter": wait},
            headers={"Retry-After": str(wait)},
        )
    code = sec.new_code()
    row.code_hash = sec.code_hash(row.email, _code_purpose(row), code)
    row.last_sent_at = now
    row.failed_attempts = 0
    db.flush()
    try:
        sender.send_code(row.email, "signup", code)
    except EmailSendError:
        db.rollback()
        raise ApiError(
            503,
            "UPSTREAM_UNAVAILABLE",
            "인증 메일을 보내지 못했습니다. 잠시 후 다시 시도해 주세요.",
        ) from None
    expires_at = min(now + CODE_TTL, row.expires_at)
    db.commit()
    return now, expires_at


def _check_code(db: Session, row: SocialSignup, code: str, now: datetime) -> None:
    """Marks the row as confirmed (not committed); a wrong code is counted and committed."""

    def refuse(status: int, error: str, message: str, field: str) -> ApiError:
        return ApiError(status, error, message, details={"fields": {"code": field}})

    if row.code_hash is None or row.last_sent_at is None or row.email is None:
        db.rollback()
        raise refuse(
            422,
            "VERIFICATION_INVALID",
            "인증번호를 다시 받아 주세요.",
            "유효한 인증번호가 없습니다.",
        )
    if row.failed_attempts >= MAX_CODE_FAILURES:
        db.rollback()
        raise accounts._locked()
    if now >= row.last_sent_at + CODE_TTL:
        db.rollback()
        raise refuse(
            410,
            "VERIFICATION_EXPIRED",
            "인증번호가 만료되었습니다. 인증번호를 다시 받아 주세요.",
            "만료된 인증번호입니다.",
        )
    if not sec.codes_match(row.code_hash, row.email, _code_purpose(row), code):
        row.failed_attempts += 1
        left = MAX_CODE_FAILURES - row.failed_attempts
        db.commit()
        if left <= 0:
            raise accounts._locked()
        raise refuse(
            422,
            "VERIFICATION_INVALID",
            f"인증번호가 일치하지 않습니다. {left}회 더 입력할 수 있습니다.",
            "인증번호가 일치하지 않습니다.",
        )
    row.verified_at = now
    row.code_hash = None


def complete(
    db: Session,
    key: str | None,
    nickname: str,
    agreements: dict[str, bool | None],
    code: str | None,
    clock: Callable[[], datetime],
) -> tuple[User, SessionTokens]:
    """One account, its link, its confirmations and a session in one transaction."""
    row = pending(db, key, clock)
    needs_code = code_needed(row)
    fields = accounts.agreement_fields(agreements)
    if error := sec.nickname_error(nickname):
        fields["nickname"] = error
    code = (code or "").strip()
    if needs_code and not (len(code) == 6 and code.isascii() and code.isdigit()):
        fields["code"] = "인증번호 6자리 숫자를 입력해 주세요."
    if fields:
        db.rollback()
        raise accounts._validation(fields)

    lock_social(db, row.provider, row.provider_user_id)
    accounts._lock(db, f"signup:{row.email}")
    row = pending(db, key, clock, lock=True)  # read again: another request may have used it
    now = clock()
    assert row.email is not None
    if code_needed(row):
        _check_code(db, row, code, now)
    if accounts._user_by_email(db, row.email) is not None:
        raise _taken(db, row, now)
    if accounts._nickname_taken(db, nickname):
        db.commit()  # keeps the confirmed address: only the nickname is asked again
        raise accounts._nickname_conflict()
    user = User(email=row.email, nickname=nickname, login_method=row.provider)
    try:
        with db.begin_nested():
            db.add(user)
            db.flush()
            db.add(
                AuthIdentity(
                    user_id=user.id,
                    provider=row.provider,
                    provider_user_id=row.provider_user_id,
                )
            )
            db.flush()
    except IntegrityError as exc:
        diag = getattr(exc.orig, "diag", None)
        if getattr(diag, "constraint_name", None) == "uq_users_nickname_lower":
            db.commit()
            raise accounts._nickname_conflict() from None
        raise _taken(db, row, now) from None
    accounts.record_agreements(db, user, now)
    row.consumed_at = now
    tokens = accounts.start_session(db, user, now)
    db.commit()
    return user, tokens


def _taken(db: Session, row: SocialSignup, now: datetime) -> ApiError:
    """The address or the provider account got its member meanwhile: this sign-up is over."""
    profile = SocialProfile(row.provider, row.provider_user_id, None, False)  # type: ignore[arg-type]
    db.delete(row)
    db.flush()
    _let_go(db, profile, now)
    return refused_error()


# --- Kakao's notices ---------------------------------------------------------------------


def store_notice(db: Session, member: str, reason: str, app_id: str, now: datetime) -> int:
    notice = KakaoUnlinkNotice(
        provider_user_id=member, reason=reason, app_id=app_id, received_at=now
    )
    db.add(notice)
    db.commit()
    return notice.id


def process_notice(db: Session, notice_id: int, now: datetime) -> bool:
    """Work on one stored notice. False = Kakao could not be asked, so it stays for the daily
    clean-up. A notice may be late: the link is looked up first, so an account that was made
    after it is never deleted (D-7)."""
    member = db.scalar(
        select(KakaoUnlinkNotice.provider_user_id).where(KakaoUnlinkNotice.id == notice_id)
    )
    if member is None:
        db.rollback()
        return True
    lock_social(db, "kakao", member)
    notice = db.scalar(
        select(KakaoUnlinkNotice)
        .where(KakaoUnlinkNotice.id == notice_id)
        .execution_options(populate_existing=True)
    )
    if notice is None or notice.processed_at is not None:
        db.rollback()
        return True
    known = notice.reason in LINK_ENDED or notice.reason == SIGNUP_LEFT
    linked = False
    if known:
        try:
            linked = kakao_linked(member)
        except SocialProviderError:
            db.rollback()
            return False
    notice.processed_at = now
    if not known or linked:
        notice.result = "still_linked" if linked else "unknown_reason"
        db.commit()
        return True
    removed = db.execute(
        delete(SocialSignup).where(
            SocialSignup.provider == "kakao",
            SocialSignup.provider_user_id == member,
            SocialSignup.consumed_at.is_(None),
            SocialSignup.created_at < notice.received_at,
        )
    ).rowcount
    notice.result = "signup_deleted" if removed else "nothing_found"
    if notice.reason in LINK_ENDED:
        user = db.scalar(
            select(User)
            .join(AuthIdentity, AuthIdentity.user_id == User.id)
            .where(AuthIdentity.provider == "kakao", AuthIdentity.provider_user_id == member)
        )
        if user is not None:
            notice.result = "member_deleted"
            accounts.delete_account(db, user)  # commits; Kakao's link is gone already
            return True
    db.commit()
    return True


# --- daily clean-up ----------------------------------------------------------------------


@dataclass(frozen=True)
class SocialCleanup:
    signups: int
    links_waiting: int
    withdrawn: int
    withdrawals_waiting: int
    notices_waiting: int


def clean_up(db: Session, now: datetime) -> SocialCleanup:
    """03:30 KST. Sign-up details go first, whatever Kakao answers afterwards."""
    signups = db.execute(
        delete(SocialSignup).where(
            or_(
                SocialSignup.consumed_at < now - CONSUMED_RETENTION,
                (SocialSignup.provider == "google")
                & SocialSignup.consumed_at.is_(None)
                & (SocialSignup.expires_at <= now),
            )
        )
    ).rowcount
    expired = (
        SocialSignup.provider == "kakao",
        SocialSignup.consumed_at.is_(None),
        SocialSignup.expires_at <= now,
    )
    db.execute(
        update(SocialSignup)
        .where(*expired, SocialSignup.key_hash.is_not(None))
        .values(
            key_hash=None,
            email=None,
            return_to=None,
            code_hash=None,
            last_sent_at=None,
            verified_at=None,
        )
    )
    members = db.scalars(select(SocialSignup.provider_user_id).where(*expired).distinct()).all()
    db.commit()
    failed = given_up = 0
    for member in members:
        lock_social(db, "kakao", member)
        mine = (*expired, SocialSignup.provider_user_id == member)
        if _end_link(db, member, now):
            signups += db.execute(delete(SocialSignup).where(*mine)).rowcount
        else:
            # The member number goes at the first run after 7 days (privacy policy).
            old = delete(SocialSignup).where(
                *mine, SocialSignup.created_at < now - WITHDRAWAL_LIMIT
            )
            given_up += db.execute(old).rowcount
            failed += 1
        db.commit()

    withdrawn, withdrawals_waiting = retry_waiting(db, now)

    notices = db.scalars(
        select(KakaoUnlinkNotice.id)
        .where(KakaoUnlinkNotice.processed_at.is_(None))
        .order_by(KakaoUnlinkNotice.id)
    ).all()
    db.commit()
    notices_waiting = sum(not process_notice(db, notice_id, now) for notice_id in notices)
    db.execute(
        delete(KakaoUnlinkNotice).where(
            KakaoUnlinkNotice.processed_at.is_not(None),
            KakaoUnlinkNotice.received_at < now - NOTICE_RETENTION,
        )
    )
    db.commit()
    if failed or notices_waiting:
        notify_social(
            f"카카오에 다시 요청할 일이 남았습니다: 끝나지 않은 가입의 연결 해제 {failed}건"
            f"(7일이 지나 기록을 지운 것 {given_up}건), 연결 해제 알림 처리 {notices_waiting}건. "
            "내일 03:30에 다시 시도합니다.",
            now,
        )
    return SocialCleanup(signups, failed, withdrawn, withdrawals_waiting, notices_waiting)
