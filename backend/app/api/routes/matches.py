"""Match detail APIs (chat 04, MAT-001~005, REV-004).

Each area has its own endpoint so one failing area never hides the others (MAT-004
"해당 영역만 오류·재시도"). Records and head-to-head are read from the database and fetched
from the provider at most once when missing (guide §6.5 요청 시 보충); concurrent requests
for the same match wait for that single fetch.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status
from sqlalchemy.orm import Session

from app.api.auth import MaybeMember, Member
from app.api.errors import ApiError
from app.config import settings
from app.db.session import get_db
from app.models.fixture import Fixture
from app.models.reference import Competition, Team
from app.providers.api_football import view_client
from app.schemas.match import CompetitionRef
from app.schemas.match_detail import (
    HeadToHeadResponse,
    MatchContextResponse,
    MatchInfo,
    MatchInfoResponse,
    MatchRecordsResponse,
    MatchVideoData,
    MatchVideoResponse,
    PlayerSeasonData,
    PlayerSeasonResponse,
    ReviewListResponse,
    ReviewResponse,
    ReviewWrite,
    SeasonRecordLine,
    UpdatedMeta,
)
from app.seed.competitions import season_label
from app.services.fixtures import to_summary
from app.services.head_to_head import ensure_form, ensure_meetings, read_head_to_head
from app.services.match_context import read_context
from app.services.match_detail import BEFORE_KICKOFF, ensure_records, read_records
from app.services.match_videos import video_tab_open, video_tab_shown
from app.services.player_season import lineup_team_of, read_player_season
from app.services.reference import competition_ref, team_detail_lookup
from app.services.reviews import ReviewSort, create_review, list_reviews, review_open
from app.services.video_read import published_video

router = APIRouter(prefix="/fixtures", tags=["matches"])
Db = Annotated[Session, Depends(get_db)]
FixtureId = Annotated[int, Path(gt=0, description="Match (fixture) id")]
PlayerId = Annotated[int, Path(gt=0, description="Provider player id")]

NOT_FOUND = "경기를 찾을 수 없습니다. 경기 목록에서 다시 선택해 주세요."


def _fixture(db: Session, fixture_id: int) -> Fixture:
    fixture = db.get(Fixture, fixture_id)
    competition = fixture and db.get(Competition, fixture.competition_id)
    if fixture is None or competition is None or not competition.active:
        # An unknown id is never answered with another match (MAT-001).
        raise ApiError(404, "NOT_FOUND", NOT_FOUND)
    return fixture


@router.get("/{fixture_id}")
def read_match(db: Db, fixture_id: FixtureId) -> MatchInfoResponse:
    fixture = _fixture(db, fixture_id)
    competition = db.get(Competition, fixture.competition_id)
    home, away = db.get(Team, fixture.home_team_id), db.get(Team, fixture.away_team_id)
    summary = to_summary(fixture, competition, home, away, team_detail_lookup(db))
    return MatchInfoResponse(
        data=MatchInfo(
            match=summary,
            round=fixture.round,
            season_label=season_label(fixture.season),
            status_long=fixture.status_long_raw,
            status_code=fixture.status_short_raw,
            reviews_available=review_open(fixture),
            head_to_head_available=fixture.status in BEFORE_KICKOFF,
            # The tab opens only when a video can be shown (Codex N8); otherwise it is dimmed.
            video_available=video_tab_open(
                fixture.status, fixture.finish_type, settings.video_links_enabled
            )
            and published_video(db, fixture.id) is not None,
            video_tab_shown=video_tab_shown(fixture.status, settings.video_links_enabled),
            video_direct_open=settings.video_direct_open,
        ),
        meta=UpdatedMeta(updated_at=fixture.synced_at),
    )


@router.get("/{fixture_id}/detail")
def read_match_records(db: Db, fixture_id: FixtureId) -> MatchRecordsResponse:
    """Timeline, team statistics, lineups and provider player ratings (MAT-002·004)."""
    fixture = _fixture(db, fixture_id)
    ensure_records(db, fixture, datetime.now(UTC), view_client)
    records, fetched_at = read_records(db, _fixture(db, fixture_id))
    return MatchRecordsResponse(data=records, meta=UpdatedMeta(updated_at=fetched_at))


@router.get("/{fixture_id}/players/{player_id}/season")
def read_lineup_player_season(
    db: Db, fixture_id: FixtureId, player_id: PlayerId
) -> PlayerSeasonResponse:
    """Season records of a player of this match's lineups, with the team of this match and in
    its season. Stored records only, never the provider; any other player is 404."""
    fixture = _fixture(db, fixture_id)
    team_id = lineup_team_of(db, fixture, player_id)
    if team_id is None:
        raise ApiError(404, "NOT_FOUND", "이 경기 라인업에 없는 선수입니다.")
    season = read_player_season(db, team_id, fixture.season, player_id)
    return PlayerSeasonResponse(
        data=PlayerSeasonData(
            status=season.status,
            season_label=season_label(fixture.season),
            competitions=[
                SeasonRecordLine(
                    competition=competition_ref(line.competition)
                    if line.competition
                    else CompetitionRef(id=line.league_id, name_ko=None, short_name=line.name),
                    appearances=line.appearances,
                    goals=line.goals,
                    assists=line.assists,
                    rating=line.rating,
                )
                for line in season.lines
            ],
            partial=season.partial,
        ),
        meta=UpdatedMeta(updated_at=season.updated_at),
    )


@router.get("/{fixture_id}/video")
def read_match_video(db: Db, fixture_id: FixtureId) -> MatchVideoResponse:
    """Official match video (2026-12-14): stored links only, no request to YouTube. 404 while
    the video switch is off or the match has no video tab (not a normal finish)."""
    fixture = _fixture(db, fixture_id)
    if not video_tab_open(fixture.status, fixture.finish_type, settings.video_links_enabled):
        raise ApiError(404, "NOT_FOUND", "이 경기는 영상을 제공하지 않습니다.")
    return MatchVideoResponse(data=MatchVideoData(video=published_video(db, fixture.id)))


@router.get("/{fixture_id}/head-to-head")
def read_match_head_to_head(db: Db, fixture_id: FixtureId) -> HeadToHeadResponse:
    """Last official meetings and both teams' recent form, before kickoff only (MAT-005)."""
    fixture = _fixture(db, fixture_id)
    if fixture.status not in BEFORE_KICKOFF:
        raise ApiError(409, "CONFLICT", "상대 전적은 경기 시작 전에만 제공합니다.")
    now = datetime.now(UTC)
    home_id, away_id = fixture.home_team_id, fixture.away_team_id
    ensure_meetings(db, fixture, now, view_client)
    ensure_form(db, home_id, now, view_client)
    ensure_form(db, away_id, now, view_client)
    data, fetched_at = read_head_to_head(db, _fixture(db, fixture_id))
    return HeadToHeadResponse(data=data, meta=UpdatedMeta(updated_at=fetched_at))


@router.get("/{fixture_id}/context")
def read_match_context(db: Db, fixture_id: FixtureId) -> MatchContextResponse:
    """Both teams' recent official results, places in the match's table and next matches, for a
    match in any state (10 SEO §7.2). Stored data only, never the provider."""
    return MatchContextResponse(data=read_context(db, _fixture(db, fixture_id)))


@router.get("/{fixture_id}/reviews")
def read_match_reviews(
    db: Db,
    fixture_id: FixtureId,
    viewer: MaybeMember,
    sort: Annotated[ReviewSort, Query()] = "popular",
) -> ReviewListResponse:
    """Public text reviews and their count, live or normally finished (REV-001·004). For a
    signed-in member each item also says whether it is theirs and their reaction."""
    fixture = _fixture(db, fixture_id)
    if not review_open(fixture):
        raise ApiError(409, "CONFLICT", "이 경기는 경기 평가를 제공하지 않습니다.")
    return ReviewListResponse(
        data=list_reviews(db, fixture_id, sort, viewer.id if viewer else None)
    )


@router.post("/{fixture_id}/reviews", status_code=status.HTTP_201_CREATED)
def write_review(
    db: Db, fixture_id: FixtureId, payload: ReviewWrite, user: Member
) -> ReviewResponse:
    """REV-002: one review per member and match (409 REVIEW_EXISTS), only while open (409
    CONFLICT), 1-300 characters and not only spaces (422)."""
    _fixture(db, fixture_id)
    return ReviewResponse(data=create_review(db, user.id, fixture_id, payload.body))
