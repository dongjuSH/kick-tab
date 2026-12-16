"""Match reviews: the open window (REV-001), public list and count (REV-004), and the
member writing side (chat 02, REV-002·003).

Reviews are text only: no star rating and no average; the list carries the valid review
count. Writing: one per member and match, body 1-300 characters and not only spaces,
created/edited and reacted to only while `review_open`; reactions one per member and
review, never on one's own. A member may delete their own review at any time.

Popular order (REV-004 rule 5): reviews with at least 3 reactions first, by like ratio,
then likes, then newest; the rest after them, newest first. Latest order: newest first.

Save-time checks (user decision 2026-12-15, `review_rules.py`): a plain violation is refused
and stored nowhere; an unclear review is stored hidden until the operator decides. Hidden
reviews are in no list, count or popular order and take no reaction; only their author (and
the operator's page) sees them. Writers lock the account row first, then the review.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import and_, case, delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.core.kst import KST
from app.core.rate_limit import Limit, RateLimiter, retry_after_header
from app.models.fixture import Fixture
from app.models.moderation import ReviewModerationLog, ReviewRemoval
from app.models.name_ko import SHOWN_STATUSES, PlayerName
from app.models.reference import Competition, Team
from app.models.review import REVIEW_BODY_MAX, Review, ReviewReaction
from app.models.team_detail import SquadMember
from app.models.user import User
from app.schemas.match_detail import MyReview, ReviewItem, ReviewList, ReviewSummary
from app.services import review_rules as rules
from app.services.accounts import _lock_user
from app.services.fixtures import to_summary
from app.services.reference import team_detail_lookup
from app.services.review_policy import DECIDE_WITHIN, checks_on

ReviewSort = Literal["popular", "latest"]
POPULAR_MIN_REACTIONS = 3
# Normal results only. Rulings (AWD/WO) stay closed (P-05, recommended option applied
# 2026-11-11: a result decided off the pitch is not reviewed), and abandoned/cancelled/
# changed matches hide their reviews until they are finished normally again (P-07).
REVIEWABLE_FINISH_TYPES = ("normal", "aet", "pen")
# Live codes closed like a stopped match (recommended option 2026-11-11): SUSP is a
# suspension whose resumption is uncertain (it often ends as ABD). INT, a short
# interruption inside the match, stays open. Reviews reappear when play resumes (P-07).
CLOSED_LIVE_CODES = frozenset({"SUSP"})

CLOSED = "지금은 이 경기의 평가를 작성·수정할 수 없습니다."
REVIEW_NOT_FOUND = "평가를 찾을 수 없습니다. 목록을 새로 불러와 주세요."
BLOCKED = (
    "평가 작성 주의사항에 어긋나는 표현이 있어 저장할 수 없습니다. "
    "내용을 고친 뒤 다시 시도해 주세요."
)
TOO_OFTEN = "평가를 너무 자주 저장하고 있습니다. 잠시 후 다시 시도해 주세요."
CLOSING = "계정 해지를 예고해 경기 평가를 작성·수정할 수 없습니다."
REFUSED = "바뀐 이용약관에 동의하지 않아 경기 평가를 작성·수정할 수 없습니다."
# New and edited reviews together, refused ones included (trying phrases until one passes).
review_write_limiter = RateLimiter([Limit(10, 10 * 60), Limit(50, 24 * 60 * 60)])


def review_open(fixture: Fixture) -> bool:
    """REV-001: reviews are read publicly and may be written from kickoff (live) to a
    normal finish, on the same match id, so a review written live stays after the finish.
    Closed: scheduled, postponed, cancelled, abandoned, suspended (SUSP), rulings (AWD/WO)
    and unknown. Open live codes: 1H·HT·2H·ET·BT·P·LIVE·INT."""
    if fixture.status == "live":
        return (fixture.status_short_raw or "").strip().upper() not in CLOSED_LIVE_CODES
    return fixture.status == "finished" and fixture.finish_type in REVIEWABLE_FINISH_TYPES


def is_public():
    """Every public read of reviews filters on this. A hold for a rights request is over the
    moment its thirty days are, also while the job that records the end has not run."""
    return or_(
        Review.visibility == "public",
        and_(~_for_request(), Review.hold_reason == "rights", Review.hold_next.is_(None)),
    )


def _for_request():
    """Hidden for a rights request that is still within its thirty days."""
    return and_(
        Review.visibility == "hidden",
        Review.hold_reason == "rights",
        # This process's clock, like `rights_over`: the two must never disagree.
        Review.held_since > datetime.now(UTC) - DECIDE_WITHIN,
    )


def rights_over(review: Review, now: datetime) -> bool:
    return (
        review.visibility == "hidden"
        and review.hold_reason == "rights"
        and review.held_since is not None
        and review.held_since <= now - DECIDE_WITHIN
    )


def current_hold(review: Review, now: datetime | None = None) -> str | None:
    """Why the review is hidden now, or None when it is public: `is_public` for one row."""
    if review.visibility == "public":
        return None
    return review.hold_next if rights_over(review, now or datetime.now(UTC)) else review.hold_reason


def end_rights_hold(session: Session, review: Review, now: datetime) -> str | None:
    """Write down that the thirty days of a locked review are over: 'shown' or, when an
    ordinary reason is left for the operator, 'kept'. None: nothing has ended."""
    if not rights_over(review, now):
        return None
    ground = review.hold_next
    if ground is None:
        log_moderation(session, review, "released", "rights")
        unhide(review)
    else:
        log_moderation(session, review, "held", ground)
        review.hold_reason, review.hold_next, review.hold_alerted_at = ground, None, None
    review.version += 1
    return "shown" if ground is None else "kept"


def _counts():
    likes = func.count().filter(ReviewReaction.value == 1)
    dislikes = func.count().filter(ReviewReaction.value == -1)
    counts = (
        select(
            ReviewReaction.review_id.label("review_id"),
            likes.label("likes"),
            dislikes.label("dislikes"),
        )
        .group_by(ReviewReaction.review_id)
        .subquery()
    )
    return counts, func.coalesce(counts.c.likes, 0), func.coalesce(counts.c.dislikes, 0)


def hold_label(review: Review) -> str | None:
    reason = current_hold(review)
    return rules.HOLD_LABELS.get(reason, "운영자 확인 필요") if reason else None


def _item(
    review: Review,
    nickname: str | None,
    likes: int,
    dislikes: int,
    viewer: uuid.UUID | None,
    reaction: int | None,
) -> ReviewItem:
    mine = viewer is not None and review.user_id == viewer
    return ReviewItem(
        id=review.id,
        author_nickname=nickname,
        body=review.body,
        likes=likes,
        dislikes=dislikes,
        created_at=review.created_at,
        updated_at=review.updated_at,
        mine=mine,
        my_reaction=reaction if reaction in (1, -1) else None,  # type: ignore[arg-type]
        hold_reason=hold_label(review) if mine else None,
        hold_by_request=mine and current_hold(review) == "rights",
        version=review.version,
    )


def list_reviews(
    session: Session, fixture_id: int, sort: ReviewSort, viewer: uuid.UUID | None = None
) -> ReviewList:
    counts, like_count, dislike_count = _counts()
    total = like_count + dislike_count
    query = (
        select(Review, User.nickname, like_count, dislike_count)
        .join(User, User.id == Review.user_id)
        .outerjoin(counts, counts.c.review_id == Review.id)
        .where(Review.fixture_id == fixture_id, is_public())
    )
    if sort == "popular":
        enough = total >= POPULAR_MIN_REACTIONS
        ratio = case((enough, like_count * 1.0 / func.nullif(total, 0)), else_=None)
        query = query.order_by(
            case((enough, 0), else_=1),
            ratio.desc().nulls_last(),
            case((enough, like_count), else_=None).desc().nulls_last(),
            Review.created_at.desc(),
            Review.id.desc(),
        )
    else:
        query = query.order_by(Review.created_at.desc(), Review.id.desc())
    rows = session.execute(query).all()
    reactions: dict[int, int] = {}
    if viewer is not None and rows:
        reactions = {
            review_id: value
            for review_id, value in session.execute(
                select(ReviewReaction.review_id, ReviewReaction.value).where(
                    ReviewReaction.user_id == viewer,
                    ReviewReaction.review_id.in_([row[0].id for row in rows]),
                )
            )
        }
    items = [
        _item(review, nickname, int(up), int(down), viewer, reactions.get(review.id))
        for review, nickname, up, down in rows
    ]
    held_id = viewer and session.scalar(
        select(Review.id).where(
            Review.fixture_id == fixture_id, Review.user_id == viewer, ~is_public()
        )
    )
    return ReviewList(
        summary=ReviewSummary(count=len(items), by_request=_by_request(session, fixture_id)),
        items=items,
        held=_one(session, held_id, viewer) if held_id and viewer else None,
    )


def _by_request(session: Session, fixture_id: int) -> int:
    """Reviews of this match hidden or deleted after a rights request. Readers are told that
    much and no more (terms 제8조 제8항)."""
    hidden = session.scalar(
        select(func.count())
        .select_from(Review)
        .where(Review.fixture_id == fixture_id, _for_request())
    )
    deleted = session.scalar(
        select(func.count())
        .select_from(ReviewRemoval)
        .where(
            ReviewRemoval.fixture_id == fixture_id,
            ReviewRemoval.by_request,
            ReviewRemoval.overturned_at.is_(None),
        )
    )
    return (hidden or 0) + (deleted or 0)


# --- writing (chat 02) ------------------------------------------------------------------


def clean_body(body: str) -> str:
    """REV-002: not empty, not only spaces (same rule as the DB check), at most 300. Spaces
    around the text are dropped before saving."""
    body = body.strip()
    if not body:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "평가 내용을 입력해 주세요.",
            details={"fields": {"body": "내용을 입력해 주세요."}},
        )
    if len(body) > REVIEW_BODY_MAX:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            f"평가는 최대 {REVIEW_BODY_MAX}자까지 쓸 수 있습니다.",
            details={"fields": {"body": f"최대 {REVIEW_BODY_MAX}자까지 입력할 수 있습니다."}},
        )
    return body


def _open_fixture(session: Session, fixture_id: int) -> Fixture:
    fixture = session.get(Fixture, fixture_id)
    if fixture is None:
        raise ApiError(404, "NOT_FOUND", "경기를 찾을 수 없습니다.")
    if not review_open(fixture):
        raise ApiError(409, "CONFLICT", CLOSED)
    return fixture


def _one(session: Session, review_id: int, viewer: uuid.UUID) -> ReviewItem:
    counts, like_count, dislike_count = _counts()
    review, nickname, up, down = session.execute(
        select(Review, User.nickname, like_count, dislike_count)
        .join(User, User.id == Review.user_id)
        .outerjoin(counts, counts.c.review_id == Review.id)
        .where(Review.id == review_id)
    ).one()
    reaction = session.scalar(
        select(ReviewReaction.value).where(
            ReviewReaction.review_id == review_id, ReviewReaction.user_id == viewer
        )
    )
    return _item(review, nickname, int(up), int(down), viewer, reaction)


def lock_review(session: Session, review_id: int, *, share: bool = False) -> Review | None:
    return session.scalar(
        select(Review)
        .where(Review.id == review_id)
        .with_for_update(read=share)
        .execution_options(populate_existing=True)
    )


def _own(session: Session, review_id: int, user_id: uuid.UUID) -> Review:
    _lock_user(session, user_id)
    review = lock_review(session, review_id)
    if review is None:
        raise ApiError(404, "NOT_FOUND", REVIEW_NOT_FOUND)
    if review.user_id != user_id:
        raise ApiError(403, "FORBIDDEN", "본인이 작성한 평가만 수정·삭제할 수 있습니다.")
    return review


def review_restriction(user: User, now: datetime) -> datetime | None:
    """The end of the member's review restriction (terms 제9조), or None when free."""
    until = user.review_restricted_until
    return until if until is not None and until > now else None


def terms_refused(user: User, now: datetime) -> bool:
    """The member refused the changed review terms, which are in force now."""
    return user.review_terms == "refused" and checks_on(now)


def _checked(session: Session, user_id: uuid.UUID, now: datetime) -> bool:
    user = session.get(User, user_id)
    return checks_on(now) and user is not None and user.review_terms == "applied"


def _require_unrestricted(session: Session, user_id: uuid.UUID) -> None:
    user = session.get(User, user_id)
    if user is not None and user.review_closing:
        raise ApiError(403, "REVIEW_RESTRICTED", CLOSING, details={"until": None})
    if user is not None and terms_refused(user, datetime.now(UTC)):
        raise ApiError(403, "REVIEW_RESTRICTED", REFUSED, details={"until": None})
    until = review_restriction(user, datetime.now(UTC)) if user else None
    if until is not None:
        kst = until.astimezone(KST).strftime("%Y.%m.%d %H:%M")
        raise ApiError(
            403,
            "REVIEW_RESTRICTED",
            f"운영 정책에 따라 {kst}까지 경기 평가를 작성·수정할 수 없습니다.",
            details={"until": until.isoformat()},
        )


def match_players(session: Session, fixture: Fixture) -> list[str]:
    """Korean names of both squads, so the rules know who an insult is aimed at."""
    return list(
        session.scalars(
            select(PlayerName.name_ko)
            .join(SquadMember, SquadMember.player_id == PlayerName.player_id)
            .where(
                SquadMember.team_id.in_([fixture.home_team_id, fixture.away_team_id]),
                PlayerName.name_ko.is_not(None),
                PlayerName.status.in_(SHOWN_STATUSES),
            )
            .distinct()
        )
    )


def _repeated(
    session: Session, user_id: uuid.UUID, fixture_id: int, body: str, now: datetime
) -> bool:
    key = rules.repeat_key(body)
    if key is None:
        return False
    others = session.execute(
        select(Review.fixture_id, Review.body).where(
            Review.user_id == user_id,
            Review.fixture_id != fixture_id,
            Review.updated_at > now - timedelta(hours=rules.REPEAT_HOURS),
        )
    )
    same = {fixture for fixture, text in others if rules.repeat_key(text) == key}
    return len(same) + 1 >= rules.REPEAT_MATCHES


def _check(
    session: Session, user_id: uuid.UUID, fixture: Fixture, body: str, now: datetime
) -> str | None:
    """The hold reason, or None to publish. A plain violation is refused and, like the
    phrase that was found, kept nowhere."""
    wait = review_write_limiter.hit(str(user_id))
    if wait is not None:
        raise ApiError(
            429, "RATE_LIMITED", TOO_OFTEN, headers={"Retry-After": retry_after_header(wait)}
        )
    verdict = rules.judge(body, match_players(session, fixture))
    if verdict.kind == "block":
        raise ApiError(422, "REVIEW_BLOCKED", BLOCKED)
    if verdict.kind == "hold":
        return verdict.reason
    return "repeat" if _repeated(session, user_id, fixture.id, body, now) else None


def log_moderation(session: Session, review: Review, action: str, ground: str | None) -> None:
    session.add(
        ReviewModerationLog(
            user_id=review.user_id, review_id=review.id, action=action, ground=ground
        )
    )


def _exists() -> ApiError:
    return ApiError(
        409, "REVIEW_EXISTS", "이미 이 경기에 평가를 남겼습니다. 기존 평가를 수정해 주세요."
    )


def create_review(session: Session, user_id: uuid.UUID, fixture_id: int, body: str) -> ReviewItem:
    body = clean_body(body)
    _lock_user(session, user_id)
    _require_unrestricted(session, user_id)
    fixture = _open_fixture(session, fixture_id)
    if session.scalar(
        select(Review.id).where(Review.user_id == user_id, Review.fixture_id == fixture_id)
    ):
        raise _exists()
    now = datetime.now(UTC)
    hold = _check(session, user_id, fixture, body, now) if _checked(session, user_id, now) else None
    review = Review(user_id=user_id, fixture_id=fixture_id, body=body)
    if hold is not None:
        review.visibility, review.hold_reason, review.held_since = "hidden", hold, now
    session.add(review)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise _exists() from None
    if hold is not None:
        log_moderation(session, review, "held", hold)
    session.commit()
    return _one(session, review.id, user_id)


def unhide(review: Review) -> None:
    review.visibility, review.hold_reason, review.hold_next = "public", None, None
    review.held_since = review.hold_alerted_at = None


def edit_review(session: Session, user_id: uuid.UUID, review_id: int, body: str) -> ReviewItem:
    body = clean_body(body)
    review = _own(session, review_id, user_id)
    _require_unrestricted(session, user_id)
    fixture = _open_fixture(session, review.fixture_id)
    if review.body != body:
        now = datetime.now(UTC)
        end_rights_hold(session, review, now)
        if _checked(session, user_id, now):
            hold = _check(session, user_id, fixture, body, now)
            if review.hold_reason == "rights":
                # Other words do not settle someone's request; what the rules say of them
                # counts once it is over.
                review.hold_next, hold = hold, "rights"
            if hold is not None:
                if review.visibility == "public":
                    review.held_since, review.hold_alerted_at = now, None
                if hold != review.hold_reason:
                    log_moderation(session, review, "held", hold)
                review.visibility, review.hold_reason = "hidden", hold
            elif review.visibility == "hidden":
                log_moderation(session, review, "passed_on_edit", review.hold_reason)
                unhide(review)
        elif review.hold_reason == "rights":
            review.hold_next = None  # it was about the words that are gone
        review.body = body
        review.updated_at = now
        review.version += 1
    session.commit()
    return _one(session, review.id, user_id)


def delete_review(session: Session, user_id: uuid.UUID, review_id: int) -> None:
    review = _own(session, review_id, user_id)
    end_rights_hold(session, review, datetime.now(UTC))
    if review.hold_reason == "rights":
        log_moderation(session, review, "withdrawn", "rights")  # the requester has to hear it
    session.delete(review)
    session.commit()


def set_reaction(
    session: Session, user_id: uuid.UUID, review_id: int, value: int | None
) -> ReviewItem:
    """Like (1), dislike (-1) or clear (None). One per member and review (REV-004). The shared
    lock keeps the review from being hidden or deleted in the middle."""
    review = lock_review(session, review_id, share=True)
    if review is None or (current_hold(review) is not None and review.user_id != user_id):
        raise ApiError(404, "NOT_FOUND", REVIEW_NOT_FOUND)
    if review.user_id == user_id:
        raise ApiError(403, "FORBIDDEN", "본인 평가에는 반응할 수 없습니다.")
    _open_fixture(session, review.fixture_id)
    if value is None:
        session.execute(
            delete(ReviewReaction).where(
                ReviewReaction.review_id == review_id, ReviewReaction.user_id == user_id
            )
        )
    else:
        statement = insert(ReviewReaction).values(review_id=review_id, user_id=user_id, value=value)
        session.execute(
            statement.on_conflict_do_update(
                index_elements=["review_id", "user_id"], set_={"value": value}
            )
        )
    # Read before the lock goes: right after it the author may save a text that is hidden.
    item = _one(session, review_id, user_id)
    session.commit()
    return item


def my_reviews(session: Session, user_id: uuid.UUID) -> list[MyReview]:
    """The member's reviews, newest first, with the match (my page, chat 09)."""
    counts, like_count, dislike_count = _counts()
    rows = session.execute(
        select(Review, like_count, dislike_count, Fixture)
        .join(Fixture, Fixture.id == Review.fixture_id)
        .outerjoin(counts, counts.c.review_id == Review.id)
        .where(Review.user_id == user_id)
        .order_by(Review.created_at.desc(), Review.id.desc())
    ).all()
    lookup = team_detail_lookup(session)
    result = []
    for review, up, down, fixture in rows:
        competition = session.get(Competition, fixture.competition_id)
        home = session.get(Team, fixture.home_team_id)
        away = session.get(Team, fixture.away_team_id)
        result.append(
            MyReview(
                id=review.id,
                match=to_summary(fixture, competition, home, away, lookup),
                body=review.body,
                likes=int(up),
                dislikes=int(down),
                created_at=review.created_at,
                edited_at=review.updated_at if review.updated_at > review.created_at else None,
                hold_reason=hold_label(review),
                hold_by_request=current_hold(review) == "rights",
            )
        )
    return result
