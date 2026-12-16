"""Review notice mails (terms 제8조·제9조): the fixed templates and the sender job.

One mail per confirmed step, sent by the server ten minutes after the first removal, so
removals made together arrive as one mail. The deletion, the count and the waiting mail are
saved in one transaction (`moderation.py`); this job only sends what waits.

The message is fixed before its first attempt and retried byte for byte with the same
`Resend-Idempotency-Key`, which the provider remembers for 24 hours. After that an attempt
without a clear answer is never repeated by itself: the operator checks the provider first.

Sending happens under the locks of the member and the violation, after one more look: a
withdrawal or an accepted appeal either comes first, and nothing is sent, or waits for the
answer of the mail server (its other requests that lock the member wait with it).

The daily limit counts mails, not attempts: a retry with the same key is the same mail for the
provider. Each is written down (`review_mail_sends`) before its first attempt and stays counted
whatever its result, also after the member left.
'Accepted' means the provider took the mail, not that the member received it.
"""

import html
import logging
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import format_datetime, formataddr

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from app.core.kst import KST
from app.core.rate_limit import RateLimiter
from app.models.fixture import Fixture
from app.models.moderation import ReviewMailSend, ReviewRemoval, ReviewStrike
from app.models.reference import Team
from app.models.user import User
from app.services import mail_quota
from app.services.mailer import CONTACT_EMAIL, SITE_URL, EmailSender, EmailSendError, mail_html

logger = logging.getLogger(__name__)

# Terms 제8조 제2항, as the member and the operator read it.
REASON_LABELS = {
    "abuse": "욕설·비하·혐오·차별 표현",
    "obscene": "음란한 내용",
    "spam": "광고·홍보, 같은 내용의 반복 게시",
    "personal_data": "다른 사람의 개인정보",
    "illegal": "법령에 어긋나는 정보",
    "off_topic": "해당 경기와 관련 없는 내용",
}
LAST_STEP = 4
# Automatic notices one member ever gets (user decision 2026-12-15). Past them, which takes an
# accepted appeal, the operator writes the notice.
MAX_MAILS = 4
MAX_ATTEMPTS = 3
RETRY_WAITS = (timedelta(minutes=2), timedelta(minutes=10))
# The provider keeps a key for 24 hours; stop an hour early.
KEY_LIFETIME = timedelta(hours=23)
# A row still 'sending' after this was left by a stopped process.
SENDING_TIMEOUT = timedelta(minutes=5)
MAILS_PER_RUN = 10

APPEAL = (
    "이의가 있으면 이 메일을 받은 날부터 7일 안에(마이페이지에서 더 늦게 확인했다면 그날부터 "
    "7일 안에) 이 메일에 답장해 주세요. 검토한 결과를 알려 드리겠습니다."
)
EXPLAIN = "소명이 접수되면 검토를 마칠 때까지 해지하지 않으며, 검토한 결과를 알려 드리겠습니다."
STILL_OPEN = "제한 중에도 경기 정보 조회와 본인 평가 삭제는 할 수 있습니다."


@dataclass(frozen=True)
class Template:
    title: str
    intro: str
    step: str
    note: str
    closing: str = APPEAL


TEMPLATES = {
    1: Template(
        "경기 평가 삭제와 경고 안내",
        "회원님이 남긴 경기 평가를 이용약관에 따라 삭제했습니다.",
        "1회 · 경고",
        "다시 확인되면 7일 동안 경기 평가 작성·수정이 제한됩니다.",
    ),
    2: Template(
        "경기 평가 작성 제한 안내(7일)",
        "회원님이 남긴 경기 평가를 이용약관에 따라 삭제하고, 작성·수정을 제한했습니다.",
        "2회 · 7일 작성·수정 제한",
        f"{STILL_OPEN} 다시 확인되면 30일 동안 제한됩니다.",
    ),
    3: Template(
        "경기 평가 작성 제한 안내(30일)",
        "회원님이 남긴 경기 평가를 이용약관에 따라 삭제하고, 작성·수정을 제한했습니다.",
        "3회 · 30일 작성·수정 제한",
        f"{STILL_OPEN} 다시 확인되면 계정 해지를 예고합니다.",
    ),
    4: Template(
        "계정 해지 예고 안내",
        "회원님이 남긴 경기 평가를 이용약관에 따라 삭제했으며, 계정을 해지할 예정입니다.",
        "4회 · 계정 해지 예고",
        "해지하면 계정과 관심 팀, 경기 평가, 반응이 삭제되며 복구할 수 없습니다. "
        "해지 전까지 이 메일에 답장해 소명할 수 있습니다.",
        EXPLAIN,
    ),
}


def kst_minute(moment: datetime) -> str:
    return moment.astimezone(KST).strftime("%Y.%m.%d %H:%M")


def closing_from(reached: datetime) -> datetime:
    """The first moment an account may be closed: seven whole days after the day the notice
    reached the member (that day itself is not counted)."""
    day = reached.astimezone(KST).replace(hour=0, minute=0, second=0, microsecond=0)
    return (day + timedelta(days=8)).astimezone(UTC)


def match_title(home: Team, away: Team, fixture: Fixture) -> str:
    names = (home.name_ko or home.name_en, away.name_ko or away.name_en)
    if fixture.goals_home is None or fixture.goals_away is None:
        return f"{names[0]} 대 {names[1]}"
    return f"{names[0]} {fixture.goals_home} : {fixture.goals_away} {names[1]}"


def notice_rows(
    step: int,
    items: Sequence[tuple[str, str]],
    confirmed_at: datetime,
    restricted_until: datetime | None,
    now: datetime,
) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = [("확인된 위반", TEMPLATES[step].step)]
    for match, reason in items:
        rows += [("경기", match), ("사유", reason)]
    if restricted_until is not None:
        rows.append(
            ("제한 기간", f"{kst_minute(confirmed_at)} ~ {kst_minute(restricted_until)} (KST)")
        )
    if step == LAST_STEP:
        day = closing_from(now).astimezone(KST).strftime("%Y.%m.%d")
        rows.append(("해지 예정", f"{day} 이후 (해지 전까지 작성·수정 제한)"))
    return rows


def notice_text(step: int, rows: Sequence[tuple[str, str]]) -> str:
    template = TEMPLATES[step]
    lines = "\n".join(f"{label}: {value}" for label, value in rows)
    return f"{template.intro}\n\n{lines}\n\n{template.note}\n{template.closing}"


def notice_subject(step: int) -> str:
    return f"[KickTab] {TEMPLATES[step].title}"


def notice_message(
    sender: str,
    to: str,
    step: int,
    items: Sequence[tuple[str, str]],
    confirmed_at: datetime,
    restricted_until: datetime | None,
    key: uuid.UUID,
    now: datetime,
) -> EmailMessage:
    """`items`: (match, reason label) of every removal in this strike. No review text."""
    template = TEMPLATES[step]
    rows = notice_rows(step, items, confirmed_at, restricted_until, now)

    message = EmailMessage()
    message["Subject"] = notice_subject(step)
    message["From"] = formataddr(("KickTab", sender))
    message["To"] = to
    message["Reply-To"] = CONTACT_EMAIL
    message["Date"] = format_datetime(now)
    message["Message-ID"] = f"<{key}@kicktab.app>"
    message["Resend-Idempotency-Key"] = str(key)
    message.set_content(
        f"{notice_text(step, rows)}\n\n문의 {CONTACT_EMAIL}\nKickTab · {SITE_URL}\n"
    )
    cells = "".join(
        f'<tr><td style="padding:4px 12px 4px 0;width:72px;vertical-align:top;font-size:13px;'
        f'line-height:20px;color:#64748B;">{html.escape(label)}</td>'
        f'<td style="padding:4px 0;font-size:14px;line-height:20px;font-weight:700;'
        f'color:#0F172A;">{html.escape(value)}</td></tr>\n'
        for label, value in rows
    )
    message.add_alternative(
        mail_html(
            template.title,
            html.escape(template.intro),
            f"""<tr><td style="padding:20px 28px 0;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"
 style="background:#EFF6FF;border:1px solid #DBEAFE;border-radius:8px;">
<tr><td style="padding:12px 16px;"><table role="presentation" cellpadding="0" cellspacing="0">
{cells}</table></td></tr></table>
</td></tr>
<tr><td style="padding:16px 28px 0;font-size:14px;line-height:22px;color:#475569;">
{html.escape(template.note)}</td></tr>
<tr><td style="padding:12px 28px 0;font-size:13px;line-height:20px;color:#64748B;">
{html.escape(template.closing)}</td></tr>""",
        ),
        subtype="html",
    )
    # A fixed boundary: the stored message is sent unchanged on every attempt.
    message.set_boundary(f"kicktab-{key.hex}")
    return message


def removal_lines(db: Session, strike_id: int) -> list[tuple[str, str]]:
    rows = db.execute(
        select(ReviewRemoval, Fixture)
        .join(Fixture, Fixture.id == ReviewRemoval.fixture_id)
        .where(ReviewRemoval.strike_id == strike_id, ReviewRemoval.overturned_at.is_(None))
        .order_by(ReviewRemoval.removed_at, ReviewRemoval.id)
    ).all()
    lines = []
    for removal, fixture in rows:
        home, away = db.get(Team, fixture.home_team_id), db.get(Team, fixture.away_team_id)
        assert home is not None and away is not None
        lines.append((match_title(home, away, fixture), REASON_LABELS[removal.reason]))
    return lines


# --- the job -----------------------------------------------------------------------------


@dataclass(frozen=True)
class _Claim:
    strike_id: int
    to: str
    message: bytes
    key: uuid.UUID
    attempt: int
    slot: float


class _QuotaFull(Exception):
    """No room in the limit of all mails: nothing more is sent now."""


class _NoticesFull(Exception):
    """No room for another notice today. One that already has its place is still retried."""


# Held while a place in the daily limit is counted and taken, so two senders cannot take the
# same one. Always after the member and the strike, and only until the next commit.
_PLACES_LOCK = 0x4B54_5256


def lock_strike(db: Session, strike_id: int) -> tuple[User, ReviewStrike] | None:
    """The member's row first, then the strike: the order every writer here uses."""
    from app.services.accounts import _lock_user

    user_id = db.scalar(select(ReviewStrike.user_id).where(ReviewStrike.id == strike_id))
    user = _lock_user(db, user_id) if user_id is not None else None
    strike = db.scalar(
        select(ReviewStrike)
        .where(ReviewStrike.id == strike_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return (user, strike) if user is not None and strike is not None else None


def give_up(strike: ReviewStrike) -> None:
    """The operator decides now. The address and the text go at once: sending again writes the
    mail anew, with a new key."""
    strike.mail_state = "unknown" if strike.mail_uncertain else "failed"
    strike.mail_message = None


def write_again(strike: ReviewStrike) -> None:
    """For a mail that certainly never left: current facts, new key. What the operator answers
    from a screen drawn before is about the earlier mail, so `mail_facts` goes up too."""
    strike.mail_facts += 1
    strike.mail_message = None
    strike.mail_key = uuid.uuid4()
    strike.mail_first_attempt_at = strike.mail_last_attempt_at = None
    strike.mail_attempts = 0
    strike.mail_uncertain = strike.mail_outdated = False


def _settled_before_sending(user: User, strike: ReviewStrike, now: datetime) -> bool:
    """Whether this mail must not leave as it is, looked at when it is taken up and again right
    before it is handed over. The facts changed (an accepted appeal, other terms): stop it, or
    have it written again. Its key is too old for the provider to know it: a repeat would be a
    second mail, so the operator looks first. The member got every automatic notice: by hand."""
    first = strike.mail_first_attempt_at
    stale = first is not None and now >= first + KEY_LIFETIME
    if strike.voided_at is not None:
        strike.mail_state, strike.mail_message = "cancelled", None
        strike.mail_outdated = strike.mail_uncertain  # an earlier attempt may have arrived
    elif strike.mail_uncertain:
        if not (stale or strike.mail_outdated):
            return False
        give_up(strike)
    elif user.review_mail_count >= MAX_MAILS:
        write_again(strike)
        strike.mail_state = "manual"
    elif stale or strike.mail_outdated:
        write_again(strike)
        strike.mail_state = "waiting"
    else:
        return False
    return True


def _claim(db: Session, strike_id: int, now: datetime, quota: RateLimiter) -> _Claim | None:
    locked = lock_strike(db, strike_id)
    if locked is None or locked[1].mail_state != "waiting":
        db.rollback()
        return None
    user, strike = locked
    if _settled_before_sending(user, strike, now) and strike.mail_state != "waiting":
        db.commit()
        return None
    db.execute(select(func.pg_advisory_xact_lock(_PLACES_LOCK)))
    if not db.scalar(select(exists().where(ReviewMailSend.key == strike.mail_key))):
        sent_today = db.scalar(
            select(func.count())
            .select_from(ReviewMailSend)
            .where(ReviewMailSend.at > now - timedelta(days=1))
        )
        if (sent_today or 0) >= settings.review_mail_daily_limit:
            db.rollback()
            raise _NoticesFull
        db.add(ReviewMailSend(key=strike.mail_key, at=now))
    wait, slot = quota.reserve(mail_quota.MAIL_QUOTA_KEY)
    if slot is None:
        db.rollback()
        raise _QuotaFull
    try:
        if strike.mail_message is None:
            strike.mail_message = (
                notice_message(
                    settings.email_from or settings.smtp_username or "no-reply@kicktab.app",
                    user.email,
                    strike.step,
                    removal_lines(db, strike.id),
                    strike.confirmed_at,
                    strike.restricted_until,
                    strike.mail_key,
                    now,
                )
                .as_bytes(policy=SMTP)
                .decode("ascii")
            )
            strike.mail_told = strike.mail_facts
        strike.mail_state = "sending"
        strike.mail_attempts += 1
        strike.mail_first_attempt_at = strike.mail_first_attempt_at or now
        strike.mail_last_attempt_at = now
        claim = _Claim(
            strike.id,
            user.email,
            strike.mail_message.encode("ascii"),
            strike.mail_key,
            strike.mail_attempts,
            slot,
        )
        db.commit()
    except BaseException:
        quota.release(mail_quota.MAIL_QUOTA_KEY, slot)
        raise
    return claim


def _deliver(
    db: Session,
    claim: _Claim,
    sender: EmailSender,
    clock: Callable[[], datetime],
    quota: RateLimiter,
) -> bool:
    """Look once more, send and write the result down, all under the locks (see above). A
    process that stops in here leaves the row 'sending', which `send_due` picks up."""
    locked = lock_strike(db, claim.strike_id)
    if locked is None or not _still_mine(locked[1], claim):
        db.rollback()  # the member left meanwhile, or another sender took it over
        quota.release(mail_quota.MAIL_QUOTA_KEY, claim.slot)
        return False
    user, strike = locked
    if _settled_before_sending(user, strike, clock()):
        db.commit()
        quota.release(mail_quota.MAIL_QUOTA_KEY, claim.slot)
        return False
    try:
        sender.send_raw(claim.to, claim.message)
    except EmailSendError as error:
        if not error.uncertain:
            quota.release(mail_quota.MAIL_QUOTA_KEY, claim.slot)
        if error.uncertain:
            _maybe_out(user, strike)
        if strike.mail_attempts >= MAX_ATTEMPTS:
            give_up(strike)
        else:
            strike.mail_state = "waiting"
            strike.mail_next_at = clock() + RETRY_WAITS[strike.mail_attempts - 1]
        db.commit()
        return False
    if not strike.mail_uncertain:
        user.review_mail_count += 1
    mark_accepted(strike, clock())
    db.commit()
    return True


def _still_mine(strike: ReviewStrike, claim: _Claim) -> bool:
    return (strike.mail_state, strike.mail_key, strike.mail_attempts) == (
        "sending",
        claim.key,
        claim.attempt,
    )


def _maybe_out(user: User, strike: ReviewStrike) -> None:
    """An attempt without a clear answer: the member may have it, so it is one of the four."""
    if not strike.mail_uncertain:
        strike.mail_uncertain = True
        user.review_mail_count += 1


def mark_accepted(strike: ReviewStrike, now: datetime) -> None:
    strike.mail_state = "accepted"
    strike.mail_accepted_at = now
    strike.mail_message = None  # the address and the text are not kept once it is out


def send_due(
    sessions: sessionmaker[Session],
    sender: EmailSender,
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    quota: RateLimiter | None = None,
) -> int:
    """Send what is due. Returns how many the provider accepted. Runs even with the switches
    off: a restriction that is in force must still be announced. `review_mails_paused` is
    what stops the mails; those that wait are kept."""
    if settings.review_mails_paused:
        return 0
    quota = quota or mail_quota.mail_quota
    accepted = 0
    with sessions() as db:
        left_behind = clock() - SENDING_TIMEOUT
        stopped = db.scalars(
            select(ReviewStrike.id).where(
                ReviewStrike.mail_state == "sending",
                ReviewStrike.mail_last_attempt_at < left_behind,
            )
        ).all()
        db.rollback()
        for strike_id in stopped:
            locked = lock_strike(db, strike_id)
            # Read again under the lock: another sender may have begun a new attempt.
            attempt_at = locked[1].mail_last_attempt_at if locked is not None else None
            if (
                locked is not None
                and locked[1].mail_state == "sending"
                and attempt_at is not None
                and attempt_at < left_behind
            ):
                user, strike = locked
                _maybe_out(user, strike)
                if strike.mail_attempts >= MAX_ATTEMPTS:
                    give_up(strike)
                else:
                    strike.mail_state, strike.mail_next_at = "waiting", clock()
            db.commit()
        # Those that have their place in the daily limit come first: a queue of new ones that
        # must wait for room never keeps a retry past the life of its key.
        placed = exists().where(ReviewMailSend.key == ReviewStrike.mail_key)
        due = db.scalars(
            select(ReviewStrike.id)
            .where(ReviewStrike.mail_state == "waiting", ReviewStrike.mail_next_at <= clock())
            .order_by(placed.desc(), ReviewStrike.mail_next_at, ReviewStrike.id)
            .limit(MAILS_PER_RUN)
        ).all()
        db.rollback()
        for strike_id in due:
            try:
                claim = _claim(db, strike_id, clock(), quota)
            except _NoticesFull:
                logger.warning("Review notices wait: today's notice limit is used up")
                continue
            except _QuotaFull:
                logger.warning("Review notices wait: the limit of all mails is used up")
                break
            if claim is None:
                continue
            accepted += _deliver(db, claim, sender, clock, quota)
    if accepted:
        logger.info("Review notices: %d accepted by the mail server", accepted)
    return accepted
