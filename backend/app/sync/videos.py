"""Official match videos from YouTube channels (chat 04, 2026-12-14).

Every hour at :43 (minutes no other job uses on the hour):
1. each channel with `collect`: one page of its uploads (playlistItems.list, 1 unit);
2. the new videos' states and titles (videos.list, 1 unit per 50) -> linked / pending / held;
3. pending videos (their match was not finished) are decided again from the stored title;
4. linked and unavailable videos are confirmed again once a day (videos.list): deleted or
   private -> the row is deleted; not playable in Korea -> unavailable (the next candidate
   is shown); a failed lookup keeps everything as it is;
5. rows not confirmed for 30 days and held rows older than 30 days are deleted (YouTube
   developer policy III.E.4).

Units are counted per Pacific day (the provider's reset) from this job's sync_runs
(`params.units`) plus the running run; the run stops before going over YOUTUBE_DAILY_UNIT_LIMIT.
Every request is preceded by the runner's ownership check (OwnershipLost).
"""

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models.fixture import Fixture
from app.models.name_ko import TeamNameKo
from app.models.reference import Team, TeamAlias
from app.models.sync_run import SyncRun
from app.models.video import VideoCandidate, VideoChannel
from app.providers.youtube import (
    VideoState,
    YouTubeClient,
    YouTubeError,
    YouTubeStopped,
    YouTubeTransient,
)
from app.services.match_videos import (
    AFTER_MATCH,
    EXTRA_ALIASES,
    MATCH_SPAN,
    ChannelRef,
    Decision,
    FixtureRef,
    TeamIndex,
    decide,
)
from app.sync.registry import JobContext, JobPartialFailure, register_job

logger = logging.getLogger(__name__)
PACIFIC = ZoneInfo("America/Los_Angeles")
UNITS = "units"
RECHECK_AFTER = timedelta(hours=20)
KEEP_FOR = timedelta(days=30)
PENDING_FOR = timedelta(days=3)
DESCRIPTION_LIMIT = 2000


class DailyUnitsReached(Exception):
    pass


def pacific_day_start(now: datetime) -> datetime:
    return now.astimezone(PACIFIC).replace(hour=0, minute=0, second=0, microsecond=0)


def units_used_today(session: Session, now: datetime) -> int:
    rows = session.execute(
        select(SyncRun.params[UNITS]).where(
            SyncRun.job == "videos", SyncRun.started_at >= pacific_day_start(now)
        )
    ).scalars()
    return sum(int(value) for value in rows if isinstance(value, int))


def spend_guard(used_before: int, client_units: Callable[[], int]) -> Callable[[int], None]:
    def check(units: int) -> None:
        if used_before + client_units() + units > settings.youtube_daily_unit_limit:
            raise DailyUnitsReached(
                f"daily unit limit {settings.youtube_daily_unit_limit} "
                f"({used_before + client_units()} used today, Pacific)"
            )

    return check


def team_names(session: Session, team_ids: Iterable[int]) -> list[tuple[str, int]]:
    """Every name a title may use for these teams: English and Korean names, unambiguous
    aliases (search and news) and the extra broadcaster short names."""
    ids = set(team_ids)
    if not ids:
        return []
    names: list[tuple[str, int]] = []
    for team in session.scalars(select(Team).where(Team.id.in_(ids))):
        names += [(team.name_en, team.id)] + ([(team.name_ko, team.id)] if team.name_ko else [])
    for row in session.scalars(select(TeamNameKo).where(TeamNameKo.team_id.in_(ids))):
        if row.name_ko:
            names.append((row.name_ko, row.team_id))
    for alias in session.scalars(
        select(TeamAlias).where(TeamAlias.team_id.in_(ids), TeamAlias.ambiguous.is_(False))
    ):
        names.append((alias.alias, alias.team_id))
    for team_id in ids:
        names += [(name, team_id) for name in EXTRA_ALIASES.get(team_id, ())]
    return names


def fixtures_around(session: Session, start: datetime, end: datetime) -> list[FixtureRef]:
    """Stored matches that an upload between `start` and `end` may show."""
    rows = session.scalars(
        select(Fixture).where(
            Fixture.kickoff_at >= start - MATCH_SPAN - AFTER_MATCH, Fixture.kickoff_at <= end
        )
    )
    return [
        FixtureRef(
            f.id,
            f.competition_id,
            f.season,
            f.round,
            f.kickoff_at,
            f.status,
            f.finish_type,
            f.home_team_id,
            f.away_team_id,
        )
        for f in rows
    ]


class Matcher:
    """Decisions for uploads of a time range, with the names of every team playing in it."""

    def __init__(self, session: Session, start: datetime, end: datetime) -> None:
        self.fixtures = fixtures_around(session, start, end)
        teams = {t for f in self.fixtures for t in (f.home_team_id, f.away_team_id)}
        self.index = TeamIndex(team_names(session, teams))

    def decide(self, title: str, published_at: datetime | None, channel: ChannelRef) -> Decision:
        return decide(title, published_at, channel, self.fixtures, self.index)


def channel_ref(channel: VideoChannel) -> ChannelRef:
    return ChannelRef(channel.channel_id, channel.tier, frozenset(channel.competition_ids))


def _playable(state: VideoState) -> bool:
    return state.privacy == "public" and state.plays_in_korea


def candidate_row(state: VideoState, decision: Decision, now: datetime) -> VideoCandidate:
    linked = decision.state == "linked"
    return VideoCandidate(
        video_id=state.video_id,
        channel_id=state.channel_id,
        title=state.title,
        description=state.description[:DESCRIPTION_LIMIT],
        published_at=state.published_at,
        kind=decision.kind,
        fixture_id=decision.fixture_id,
        state="unavailable" if linked and not _playable(state) else decision.state,
        hold_reason=decision.hold_reason,
        privacy=state.privacy,
        embeddable=state.embeddable,
        plays_in_korea=state.plays_in_korea,
        first_seen_at=now,
        checked_at=now,
    )


def _new_uploads(
    client: YouTubeClient, channels: Sequence[VideoChannel], known: set[str], now: datetime
) -> tuple[dict[str, VideoChannel], list[str]]:
    """New uploads of the last 51 hours (older ones can no longer be linked: not fetched)."""
    found: dict[str, VideoChannel] = {}
    failed: list[str] = []
    for channel in channels:
        try:
            uploads, _ = client.uploads(channel.uploads_playlist_id)
        except YouTubeStopped:
            raise
        except YouTubeError as exc:
            logger.warning("video uploads failed for %s: %s", channel.channel_id, exc)
            failed.append(channel.channel_id)
            continue
        for upload in uploads:
            recent = upload.published_at is None or (
                upload.published_at >= now - MATCH_SPAN - AFTER_MATCH
            )
            if recent and upload.video_id not in known:
                found[upload.video_id] = channel
    return found, failed


def apply_check(row: VideoCandidate, state: VideoState | None, now: datetime) -> bool:
    """Update a linked / unavailable row from a fresh videos.list answer. True: delete the row
    (deleted or private video: its data goes, the next candidate or none is shown)."""
    if state is None:
        return True
    row.title, row.privacy = state.title, state.privacy
    row.embeddable, row.plays_in_korea = state.embeddable, state.plays_in_korea
    row.checked_at = now
    row.state = "linked" if _playable(state) and row.fixture_id is not None else "unavailable"
    return False


def _recheck(session: Session, client: YouTubeClient, now: datetime) -> None:
    rows = list(
        session.scalars(
            select(VideoCandidate)
            .where(
                VideoCandidate.state.in_(("linked", "unavailable")),
                VideoCandidate.removed.is_(False),
                VideoCandidate.checked_at < now - RECHECK_AFTER,
            )
            .order_by(VideoCandidate.checked_at)
            .limit(500)
        )
    )
    for start in range(0, len(rows), 50):
        batch = rows[start : start + 50]
        try:
            states = client.videos([r.video_id for r in batch])
        except YouTubeStopped:
            raise
        except YouTubeError as exc:
            # A failed lookup proves nothing: every link stays as it is (2026-12-14 rule).
            logger.warning("video recheck kept as is: %s", exc)
            return
        for row in batch:
            if apply_check(row, states.get(row.video_id), now):
                session.delete(row)


def _redecide_pending(session: Session, now: datetime) -> None:
    rows = list(session.scalars(select(VideoCandidate).where(VideoCandidate.state == "pending")))
    if not rows:
        return
    times = [r.published_at for r in rows if r.published_at]
    matcher = Matcher(session, min(times, default=now), max(times, default=now))
    for row in rows:
        channel = session.get(VideoChannel, row.channel_id)
        decision = matcher.decide(row.title, row.published_at, channel_ref(channel))
        if decision.state == "pending" and row.first_seen_at < now - PENDING_FOR:
            decision = Decision("held", None, decision.kind, "match_not_finished")
        row.state, row.fixture_id = decision.state, decision.fixture_id
        row.kind, row.hold_reason = decision.kind, decision.hold_reason
        if decision.state == "linked" and not (row.privacy == "public" and row.plays_in_korea):
            row.state = "unavailable"


def purge_expired(session: Session, now: datetime) -> int:
    result = session.execute(
        delete(VideoCandidate).where(
            or_(
                VideoCandidate.checked_at < now - KEEP_FOR,
                (VideoCandidate.state.in_(("held", "pending")))
                & (VideoCandidate.first_seen_at < now - KEEP_FOR),
            )
        )
    )
    return result.rowcount or 0


def _ready(session: Session, params: Mapping[str, Any]) -> bool:
    """Precheck: no run (and no failure row every hour) until the server has a YouTube key
    and at least one registered channel to read."""
    if not settings.youtube_api_key.get_secret_value():
        return False
    return (
        session.scalar(
            select(VideoChannel.channel_id).where(VideoChannel.collect.is_(True)).limit(1)
        )
        is not None
    )


@register_job(
    "videos",
    description="Official match videos: new uploads of the YouTube channels, daily re-check",
    schedule={"trigger": "cron", "minute": 43},
    precheck=_ready,
)
def sync_videos(ctx: JobContext) -> None:
    session = ctx.session
    now = datetime.now(UTC)
    purged = purge_expired(session, now)
    channels = list(session.scalars(select(VideoChannel).where(VideoChannel.collect.is_(True))))
    used = units_used_today(session, now)
    client = YouTubeClient()
    client.before_request = ctx.guard
    client.before_spend = spend_guard(used, lambda: client.request_count)
    failed: list[str] = []
    stopped: str | None = None
    try:
        known = set(session.scalars(select(VideoCandidate.video_id)))
        found, failed = _new_uploads(client, channels, known, now)
        states = client.videos_in_batches(found)
        times = [s.published_at for s in states.values() if s.published_at]
        if states:
            matcher = Matcher(session, min(times, default=now), max(times, default=now))
            for video_id, state in states.items():
                channel = found[video_id]
                if state.channel_id != channel.channel_id:
                    continue  # a playlist item from another channel is never ours to link
                session.add(
                    candidate_row(
                        state,
                        matcher.decide(state.title, state.published_at, channel_ref(channel)),
                        now,
                    )
                )
        _redecide_pending(session, now)
        session.flush()

        _recheck(session, client, now)
    except DailyUnitsReached as exc:
        stopped = str(exc)
    except YouTubeStopped as exc:
        stopped = str(exc)
    except YouTubeTransient as exc:
        failed.append(f"videos ({exc})")
    finally:
        ctx.recorded[UNITS] = client.request_count
        ctx.other_api_requests = client.request_count
        client.close()
    session.commit()
    logger.info("videos: %d units, %d purged", client.request_count, purged)
    if stopped:
        raise JobPartialFailure(f"stopped: {stopped}")
    if failed:
        raise JobPartialFailure(f"failed channels: {', '.join(failed)}")
