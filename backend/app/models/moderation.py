"""Review moderation (terms 제8조·제9조, user decision 2026-12-15): what the operator removed,
the confirmed violations with their notice mail, the action history and the operator's extra
sign-in check. Never a review's text or the phrase that was found.

Deleting a member removes all of it (P-03).
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    SmallInteger,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

# Terms 제8조 제2항, in its order.
REMOVAL_REASONS = ("abuse", "obscene", "spam", "personal_data", "illegal", "off_topic")
# 'manual': the member already got four automatic mails, so the operator writes this one.
MAIL_STATES = ("waiting", "sending", "accepted", "failed", "unknown", "manual", "cancelled")
MAIL_EVENTS = ("delivered", "bounced")
LOG_ACTIONS = ("held", "released", "passed_on_edit", "removed", "withdrawn", "overturned", "told")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class ReviewStrike(Base):
    """One confirmed violation (terms 제9조 제3항): its step, its restriction and the one
    notice mail of that step. Removals within ten minutes of the first share it."""

    __tablename__ = "review_strikes"
    __table_args__ = (
        CheckConstraint("step BETWEEN 1 AND 4", name="step_range"),
        CheckConstraint(_in("mail_state", MAIL_STATES), name="mail_state_allowed"),
        CheckConstraint(_in("mail_event", MAIL_EVENTS), name="mail_event_allowed"),
        # One mail at the provider announces one violation.
        UniqueConstraint("mail_ref", name="uq_review_strikes_mail_ref"),
        # One live strike per member and step, so one notice mail per step.
        Index(
            "uq_review_strikes_user_step",
            "user_id",
            "step",
            unique=True,
            postgresql_where=text("voided_at IS NULL"),
        ),
        Index("ix_review_strikes_mail_state", "mail_state", "mail_next_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    step: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Steps 2 and 3. Step 4 restricts until the account is closed (no end).
    restricted_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Every removal of this strike was overturned on appeal: it no longer counts.
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The operator is looking at an explanation: the account is not closed meanwhile.
    appeal_open: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))

    mail_state: Mapped[str] = mapped_column(Text, nullable=False, server_default="waiting")
    # Sent as Resend-Idempotency-Key: a random value, nothing about the member.
    mail_key: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, default=uuid.uuid4)
    # The exact message, fixed before the first attempt so a retry sends the same bytes.
    # Emptied once the mail is accepted or cancelled.
    mail_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    mail_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    mail_next_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    mail_first_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    mail_last_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # An attempt ended without a clear answer, so the mail may already have gone out.
    mail_uncertain: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    mail_accepted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # The latest thing the provider shows for this mail (reached the member's mail server or
    # came back), when, and the mail's id there. The id never changes once it is written down.
    mail_event: Mapped[str | None] = mapped_column(Text, nullable=True)
    mail_event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    mail_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The facts changed (an accepted appeal) after this mail was fixed: one that is out needs
    # a correction by the operator, one that is not is written again.
    mail_outdated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    # Goes up each time the facts change or the mail is written anew with another key: a
    # correction and the operator's answers about the mail name the state they are about.
    mail_facts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    # Which of them the text was read with that the operator sends by hand (`notice-text`),
    # and when it was first read with them: a hand-sent notice cannot have arrived earlier.
    mail_given: Mapped[int | None] = mapped_column(Integer, nullable=True)
    mail_given_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Which of them the mail that left was written from.
    mail_told: Mapped[int | None] = mapped_column(Integer, nullable=True)

    @property
    def mail_delivered_at(self) -> datetime | None:
        """When the member got this notice. None once its facts changed: the one that arrived
        announced something else, also after it was corrected."""
        current = self.mail_event == "delivered" and self.mail_told == self.mail_facts
        return self.mail_event_at if current else None


class ReviewMailSend(Base):
    """One row per notice mail handed to the provider, for the daily limit: its random key and
    when. Nothing about the member, so it outlives a withdrawal; gone after two days."""

    __tablename__ = "review_mail_sends"

    key: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)


class ClosingNotice(Base):
    """A notice of closing an account (terms 제9조 제3항) that the operator sent by hand: for one
    serious violation without counted steps, or the announcement of the fourth step."""

    __tablename__ = "closing_notices"
    __table_args__ = (CheckConstraint(_in("reason", REMOVAL_REASONS), name="reason_allowed"),)

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    # When it reached the member, how that is known, and the mail it can be checked in.
    arrived_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    proof: Mapped[str] = mapped_column(Text, nullable=False)
    mail_ref: Mapped[str] = mapped_column(Text, nullable=False)
    # The fourth step it announces: it falls with it. NULL = a separate serious violation.
    strike_id: Mapped[int | None] = mapped_column(
        ForeignKey("review_strikes.id", ondelete="CASCADE"), nullable=True, index=True
    )
    appeal_open: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))


class ClosingMailRef(Base):
    """A mail that was written down as a closing notice. It counts once: after its notice fell
    or was cancelled, closing the account takes a new mail. Kept until the member leaves."""

    __tablename__ = "closing_mail_refs"

    mail_ref: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )


class ReviewRemoval(Base):
    """A review the operator deleted: the match, the reason and when. Shown to its author on
    my page; kept for good only while it is part of a strike (retention.py)."""

    __tablename__ = "review_removals"
    __table_args__ = (
        CheckConstraint(_in("reason", REMOVAL_REASONS), name="reason_allowed"),
        Index("ix_review_removals_user", "user_id", "removed_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    fixture_id: Mapped[int] = mapped_column(
        ForeignKey("fixtures.id", ondelete="CASCADE"), nullable=False
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    removed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # NULL = deleted without adding to the count.
    strike_id: Mapped[int | None] = mapped_column(
        ForeignKey("review_strikes.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # Deleted after someone's rights request: the match says so, without the text (제8조 제8항).
    by_request: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    overturned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ReviewModerationLog(Base):
    """What happened to a hidden or removed review: ground, action, moment. One year. 'withdrawn'
    = its author deleted it while it was hidden for a rights request. 'told' =
    the operator told the requester or the author (its ground) about a rights request."""

    __tablename__ = "review_moderation_log"
    __table_args__ = (
        CheckConstraint(
            _in("action", LOG_ACTIONS),
            name="action_allowed",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    review_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    ground: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 'told': the row of the measure (hidden, shown again, deleted) they were told of.
    measure_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )


class AdminConfirmation(Base):
    """The operator entered the mailed code in this login session (refresh-token family).
    Twelve hours, never extended; useless once the session itself has ended."""

    __tablename__ = "admin_confirmations"

    family_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
