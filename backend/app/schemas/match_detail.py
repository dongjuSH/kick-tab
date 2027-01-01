"""Match detail responses (chat 04, MAT-001~005, REV-004).

Provider blocks that may be missing per match are wrapped as
`{ status: available | not_provided | not_yet | unavailable, data }` (guide §6.4):
not_yet = not published yet (lineups before the announcement), not_provided = the provider
has nothing for this match, unavailable = the lookup failed. Missing values are null.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import Field

from app.schemas.common import ApiModel
from app.schemas.match import CompetitionRef, MatchSummary
from app.schemas.standings import StandingRow

BlockStatus = Literal["available", "not_provided", "not_yet", "unavailable"]
Side = Literal["home", "away"]


class MatchInfo(ApiModel):
    match: MatchSummary
    round: str | None
    season_label: str
    # Provider wording and code, shown for rulings (e.g. "Technical loss" / AWD).
    status_long: str | None
    status_code: str
    # Match reviews are open (read publicly; members may write, chat 02) from kickoff to a
    # normal finish on the same match id (REV-001, `review_open`). Closed before kickoff,
    # for postponed/cancelled/abandoned matches and rulings (AWD/WO).
    reviews_available: bool
    # MAT-005: head-to-head and recent form only before kickoff (scheduled/postponed).
    head_to_head_available: bool
    # Video tab (2026-12-14): only for a normal finish (normal / aet / pen) while the video
    # switch (VIDEO_LINKS_ENABLED) is on, and only when a video can be shown (Codex N8); the
    # tab then reads GET /fixtures/{id}/video.
    video_available: bool = False
    # The video tab is drawn (dimmed when `video_available` is false) while the switch is on
    # (2026-12-22 user decision: a disabled tab instead of none, Codex N3).
    video_tab_shown: bool = False
    # Video screen without consent buttons (VIDEO_DIRECT_OPEN, from 2026-12-30).
    video_direct_open: bool = False


class UpdatedMeta(ApiModel):
    updated_at: datetime | None


class MatchInfoResponse(ApiModel):
    data: MatchInfo
    # updatedAt: last provider confirmation of the match (schedule or live sync).
    meta: UpdatedMeta


class MatchEvent(ApiModel):
    elapsed: int | None
    extra: int | None
    side: Side | None
    type: Literal["goal", "card", "subst", "var", "other"]
    # Provider detail, e.g. "Normal Goal", "Own Goal", "Yellow Card", "Goal cancelled".
    detail: str | None
    # Goal/card: the player. Substitution: the player going off.
    player: str | None
    # Goal: the assist. Substitution: the player coming on.
    assist: str | None
    # A kick of the penalty shootout, not of the match: its minute is only the provider's order.
    shootout: bool = False


class EventsBlock(ApiModel):
    status: BlockStatus
    data: list[MatchEvent] | None


class StatRow(ApiModel):
    # Provider statistic type, e.g. "Ball Possession", "Total Shots".
    key: str
    home: float | None
    away: float | None
    percent: bool


class StatisticsBlock(ApiModel):
    status: BlockStatus
    data: list[StatRow] | None


# A lineup player's part in the match, decided by the server (`lineup_facts`): not_started =
# before kickoff, starter = in the starting eleven. Substitutes: played = came on, waiting =
# live and not on yet, unused = confirmed not used, unknown = the record cannot tell.
Participation = Literal["not_started", "starter", "played", "waiting", "unused", "unknown"]
PlayerEventKind = Literal["goal", "own_goal", "assist", "yellow", "red", "sub_in", "sub_out"]


class PlayerEvent(ApiModel):
    kind: PlayerEventKind
    # Null when the provider gave no minute; stoppage time apart (90 + 2), never added up.
    elapsed: int | None
    extra: int | None


class PlayerMatchStats(ApiModel):
    """This match's numbers; null = not confirmed (never shown as 0). Own goals and shootout
    kicks are not counted as goals."""

    minutes: int | None
    rating: float | None
    goals: int | None
    assists: int | None
    yellow_cards: int | None
    red_cards: int | None
    captain: bool


NO_MATCH_STATS = PlayerMatchStats(
    minutes=None, rating=None, goals=None, assists=None, yellow_cards=None, red_cards=None,
    captain=False,
)


class LineupPlayer(ApiModel):
    # Provider player id. Null when the provider gave none (or 0, its "unknown"); such a
    # player is never matched by name.
    player_id: int | None
    number: int | None
    name: str
    # Provider position letter: G, D, M, F.
    position: str | None
    # Provider pitch slot "row:column" (row 1 = goalkeeper, column 1 = the team's left);
    # null for substitutes and when not provided. Checked on screen (`lineupGridOk`).
    grid: str | None
    participation: Participation
    # In the order they happened.
    events: list[PlayerEvent]
    stats: PlayerMatchStats


class KitColors(ApiModel):
    """Provider outfield shirt colours as "#rrggbb" (the goalkeeper wears the same, user
    decision 2026-12-06). Missing or malformed values are null."""

    primary: str
    number: str | None
    border: str | None


class TeamLineup(ApiModel):
    side: Side
    formation: str | None
    # Confirmed Korean name by coach id, else the provider's name.
    coach: str | None
    # The match's own colour, else the team's latest stored one at the same venue side this
    # season; null when there is none: the screen picks a default.
    colors: KitColors | None
    start_xi: list[LineupPlayer]
    substitutes: list[LineupPlayer]


class LineupsBlock(ApiModel):
    status: BlockStatus
    data: list[TeamLineup] | None
    refresh_failed: bool = False


class PlayerRating(ApiModel):
    player_id: int | None
    name: str
    photo_url: str | None
    side: Side
    # Provider match rating (not a member rating); null when not provided.
    rating: float | None
    # Provider player statistics for the lineup icons (joined by `player_id`).
    minutes: int | None
    goals: int
    assists: int
    yellow_cards: int
    red_cards: int
    captain: bool


class PlayersBlock(ApiModel):
    status: BlockStatus
    data: list[PlayerRating] | None


class MatchRecords(ApiModel):
    events: EventsBlock
    statistics: StatisticsBlock
    lineups: LineupsBlock
    players: PlayersBlock


class MatchRecordsResponse(ApiModel):
    data: MatchRecords
    # updatedAt: last successful provider fetch of the detail blocks (null = never).
    meta: UpdatedMeta


class SeasonRecordLine(ApiModel):
    # A competition of ours, or the provider's league (name as given, no Korean name).
    competition: CompetitionRef
    appearances: int | None
    goals: int | None
    assists: int | None
    # The provider's rating of this competition (null = not rated).
    rating: Decimal | None


class PlayerSeasonData(ApiModel):
    """A lineup player's season with the team of this match (04 player window)."""

    # available, or why there is no line: the team / the player has no record in a collected
    # season, or the team's season was not collected yet. A failed read is an error answer.
    status: Literal["available", "no_team_records", "no_player_records", "not_collected"]
    season_label: str
    competitions: list[SeasonRecordLine]
    # Some competition the team has played has no record yet: only what is given is listed, and
    # with no_player_records the player has none in the others. With no_team_records nothing is
    # stored at all although the team has played.
    partial: bool


class PlayerSeasonResponse(ApiModel):
    data: PlayerSeasonData
    # updatedAt: the oldest successful collection among the lines given (null without lines).
    meta: UpdatedMeta


class PastMeeting(ApiModel):
    kickoff_date_kst: date
    competition: str
    home_name: str
    away_name: str
    # True when this meeting's home team is the current match's home team.
    home_is_current_home: bool
    score_home: int | None
    score_away: int | None
    penalty_home: int | None
    penalty_away: int | None


class MeetingSummary(ApiModel):
    # From the current match's point of view.
    home_wins: int
    draws: int
    away_wins: int


class MeetingsBlock(ApiModel):
    status: BlockStatus
    data: list[PastMeeting] | None = Field(max_length=5)
    summary: MeetingSummary | None


class FormMatch(ApiModel):
    kickoff_date_kst: date
    competition: str
    opponent_name: str
    venue: Side
    goals_for: int | None
    goals_against: int | None
    result: Literal["W", "D", "L"]


class FormBlock(ApiModel):
    status: BlockStatus
    data: list[FormMatch] | None = Field(max_length=5)


class HeadToHead(ApiModel):
    meetings: MeetingsBlock
    home_form: FormBlock
    away_form: FormBlock


class HeadToHeadResponse(ApiModel):
    data: HeadToHead
    meta: UpdatedMeta


class ContextResult(ApiModel):
    """One recent official result of a team beside a match (10 SEO §7.2)."""

    fixture_id: int
    # False = the service has no page for it (a competition it does not cover): no link.
    page_available: bool
    kickoff_date_kst: date
    competition: str
    opponent_name: str
    venue: Side
    goals_for: int
    goals_against: int
    result: Literal["W", "D", "L"]


class TeamContext(ApiModel):
    # Newest first.
    recent: list[ContextResult] = Field(max_length=5)
    next: MatchSummary | None


class MatchTable(ApiModel):
    league: CompetitionRef
    season: int
    season_label: str
    # The match's teams only, by rank.
    rows: list[StandingRow] = Field(min_length=1, max_length=2)


class MatchContext(ApiModel):
    home: TeamContext
    away: TeamContext
    # Null: the competition has no table, or it is not stored.
    table: MatchTable | None


class MatchContextResponse(ApiModel):
    data: MatchContext


class ReviewItem(ApiModel):
    id: int
    # The author's nickname (`users.nickname`, chat 02).
    author_nickname: str | None
    # Text review: 1-300 characters, no star rating (REV, 04 개선).
    body: str
    likes: int
    dislikes: int
    created_at: datetime
    updated_at: datetime
    # For the signed-in viewer (chat 02): their own review (edit/delete, no reacting) and
    # their reaction (1 like, -1 dislike). Guests: false / null.
    mine: bool = False
    my_reaction: Literal[1, -1] | None = None
    # Why the viewer's own review is hidden until the operator looks at it; null = public.
    hold_reason: str | None = None
    # Hidden for someone's rights request: other words do not make it public.
    hold_by_request: bool = False
    # Sent back by the operator, who may only act on the text that is on screen.
    version: int


class ReviewWrite(ApiModel):
    """REV-002·003: 1-300 characters and not only spaces (checked in the service)."""

    body: str = Field(max_length=2000)


class ReviewReactionWrite(ApiModel):
    value: Literal[1, -1]


class ReviewResponse(ApiModel):
    data: ReviewItem


class MyReview(ApiModel):
    """A member's own review for my page (MY, chat 09): the match, the text, the counts,
    when it was written and — only if it was changed afterwards — when it was edited."""

    id: int
    match: MatchSummary
    body: str
    likes: int
    dislikes: int
    created_at: datetime
    edited_at: datetime | None
    hold_reason: str | None
    hold_by_request: bool


class MyReviewsResponse(ApiModel):
    data: list[MyReview]


class ReviewRemovalItem(ApiModel):
    """A review the operator deleted (terms 제8조 제5항): never its text."""

    id: int
    match: MatchSummary
    reason: str
    removed_at: datetime
    seen: bool


class ReviewRemovalsResponse(ApiModel):
    data: list[ReviewRemovalItem]


class ReviewRemovalsSeen(ApiModel):
    ids: list[int] = Field(min_length=1, max_length=100)


class ReviewSummary(ApiModel):
    # Valid reviews of the match (one per member). No average is computed (REV-004).
    count: int
    # Hidden or deleted after a rights request (terms 제8조 제8항): the number only.
    by_request: int


class ReviewList(ApiModel):
    summary: ReviewSummary
    items: list[ReviewItem]
    # The signed-in viewer's own review while it is hidden (not in `items` or the count).
    held: ReviewItem | None


class ReviewListResponse(ApiModel):
    data: ReviewList
    meta: dict[str, object] = Field(default_factory=dict)


class MatchVideo(ApiModel):
    """The official video chosen for a match (domestic Korean highlights first)."""

    video_id: str
    title: str
    kind: Literal["highlight", "key_moments"]
    channel_title: str
    language: str
    # Official page on youtube.com (always given; the only way when `playable` is false).
    url: str
    # The embedded player may be loaded: the player switch is on and the video allows it.
    playable: bool


class MatchVideoData(ApiModel):
    video: MatchVideo | None


class MatchVideoResponse(ApiModel):
    data: MatchVideoData
