"""Who may use the operator's page (user decision 2026-12-15).

The account must hold `is_admin` (set only by the server command) and, in this login session,
the operator must have entered a code mailed to the account's address: twelve hours, never
extended. Logging out, a password change or losing the right ends it at once, because the
session's refresh token must still be alive, also to ask for a code at all. Everyone else gets
the same 404 as for a page that does not exist.
"""

import uuid
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.models.moderation import AdminConfirmation
from app.models.user import RefreshToken, User
from app.services import accounts
from app.services.review_policy import admin_on

CONFIRMATION_TTL = timedelta(hours=12)
PURPOSE = "admin"


def not_found() -> ApiError:
    return ApiError(404, "NOT_FOUND", "요청한 정보를 찾을 수 없습니다.")


def require_account(user: User | None, now: datetime) -> User:
    if user is None or not user.is_admin or not admin_on(now):
        raise not_found()
    return user


def _live_session(db: Session, user: User, family: uuid.UUID | None, now: datetime) -> bool:
    if family is None:
        return False
    token = db.scalar(
        select(RefreshToken.id)
        .where(
            RefreshToken.user_id == user.id,
            RefreshToken.family_id == family,
            RefreshToken.revoked_at.is_(None),
            RefreshToken.expires_at > now,
        )
        .limit(1)
    )
    return token is not None


def require_live_session(db: Session, user: User, family: uuid.UUID | None, now: datetime) -> None:
    """The access token outlives its session by minutes, and one from before the session claim
    names none: 401 makes the browser refresh, which fails for an ended session."""
    if not _live_session(db, user, family, now):
        raise ApiError(401, "AUTH_EXPIRED", "로그인 세션이 만료되었습니다.")


def confirmed_until(
    db: Session, user: User, family: uuid.UUID | None, now: datetime
) -> datetime | None:
    if not _live_session(db, user, family, now):
        return None
    return db.scalar(
        select(AdminConfirmation.expires_at).where(
            AdminConfirmation.family_id == family,
            AdminConfirmation.user_id == user.id,
            AdminConfirmation.expires_at > now,
        )
    )


def confirm(
    db: Session, user: User, family: uuid.UUID | None, code: str, now: datetime
) -> datetime:
    require_live_session(db, user, family, now)
    accounts.verify_code(db, user.email, PURPOSE, code, now)  # one use: it cannot verify again
    locked = accounts._lock_user(db, user.id)
    require_account(locked, now)
    if not _live_session(db, user, family, now):
        db.rollback()
        raise not_found()
    until = now + CONFIRMATION_TTL
    statement = insert(AdminConfirmation).values(
        family_id=family, user_id=user.id, confirmed_at=now, expires_at=until
    )
    db.execute(
        statement.on_conflict_do_update(
            index_elements=["family_id"], set_={"confirmed_at": now, "expires_at": until}
        )
    )
    db.commit()
    return until
