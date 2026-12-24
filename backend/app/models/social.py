"""Kakao and Google sign-in: sign-ups not finished yet and Kakao's unlink notices (chat 02,
docs/social-login-plan.md). The finished link is `AuthIdentity` in `user.py`."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Identity,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class SocialSignup(Base):
    """A first sign-in that still needs a nickname and the confirmations (15 minutes). The
    browser holds the key, the table only its hash.

    Once it expired, only the provider's member number and the moments stay (`email` and
    `key_hash` empty) until Kakao has ended its link, for 7 days at most."""

    __tablename__ = "social_signups"
    __table_args__ = (
        CheckConstraint("provider IN ('kakao', 'google')", name="provider_allowed"),
        CheckConstraint("failed_attempts >= 0", name="failed_attempts_positive"),
        UniqueConstraint("key_hash", name="uq_social_signups_key_hash"),
        Index("ix_social_signups_provider_user", "provider", "provider_user_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    key_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    provider_user_id: Mapped[str] = mapped_column(Text, nullable=False)
    email: Mapped[str | None] = mapped_column(Text, nullable=True)
    # False = the address must be confirmed with a KickTab code first.
    email_trusted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    return_to: Mapped[str | None] = mapped_column(Text, nullable=True)
    code_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failed_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class KakaoUnlinkNotice(Base):
    """Kakao told us a member ended the link there. Stored first, worked on afterwards."""

    __tablename__ = "kakao_unlink_notices"
    __table_args__ = (
        CheckConstraint(
            "result IN ('still_linked', 'member_deleted', 'signup_deleted', 'nothing_found', "
            "'unknown_reason')",
            name="result_allowed",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    provider_user_id: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    app_id: Mapped[str] = mapped_column(Text, nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    result: Mapped[str | None] = mapped_column(Text, nullable=True)
