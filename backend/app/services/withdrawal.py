"""Leaving KickTab (P-03) when a Kakao link has to be ended first (social-login-plan D-4).

An email or Google account is deleted at once. A Kakao account goes in two committed steps:
1. under the account lock: `withdrawal_started_at`, every session ended. From here on the
   member cannot sign in, whatever happens next;
2. Kakao ends the link (or says there is none), then the account is deleted.
When Kakao does not do its part, the account stays in step 1 and the daily clean-up tries
again. Everything done for one Kakao member number runs under one lock (`lock_social`), taken
before the account row.
"""

import logging
import uuid
from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.user import AuthIdentity, User
from app.notifications.discord import notify_social
from app.providers.social_login import SocialProviderError, kakao_unlink
from app.services import accounts

logger = logging.getLogger(__name__)

# Told to the member and written in the privacy policy; after it the operator steps in.
WITHDRAWAL_LIMIT = timedelta(days=7)


def lock_social(db: Session, provider: str, provider_user_id: str) -> None:
    """One at a time per provider account, until the transaction ends."""
    accounts._lock(db, f"social:{provider}:{provider_user_id}")


def withdraw(
    db: Session, user: User, now: datetime, by: Literal["member", "operator"] = "member"
) -> bool:
    """Returns True when the account is gone, False while Kakao still has to end the link."""
    locked = accounts._lock_user(db, user.id)
    if locked is None:
        db.rollback()
        return True
    if locked.login_method != "kakao":
        accounts.delete_account(db, locked)
        return True
    if locked.withdrawal_started_at is None:
        locked.withdrawal_started_at = now
        locked.withdrawal_state = {"by": by, "failures": 0}
        locked.token_version += 1
        accounts._revoke_all(db, locked.id, now)
    elif by == "operator":
        # The operator's conditions were met now: from here it is the operator's closing.
        locked.withdrawal_state = {**(locked.withdrawal_state or {}), "by": by}
    user_id = locked.id
    db.commit()
    return finish(db, user_id, now)


def finish(db: Session, user_id: uuid.UUID, now: datetime) -> bool:
    """Step 2 for one member in step 1. What allowed the withdrawal is not checked again."""
    member = db.scalar(
        select(AuthIdentity.provider_user_id).where(
            AuthIdentity.user_id == user_id, AuthIdentity.provider == "kakao"
        )
    )
    if member is not None:
        lock_social(db, "kakao", member)
        # Asked again under the lock: while this run waited, another one may have finished and
        # the same person may have joined again. That new link is not ours to end.
        ours = db.scalar(
            select(AuthIdentity.id)
            .join(User, User.id == AuthIdentity.user_id)
            .where(
                AuthIdentity.user_id == user_id,
                AuthIdentity.provider == "kakao",
                AuthIdentity.provider_user_id == member,
                User.withdrawal_started_at.is_not(None),
            )
        )
        if ours is None:
            gone = db.scalar(select(User.id).where(User.id == user_id)) is None
            db.rollback()
            return gone
        try:
            kakao_unlink(member)
        except SocialProviderError:
            return _failed(db, user_id, now)
    user = accounts._lock_user(db, user_id)
    if user is None or user.withdrawal_started_at is None:
        db.rollback()
        return user is None
    accounts.delete_account(db, user)
    return True


def _failed(db: Session, user_id: uuid.UUID, now: datetime) -> bool:
    user = accounts._lock_user(db, user_id)
    if user is None or user.withdrawal_started_at is None:
        db.rollback()
        return user is None
    state = dict(user.withdrawal_state or {})
    state["failures"] = int(state.get("failures", 0)) + 1
    first = state["failures"] == 1
    late = now >= user.withdrawal_started_at + WITHDRAWAL_LIMIT and not state.get("late")
    if late:
        state["late"] = True
    user.withdrawal_state = state
    db.commit()
    logger.warning("Kakao unlink for a withdrawal failed (attempt %d)", state["failures"])
    if late:
        notify_social(
            "카카오 연결 해제가 7일 안에 끝나지 않은 탈퇴가 있습니다. 카카오 콘솔에서 연결을 "
            "해제한 뒤 `python -m app.moderation withdrawals`로 확인하고 "
            "`finish-withdrawal`로 끝내 주세요.",
            now,
        )
    elif first:
        notify_social(
            "회원 탈퇴 중 카카오 연결 해제에 실패했습니다. 매일 03:30에 다시 시도합니다.", now
        )
    return False


def waiting(db: Session) -> list[User]:
    return list(
        db.scalars(
            select(User)
            .where(User.withdrawal_started_at.is_not(None))
            .order_by(User.withdrawal_started_at)
        )
    )


def retry_waiting(db: Session, now: datetime) -> tuple[int, int]:
    """Daily: (accounts deleted, accounts still waiting)."""
    ids = [user.id for user in waiting(db)]
    db.commit()
    done = sum(finish(db, user_id, now) for user_id in ids)
    return done, len(ids) - done


def finish_by_hand(db: Session, user: User) -> bool:
    """The operator ended the link in Kakao's console: delete without asking Kakao. Only for a
    withdrawal that has begun."""
    locked = accounts._lock_user(db, user.id)
    if locked is None or locked.withdrawal_started_at is None:
        db.rollback()
        return False
    accounts.delete_account(db, locked)
    return True
