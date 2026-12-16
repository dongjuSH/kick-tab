"""Operator moderation (terms 제8조·제9조, user decision 2026-12-15).

The operator reads a review and releases or deletes it, on the admin page or with
`python -m app.moderation`. Deleting, the count (`review_strikes`), the restriction and the
waiting notice mail are saved in one transaction; `review_mail.py` sends the mail.

What counts (one step at most, four in all: warning, 7 days, 30 days, closing):
- only a text saved on or after the day the terms took effect;
- removals within ten minutes of the first one are one violation and one mail;
- a text saved before the member's last notice was accepted by the mail server adds nothing
  (nobody collects steps for what they wrote before they were told);
- the operator's own reviews never count, nor those of a member the changed terms do not
  apply to (`users.review_terms`).

Every function locks the member's row first, then the strike or the review.
"""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from app.models.fixture import Fixture
from app.models.moderation import (
    REMOVAL_REASONS,
    AdminConfirmation,
    ClosingMailRef,
    ClosingNotice,
    ReviewModerationLog,
    ReviewRemoval,
    ReviewStrike,
)
from app.models.reference import Competition, Team
from app.models.review import Review
from app.models.user import User
from app.schemas.admin import Uncounted
from app.schemas.match_detail import ReviewRemovalItem
from app.services import accounts, review_mail
from app.services.auth_security import normalize_email
from app.services.fixtures import to_summary
from app.services.reference import team_detail_lookup
from app.services.review_policy import DECIDE_WITHIN, admin_on, rules_start
from app.services.reviews import (
    current_hold,
    end_rights_hold,
    lock_review,
    log_moderation,
    unhide,
)

RESTRICTION_DAYS = (7, 30)
STEP_DAYS = {2: 7, 3: 30}
LAST_STEP = review_mail.LAST_STEP
GROUP_WINDOW = timedelta(minutes=10)
# My page: a notice nobody opened stays a year, an opened one 30 days.
UNSEEN_SHOWN = timedelta(days=365)
SEEN_SHOWN = timedelta(days=30)
TERMS_STATES = ("applied", "old", "refused")
# How the operator knows that a notice sent by hand reached the member.
PROOFS = ("reply", "delivery-record")
# Notices that wait for the operator (`ReviewStrike.mail_state`).
NEED_HAND = ("failed", "unknown", "manual")


class ModerationError(Exception):
    """The target does not exist or the request is not allowed."""


class ReviewGone(ModerationError):
    """The review no longer exists."""


class ReviewChanged(ModerationError):
    """What is on the operator's screen is not the current state."""


# --- counting ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Outcome:
    """What deleting does, or did: the step it reaches or joins, or why it does not count."""

    step: int | None
    joined: bool
    uncounted: Uncounted | None
    restricted_until: datetime | None
    closing: bool
    # The notice is the operator's to write: the member already got every automatic one.
    by_hand: bool = False


def live_strikes(db: Session, user_id: uuid.UUID) -> Sequence[ReviewStrike]:
    return db.scalars(
        select(ReviewStrike)
        .where(ReviewStrike.user_id == user_id, ReviewStrike.voided_at.is_(None))
        .order_by(ReviewStrike.step)
        .execution_options(populate_existing=True)
    ).all()


def _outcome(
    user: User, review: Review, strikes: Sequence[ReviewStrike], now: datetime
) -> tuple[Outcome, ReviewStrike | None]:
    """The outcome and, when this removal joins a group, its strike."""

    def uncounted(why: Uncounted) -> tuple[Outcome, None]:
        return Outcome(None, False, why, None, False), None

    start = rules_start()
    if not admin_on(now) or start is None:
        return uncounted("not_started")
    if user.is_admin:
        return uncounted("own")
    if user.review_terms != "applied":
        return uncounted("terms")
    if review.updated_at < start:
        return uncounted("before_start")
    step, by_hand = 1, user.review_mail_count >= review_mail.MAX_MAILS
    if strikes:
        last = strikes[-1]
        unsent = last.mail_state == "waiting" and last.mail_attempts == 0
        if unsent and now < last.confirmed_at + GROUP_WINDOW:
            closing = last.step == LAST_STEP
            joined = Outcome(last.step, True, None, last.restricted_until, closing, by_hand)
            return joined, last
        if last.mail_accepted_at is None:
            return uncounted("notice_pending")
        if review.updated_at < last.mail_accepted_at:
            return uncounted("before_notice")
        if last.step == LAST_STEP:
            return uncounted("final")
        step = last.step + 1
    until = now + timedelta(days=STEP_DAYS[step]) if step in STEP_DAYS else None
    return Outcome(step, False, None, until, step == LAST_STEP, by_hand), None


def _apply_restriction(db: Session, user: User) -> None:
    """What the valid violations, a restriction set by hand and a closing notice ask for
    together: the latest end counts."""
    strikes = live_strikes(db, user.id)
    ends = [s.restricted_until for s in strikes] + [user.review_manual_until]
    user.review_restricted_until = max((e for e in ends if e is not None), default=None)
    user.review_closing = any(s.step == LAST_STEP for s in strikes) or (
        db.get(ClosingNotice, user.id) is not None
    )


# --- reviews -----------------------------------------------------------------------------


def _lock_with_author(db: Session, review_id: int, version: int | None) -> tuple[User, Review]:
    author_id = db.scalar(select(Review.user_id).where(Review.id == review_id))
    user = accounts._lock_user(db, author_id) if author_id is not None else None
    review = lock_review(db, review_id) if user is not None else None
    if user is None or review is None:
        db.rollback()
        raise ReviewGone("No review with this id")
    if version is not None and review.version != version:
        db.rollback()
        raise ReviewChanged("The review changed; read it again")
    return user, review


def release_review(db: Session, review_id: int, version: int | None = None) -> None:
    """Show a hidden review again (its text, dates and reactions are unchanged)."""
    _, review = _lock_with_author(db, review_id, version)
    if end_rights_hold(db, review, datetime.now(UTC)) == "shown":
        db.commit()  # its request had ended by itself: that is what is written down
        return
    if review.visibility != "hidden":
        db.rollback()
        raise ReviewChanged("This review is not hidden")
    log_moderation(db, review, "released", review.hold_reason)
    unhide(review)
    review.version += 1
    db.commit()


def hide_review(db: Session, review_id: int, now: datetime) -> None:
    """Someone says the review violates their rights and that cannot be judged at once (terms
    제8조 제8항): hidden until the operator decides, thirty days at most (`end_rights_holds`).
    A reason the review was already hidden for waits beside it."""
    _, review = _lock_with_author(db, review_id, None)
    end_rights_hold(db, review, now)
    if review.hold_reason == "rights":
        db.rollback()
        raise ModerationError("This review is already hidden for a request")
    review.hold_next = review.hold_reason
    review.visibility, review.hold_reason = "hidden", "rights"
    review.held_since, review.hold_alerted_at = now, None
    review.version += 1
    log_moderation(db, review, "held", "rights")
    db.commit()


def end_rights_holds(db: Session, now: datetime) -> tuple[int, int]:
    """Write down which holds for a rights request are over (정보통신망법 제44조의2 제4항),
    whatever the switches say: the review is shown again, unless an ordinary reason to look at
    it is left. Readers see it from that moment without this job (`reviews.is_public`). Nothing
    is deleted here. Returns (shown, still hidden)."""
    over = (
        Review.visibility == "hidden",
        Review.hold_reason == "rights",
        Review.held_since <= now - DECIDE_WITHIN,
    )
    ended = []
    for review_id in db.scalars(select(Review.id).where(*over)).all():
        try:
            _, review = _lock_with_author(db, review_id, None)
        except ReviewGone:
            continue
        # Looked at again under the lock: it may be hidden for a new request by now.
        ended.append(end_rights_hold(db, review, now))
        db.commit()
    return ended.count("shown"), ended.count("kept")


TOLD = ("requester", "author")


@dataclass(frozen=True)
class RightsMeasure:
    """Something done about a rights request that people have to hear of."""

    id: int
    review_id: int
    action: str
    at: datetime
    untold: tuple[str, ...]


_ENDED = {
    "released": "shown again",
    "removed": "deleted",
    "withdrawn": "deleted by its author",
    "held": "kept for an ordinary check",
}


def rights_to_tell(db: Session) -> list[RightsMeasure]:
    """Every measure about a rights request with someone who was not told of it yet
    (정보통신망법 제44조의2 제2항). One told of the hiding still has to hear of its end."""
    log = ReviewModerationLog
    asked = select(log.review_id).where(log.action == "held", log.ground == "rights")
    rows = db.scalars(select(log).where(log.review_id.in_(asked)).order_by(log.id)).all()
    told = {(row.measure_id, row.ground) for row in rows if row.action == "told"}
    hidden: set[int] = set()
    found = []
    for row in rows:
        assert row.review_id is not None
        if row.action == "held" and row.ground == "rights":
            hidden.add(row.review_id)
            action = "hidden"
        elif row.action in _ENDED and row.review_id in hidden:
            hidden.discard(row.review_id)
            action = _ENDED[row.action]
        else:
            continue
        # An author who deleted it knows.
        people = TOLD[:1] if row.action == "withdrawn" else TOLD
        untold = tuple(who for who in people if (row.id, who) not in told)
        if untold:
            found.append(RightsMeasure(row.id, row.review_id, action, row.at, untold))
    return found


def mark_told(db: Session, measure_id: int, who: str, now: datetime) -> None:
    """The operator told the requester or the author about this measure."""
    if not any(m.id == measure_id and who in m.untold for m in rights_to_tell(db)):
        raise ModerationError("Nothing to tell this person about this measure; see `rights`")
    measure = db.get(ReviewModerationLog, measure_id)
    assert measure is not None
    db.add(
        ReviewModerationLog(
            user_id=measure.user_id,
            review_id=measure.review_id,
            action="told",
            ground=who,
            measure_id=measure_id,
            at=now,
        )
    )
    db.commit()


def preview_removal(db: Session, review_id: int, now: datetime) -> tuple[Outcome, str]:
    """What deleting would do, and the author's nickname."""
    review = db.get(Review, review_id)
    user = db.get(User, review.user_id) if review is not None else None
    if review is None or user is None:
        raise ReviewGone("No review with this id")
    return _outcome(user, review, live_strikes(db, user.id), now)[0], user.nickname


@dataclass(frozen=True)
class RemovedReview:
    removal_id: int
    fixture_id: int
    author_email: str
    author_nickname: str
    outcome: Outcome
    notice: str | None


def remove_review(
    db: Session, review_id: int, reason: str, now: datetime, version: int | None = None
) -> RemovedReview:
    """Delete a review that breaks terms 제8조 제2항 (its reactions go with it). Its text is
    not kept anywhere."""
    if reason not in REMOVAL_REASONS:
        raise ModerationError(f"Reason must be one of {REMOVAL_REASONS}")
    user, review = _lock_with_author(db, review_id, version)
    # A request that is over ends first: this deletion is then not a measure about it.
    end_rights_hold(db, review, now)
    db.flush()  # the two log rows in this order
    strikes = live_strikes(db, user.id)
    outcome, strike = _outcome(user, review, strikes, now)
    if outcome.step is not None and strike is None:
        strike = ReviewStrike(
            user_id=user.id,
            step=outcome.step,
            confirmed_at=now,
            restricted_until=outcome.restricted_until,
            mail_key=uuid.uuid4(),
            mail_next_at=now + GROUP_WINDOW,
        )
        db.add(strike)
        db.flush()
        _apply_restriction(db, user)
    removal = ReviewRemoval(
        user_id=user.id,
        fixture_id=review.fixture_id,
        reason=reason,
        removed_at=now,
        strike_id=strike.id if strike is not None else None,
        by_request=current_hold(review, now) == "rights",
    )
    db.add(removal)
    log_moderation(db, review, "removed", reason)
    db.delete(review)
    db.flush()
    notice = None
    if strike is not None:
        items = review_mail.removal_lines(db, strike.id)
        rows = review_mail.notice_rows(
            strike.step, items, strike.confirmed_at, strike.restricted_until, now
        )
        notice = review_mail.notice_text(strike.step, rows)
    removed = RemovedReview(
        removal.id, removal.fixture_id, user.email, user.nickname, outcome, notice
    )
    db.commit()
    return removed


# --- appeals -----------------------------------------------------------------------------


def overturn_removal(db: Session, removal_id: int, now: datetime) -> Sequence[ReviewStrike]:
    """An accepted appeal. When nothing valid is left in the violation it stops counting,
    later violations move one step down, and the restriction follows. The review itself
    cannot be restored (its text was not kept). Returns the violations that remain. A mail
    that is out, or may be, and now says too much is marked for a correction."""
    found = db.get(ReviewRemoval, removal_id)
    user = accounts._lock_user(db, found.user_id) if found is not None else None
    if found is None or user is None:
        db.rollback()
        raise ModerationError("No removal with this id")
    db.refresh(found, with_for_update=True)
    if found.overturned_at is not None:
        db.rollback()
        raise ModerationError("This removal was already overturned")
    found.overturned_at = now
    db.add(ReviewModerationLog(user_id=user.id, action="overturned", ground=found.reason))
    db.flush()
    strike = next((s for s in live_strikes(db, user.id) if s.id == found.strike_id), None)
    if strike is not None:
        db.refresh(strike, with_for_update=True)
        valid = db.scalar(
            select(func.count())
            .select_from(ReviewRemoval)
            .where(ReviewRemoval.strike_id == strike.id, ReviewRemoval.overturned_at.is_(None))
        )
        if valid:
            _rebuild_mail(db, strike)
        else:
            _void(db, strike, now)
            db.flush()
            _renumber(db, live_strikes(db, user.id))
        db.flush()
        _apply_restriction(db, user)
    strikes = live_strikes(db, user.id)
    db.commit()
    return strikes


def needs_correction():
    """A mail that is out, or may be, with facts an accepted appeal has changed since."""
    return ReviewStrike.mail_outdated & ReviewStrike.mail_state.in_(
        ("accepted", "unknown", "cancelled")
    )


def to_correct(db: Session, user_id: uuid.UUID) -> Sequence[ReviewStrike]:
    return db.scalars(
        select(ReviewStrike)
        .where(ReviewStrike.user_id == user_id, needs_correction())
        .order_by(ReviewStrike.id)
    ).all()


def mark_corrected(db: Session, email: str, told: dict[int, int]) -> None:
    """The operator told the member the corrected facts of these notices (violation id and the
    `mail_facts` the answer was written from). Refused as a whole when one of them changed
    again since: that answer is out of date too."""
    user = _locked_member(db, email)
    waiting = {s.id: s for s in to_correct(db, user.id)}
    if not told or any(
        strike_id not in waiting or waiting[strike_id].mail_facts != facts
        for strike_id, facts in told.items()
    ):
        db.rollback()
        raise ModerationError("These facts changed or need no correction; read `history` again")
    for strike_id in told:
        waiting[strike_id].mail_outdated = False
    db.commit()


def _renumber(db: Session, strikes: Sequence[ReviewStrike]) -> None:
    for step, strike in enumerate(strikes, start=1):
        if strike.step == step:
            continue
        db.refresh(strike, with_for_update=True)
        strike.step = step
        days = STEP_DAYS.get(step)
        strike.restricted_until = strike.confirmed_at + timedelta(days=days) if days else None
        _rebuild_mail(db, strike)
        db.flush()  # one at a time: (member, step) is unique


def _drop_announcement(db: Session, strike: ReviewStrike) -> None:
    """A closing notice written down for this violation told facts that no longer hold: it
    closes nothing. One for a separate serious violation stays."""
    db.execute(delete(ClosingNotice).where(ClosingNotice.strike_id == strike.id))


def _void(db: Session, strike: ReviewStrike, now: datetime) -> None:
    """It counts no more. A mail that did not leave is stopped; one that did, or may have, by
    the operator's hand too, needs a correction."""
    _drop_announcement(db, strike)
    strike.voided_at = now
    strike.appeal_open = False
    by_hand = strike.mail_state in ("manual", "failed") and strike.mail_given is not None
    if by_hand or strike.mail_uncertain or strike.mail_state in ("accepted", "sending"):
        _outdate(strike)
    if strike.mail_state in ("waiting", "failed", "unknown", "manual"):
        strike.mail_state, strike.mail_message = "cancelled", None


def _outdate(strike: ReviewStrike) -> None:
    strike.mail_outdated = True
    strike.mail_facts += 1


def _rebuild_mail(db: Session, strike: ReviewStrike) -> None:
    """A notice that certainly never left is written again with the corrected facts. One that
    may have left is stopped, and one that is out stays as it is: both need a correction."""
    _drop_announcement(db, strike)
    if strike.mail_state in ("waiting", "failed", "manual") and not strike.mail_uncertain:
        review_mail.write_again(strike)
        return
    _outdate(strike)
    if strike.mail_state == "waiting":
        review_mail.give_up(strike)


def set_appeal(db: Session, email: str, open_: bool) -> None:
    """While an explanation is being looked at, the account is not closed, whichever notice
    announced it."""
    user = _locked_member(db, email)
    grounds = _closing_grounds(db, user)
    if not grounds:
        db.rollback()
        raise ModerationError("This member has no closing notice")
    for ground in grounds:
        ground.appeal_open = open_
    db.commit()


# --- notices -----------------------------------------------------------------------------


def _lock_notice(
    db: Session, strike_id: int, states: tuple[str, ...], facts: int
) -> tuple[User, ReviewStrike]:
    """`facts`: the `mail_facts` the operator's screen was drawn from."""
    locked = review_mail.lock_strike(db, strike_id)
    if (
        locked is None
        or locked[1].mail_state not in states
        or locked[1].voided_at is not None
        or locked[1].mail_facts != facts
    ):
        db.rollback()
        raise ReviewChanged("This notice is not waiting for the operator, or it changed")
    return locked


def retry_notice(
    db: Session, strike_id: int, confirmed_missing: bool, facts: int, now: datetime
) -> None:
    """Send a failed notice again. One without a clear answer needs the operator to have
    checked at the provider that it never arrived: it gets a new key."""
    user, strike = _lock_notice(db, strike_id, ("failed", "unknown"), facts)
    if strike.mail_state == "unknown" and not confirmed_missing:
        db.rollback()
        raise ReviewChanged("Check at the mail provider first")
    if strike.mail_uncertain:  # it never left after all
        user.review_mail_count -= 1
    review_mail.write_again(strike)
    strike.mail_state = "waiting"
    strike.mail_next_at = now
    db.commit()


def accept_notice(db: Session, strike_id: int, facts: int, now: datetime) -> None:
    """The operator saw at the provider that the notice was taken after all, or has just sent
    one that the member gets no automatic mail for. That one only counts as sent when its text
    was read (`notice-text`) with the facts of now: an older one said something else."""
    _, strike = _lock_notice(db, strike_id, ("unknown", "manual"), facts)
    if strike.mail_state == "manual" and strike.mail_given != facts:
        db.rollback()
        raise ReviewChanged("Send the text that `notice-text` shows now first")
    if strike.mail_state == "manual":
        strike.mail_told = facts
    review_mail.mark_accepted(strike, strike.mail_last_attempt_at or now)
    db.commit()


def confirm_delivery(
    db: Session, email: str, event: str, mail_id: str, at: datetime, now: datetime
) -> datetime | None:
    """What the provider shows for the closing notice: `delivered` or `bounced`, with that
    mail's id. The first id stays the one of this mail, and only a later event replaces an
    earlier one, so no other mail can undo a bounce. With a wrong id written down, the way on
    is a notice by hand. Returns the first moment the account may be closed, None after a
    bounce."""
    strike = _last_step(db, _locked_member(db, email))
    problem, ref, known = None, mail_id.lower(), strike.mail_event_at
    taken = select(ReviewStrike.id).where(
        ReviewStrike.mail_ref == ref, ReviewStrike.id != strike.id
    )
    if strike.mail_accepted_at is None or strike.mail_first_attempt_at is None:
        problem = "The closing notice has not been accepted by the mail server"
    # The provider's page shows whole minutes.
    elif not strike.mail_first_attempt_at.replace(second=0, microsecond=0) <= at <= now:
        problem = "The time is not between the sending of the closing notice and now"
    elif not re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", ref):
        problem = "The mail id is the one on the provider's page of this mail"
    elif strike.mail_ref not in (None, ref) or db.scalar(taken) is not None:
        problem = "Another mail id: this notice, or that mail, is already written down"
    elif event == "delivered" and strike.mail_told != strike.mail_facts:
        problem = "The facts changed after this mail: send a new notice (`notice-text`)"
    elif known is not None and (at < known or (at == known and event != strike.mail_event)):
        problem = "Something later is already written down for this mail"
    if problem:
        db.rollback()
        raise ModerationError(problem)
    strike.mail_ref = ref
    # The same event again keeps its first moment.
    if event != strike.mail_event:
        strike.mail_event, strike.mail_event_at = event, at
    delivered = strike.mail_delivered_at
    db.commit()
    return review_mail.closing_from(delivered) if delivered is not None else None


def record_closing_notice(
    db: Session,
    email: str,
    reason: str,
    proof: str,
    mail_ref: str,
    arrived_at: datetime,
    now: datetime,
    *,
    announces: tuple[int, int] | None,
) -> datetime:
    """A closing notice that the operator wrote and knows to have arrived. From here on no
    reviews, seven whole days, an explanation stops it. `announces`: the violation at the
    fourth step and the `mail_facts` it told. Those have to be the ones of now, and it has to
    have arrived after their text was read (`notice-text`), so nothing sent before a change
    counts; it falls with them (`_drop_announcement`). None: a serious violation apart from
    the count. Either way a mail counts once (`ClosingMailRef`), also when its notice fell or
    was cancelled. Returns the first moment the account may be closed."""
    user = _locked_member(db, email)
    strike, facts = None, None
    problem, ref = None, mail_ref.strip("<>").lower()
    used = db.get(ClosingMailRef, ref) is not None or db.scalar(
        select(ReviewStrike.id).where(ReviewStrike.mail_ref == ref)
    )
    if announces is not None:
        strike_id, facts = announces
        strike = next((s for s in live_strikes(db, user.id) if s.id == strike_id), None)
        if strike is None or strike.step != LAST_STEP:
            db.rollback()
            raise ModerationError("This violation is not at the fourth step (any more)")
    if reason not in REMOVAL_REASONS or proof not in PROOFS:
        problem = f"Reason: {REMOVAL_REASONS}; proof: {PROOFS}"
    elif not re.fullmatch(r"\S{6,200}", mail_ref):
        problem = "The mail id must name the mail (its Message-ID)"
    elif arrived_at > now:
        problem = "The notice cannot arrive in the future"
    elif db.get(ClosingNotice, user.id) is not None:
        problem = "A closing notice is already recorded; cancel it and send a new one"
    elif used:
        problem = "This mail is already written down: send a new notice"
    elif strike is not None and strike.mail_state in ("waiting", "sending", "unknown", "manual"):
        problem = "Settle the notice of the fourth step on the admin page first"
    elif strike is not None and strike.mail_outdated:
        problem = "That notice needs a correction first (see history)"
    elif strike is not None and not (facts == strike.mail_facts == strike.mail_given):
        problem = "Send the text that `notice-text` shows now first"
    # Arrivals are known to the minute: one in the minute of the reading may be an earlier mail.
    elif strike is not None and (
        strike.mail_given_at is None or arrived_at <= strike.mail_given_at
    ):
        problem = "It has to arrive in a later minute than the text of now was read: send it again"
    if problem:
        db.rollback()
        raise ModerationError(problem)
    db.add(
        ClosingNotice(
            user_id=user.id,
            reason=reason,
            arrived_at=arrived_at,
            proof=proof,
            mail_ref=mail_ref,
            strike_id=strike.id if strike is not None else None,
        )
    )
    db.add(ClosingMailRef(mail_ref=ref, user_id=user.id))
    db.flush()
    _apply_restriction(db, user)
    db.commit()
    return review_mail.closing_from(arrived_at)


def cancel_closing_notice(db: Session, email: str) -> None:
    """The explanation was accepted: the hand-written notice no longer stands."""
    user = _locked_member(db, email)
    notice = db.get(ClosingNotice, user.id)
    if notice is None:
        db.rollback()
        raise ModerationError("This member has no closing notice written by hand")
    db.delete(notice)
    db.flush()
    _apply_restriction(db, user)
    db.commit()


@dataclass(frozen=True)
class NoticeByHand:
    to: str
    subject: str
    text: str
    # An earlier notice is out, or a text with other facts was read and may have been sent.
    replaces: bool
    facts: int


def notice_to_write(db: Session, strike_id: int, now: datetime) -> NoticeByHand:
    """A notice that the operator sends by hand: one past the four automatic ones, or a new
    closing notice when the first came back or its facts changed. Which facts it was read with,
    and since when, is kept."""
    locked = review_mail.lock_strike(db, strike_id)
    if (
        locked is None
        or locked[1].voided_at is not None
        or not (
            locked[1].mail_state == "manual"
            or (locked[1].step == LAST_STEP and locked[1].mail_state in ("accepted", "failed"))
        )
    ):
        db.rollback()
        raise ModerationError("This notice is not for the operator to write")
    user, strike = locked
    rows = review_mail.notice_rows(
        strike.step,
        review_mail.removal_lines(db, strike.id),
        strike.confirmed_at,
        strike.restricted_until,
        now,
    )
    notice = NoticeByHand(
        user.email,
        review_mail.notice_subject(strike.step),
        review_mail.notice_text(strike.step, rows),
        strike.mail_state == "accepted" or strike.mail_given not in (None, strike.mail_facts),
        strike.mail_facts,
    )
    if strike.mail_given != strike.mail_facts:
        strike.mail_given, strike.mail_given_at = strike.mail_facts, now
    db.commit()
    return notice


# --- members -----------------------------------------------------------------------------


def _member(db: Session, email: str) -> User:
    """By email, or by the nickname the admin page shows (a nickname has no '@')."""
    name = normalize_email(email)
    match = User.email == name if "@" in name else func.lower(User.nickname) == email.lower()
    user = db.scalar(select(User).where(match))
    if user is None:
        raise ModerationError("No member with this email or nickname")
    return user


def _locked_member(db: Session, email: str) -> User:
    user = accounts._lock_user(db, _member(db, email).id)
    if user is None:
        raise ModerationError("No member with this email")
    return user


def _last_step(db: Session, user: User) -> ReviewStrike:
    strikes = live_strikes(db, user.id)
    if not strikes or strikes[-1].step != LAST_STEP:
        db.rollback()
        raise ModerationError("This member has no closing notice")
    return strikes[-1]


def _closing_grounds(db: Session, user: User) -> list[ReviewStrike | ClosingNotice]:
    """Every notice that announced the closing: the fourth step and one written by hand."""
    grounds: list[ReviewStrike | ClosingNotice] = [
        s for s in live_strikes(db, user.id) if s.step == LAST_STEP
    ]
    notice = db.get(ClosingNotice, user.id, populate_existing=True)
    return grounds + ([notice] if notice is not None else [])


def restrict_reviews(db: Session, email: str, days: int, now: datetime) -> datetime:
    """Block writing and editing reviews until now + days, outside the count (by hand)."""
    if days not in RESTRICTION_DAYS:
        raise ModerationError(f"Restriction must be one of {RESTRICTION_DAYS} days")
    user = _locked_member(db, email)
    user.review_manual_until = now + timedelta(days=days)
    _apply_restriction(db, user)
    until = user.review_restricted_until
    db.commit()
    assert until is not None
    return until


def lift_restriction(db: Session, email: str) -> datetime | None:
    """End the restriction set by hand. One that comes from a counted violation or a closing
    notice ends with an accepted appeal only. Returns the end that is still in force."""
    user = _locked_member(db, email)
    if user.review_manual_until is None:
        db.rollback()
        raise ModerationError("No restriction set by hand; overturn the removal instead")
    user.review_manual_until = None
    _apply_restriction(db, user)
    until = user.review_restricted_until
    db.commit()
    return until


def set_review_terms(db: Session, email: str, state: str, now: datetime) -> tuple[int, int]:
    """Whether the changed review terms apply to this member (`users.review_terms`). When they
    turn out not to, what was done under them ends in the same step: the violations stop
    counting, their waiting mails are stopped, the restriction goes, and reviews the rules hid
    are shown again. Returns how many violations ended and how many reviews are shown."""
    if state not in TERMS_STATES:
        raise ModerationError(f"State must be one of {TERMS_STATES}")
    user = _locked_member(db, email)
    user.review_terms = state
    ended = shown = 0
    if state != "applied":
        for strike in live_strikes(db, user.id):
            db.refresh(strike, with_for_update=True)
            _void(db, strike, now)
            ended += 1
        held = select(Review).where(Review.user_id == user.id, Review.visibility == "hidden")
        for review in db.scalars(held.order_by(Review.id).with_for_update()).all():
            if review.hold_reason == "rights":
                review.hold_next = None  # someone's request stands under any terms
                continue
            log_moderation(db, review, "released", review.hold_reason)
            unhide(review)
            review.version += 1
            shown += 1
        db.flush()
        _apply_restriction(db, user)
    db.commit()
    return ended, shown


def close_account(db: Session, email: str, now: datetime) -> None:
    """Terms 제9조 last step: the same deletion as a withdrawal (P-03). There is one way only:
    a notice with the facts of now, known to have arrived seven whole days ago, no explanation left
    to look at and no mail with facts that the member was not corrected on."""
    user = _locked_member(db, email)
    grounds = _closing_grounds(db, user)
    arrivals = [
        g.arrived_at if isinstance(g, ClosingNotice) else g.mail_delivered_at for g in grounds
    ]
    reached = min((at for at in arrivals if at is not None), default=None)
    problem = None
    if not grounds:
        problem = "This member has no closing notice"
    elif any(g.appeal_open for g in grounds):
        problem = "An explanation is being looked at (appeal done first)"
    elif to_correct(db, user.id):
        problem = "A notice mail needs a correction first (see history)"
    elif reached is None:
        problem = (
            "No closing notice with the facts of now is known to have arrived: confirm its "
            "delivery, or send a new one (`notice-text`)"
        )
    elif now < review_mail.closing_from(reached):
        problem = "Seven whole days have not passed since the notice arrived"
    if problem:
        db.rollback()
        raise ModerationError(problem)
    accounts.delete_account(db, user)


def history(
    db: Session, email: str
) -> tuple[User, list[ReviewStrike], list[ReviewRemoval], ClosingNotice | None]:
    user = _member(db, email)
    strikes = db.scalars(
        select(ReviewStrike).where(ReviewStrike.user_id == user.id).order_by(ReviewStrike.id)
    )
    removals = db.scalars(
        select(ReviewRemoval).where(ReviewRemoval.user_id == user.id).order_by(ReviewRemoval.id)
    )
    return user, list(strikes), list(removals), db.get(ClosingNotice, user.id)


def set_admin(db: Session, email: str, admin: bool) -> None:
    """Only one account can hold the operator rights. Every change also ends that account's
    confirmed admin sessions."""
    user = _locked_member(db, email)
    other = db.scalar(select(User.id).where(User.is_admin, User.id != user.id))
    if admin and other is not None:
        db.rollback()
        raise ModerationError("Another account is the operator; revoke it first")
    user.is_admin = admin
    db.execute(delete(AdminConfirmation).where(AdminConfirmation.user_id == user.id))
    db.commit()


# --- my page -----------------------------------------------------------------------------


def my_removals(db: Session, user_id: uuid.UUID, now: datetime) -> list[ReviewRemovalItem]:
    """What the operator deleted, newest first (terms 제8조 제5항)."""
    rows = db.execute(
        select(ReviewRemoval, Fixture)
        .join(Fixture, Fixture.id == ReviewRemoval.fixture_id)
        .where(
            ReviewRemoval.user_id == user_id,
            ReviewRemoval.overturned_at.is_(None),
            or_(
                ReviewRemoval.seen_at > now - SEEN_SHOWN,
                ReviewRemoval.seen_at.is_(None) & (ReviewRemoval.removed_at > now - UNSEEN_SHOWN),
            ),
        )
        .order_by(ReviewRemoval.removed_at.desc(), ReviewRemoval.id.desc())
    ).all()
    lookup = team_detail_lookup(db)
    items = []
    for removal, fixture in rows:
        competition = db.get(Competition, fixture.competition_id)
        home, away = db.get(Team, fixture.home_team_id), db.get(Team, fixture.away_team_id)
        assert competition is not None and home is not None and away is not None
        items.append(
            ReviewRemovalItem(
                id=removal.id,
                match=to_summary(fixture, competition, home, away, lookup),
                reason=review_mail.REASON_LABELS[removal.reason],
                removed_at=removal.removed_at,
                seen=removal.seen_at is not None,
            )
        )
    return items


def mark_seen(db: Session, user_id: uuid.UUID, ids: Sequence[int], now: datetime) -> None:
    """The first time the author's own page showed these notices."""
    db.execute(
        update(ReviewRemoval)
        .where(
            ReviewRemoval.user_id == user_id,
            ReviewRemoval.id.in_(ids),
            ReviewRemoval.seen_at.is_(None),
        )
        .values(seen_at=now)
    )
    db.commit()
