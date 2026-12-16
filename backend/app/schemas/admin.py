"""The operator's page (review moderation, user decision 2026-12-15)."""

from datetime import datetime
from typing import Literal

from pydantic import Field

from app.schemas.common import ApiModel
from app.schemas.match import MatchSummary

RemovalReason = Literal["abuse", "obscene", "spam", "personal_data", "illegal", "off_topic"]
# Why a removal adds nothing to the count.
Uncounted = Literal[
    "not_started", "before_start", "terms", "own", "notice_pending", "before_notice", "final"
]


class AdminSession(ApiModel):
    # Null: the mailed code has to be entered in this login session first.
    confirmed_until: datetime | None


class AdminSessionResponse(ApiModel):
    data: AdminSession


class AdminCodeVerify(ApiModel):
    code: str = Field(max_length=20)


class HeldReview(ApiModel):
    id: int
    version: int
    author_nickname: str
    match: MatchSummary
    body: str
    hold_reason: str
    held_since: datetime
    # Changed by its author after it was hidden.
    edited: bool
    # The author's confirmed violations so far.
    violations: int
    # Thirty days from the first time it was hidden (terms 제8조 제7항).
    decide_by: datetime


class NoticeItem(ApiModel):
    match: str
    reason: str


class NoticeProblem(ApiModel):
    """A notice mail that did not go out (failed), may have (unknown), or is the operator's to
    write because the member already got four automatic ones (manual)."""

    id: int
    author_nickname: str
    step: int
    state: Literal["failed", "unknown", "manual"]
    removals: list[NoticeItem]
    confirmed_at: datetime
    last_attempt_at: datetime | None
    # Sent back with the operator's answer: it counts for these facts only.
    facts: int


class AdminReviews(ApiModel):
    total: int
    reviews: list[HeldReview]
    notices: list[NoticeProblem]


class AdminReviewsResponse(ApiModel):
    data: AdminReviews


class ReleaseRequest(ApiModel):
    version: int = Field(gt=0)


class RemoveRequest(ApiModel):
    version: int = Field(gt=0)
    reason: RemovalReason


class RemovalOutcome(ApiModel):
    """What deleting does or did. `step`: 1 warning, 2 seven days, 3 thirty days, 4 closing;
    null = not counted, for the reason in `uncounted`. `joined`: part of a violation deleted
    within the last ten minutes (one step, one mail)."""

    step: int | None
    joined: bool
    uncounted: Uncounted | None
    restricted_until: datetime | None
    closing: bool
    # The member already got every automatic mail: the operator writes this notice.
    by_hand: bool
    # Whom the operator tells by mail when the server does not (`by_hand`, or `uncounted` =
    # terms); the address is in `history <nickname>`.
    author_nickname: str
    # After deleting: the text of the notice mail as it stands now (more removals within the
    # ten minutes add their match). Null before deleting and when nothing is mailed.
    notice: str | None = None


class RemovalOutcomeResponse(ApiModel):
    data: RemovalOutcome


class NoticeAnswer(ApiModel):
    facts: int = Field(ge=0)
    # The operator checked at the mail provider that the unclear mail never arrived.
    confirmed_missing: bool = False
