"""Official match videos from YouTube channels (chat 04, 2026-12-14).

Every hour at :43 (minutes no other job uses on the hour):
1. each channel with `collect`: its uploads, newest first, page by page (playlistItems.list,
   1 unit a page) back to an hour before the last upload read without a gap
   (`scanned_through`, Codex R6·S4) or 99 hours, until a whole page is older; at most
   MAX_PAGES pages, a longer list carries on from `scan_token` in the next run; the point
   moves only when the pages and the new videos' states were all read. A video missing from
   a valid videos.list answer (private, deleted) is asked again for 99 hours (`unresolved`);
2. the new videos' states and titles (videos.list, 1 unit per 50) -> linked / pending / held;
3. pending videos (their match was not finished) are decided again from the stored title;
4. linked and unavailable videos are confirmed again (videos.list) — uploads of the last 7
   days every day, older ones every 7 days (Codex N3: spread, well inside the 30 days):
   deleted or private -> the row is deleted; not playable in Korea -> unavailable (the next
   candidate is shown); a changed title is decided again; a failed lookup keeps everything
   as it is and marks the run failed;
5. every stored channel (collecting or not) is confirmed again every 7 days (channels.list,
   `confirmed_at`, first in the run); a channel missing from a valid answer is deleted with
   its videos at once (Codex R3·S3); the re-check of step 4 runs right after it, before new
   uploads are read (S6: the re-check is never starved of units);
6. rows not confirmed for 30 days and held rows older than 30 days are deleted (YouTube
   developer policy III.E.4), so is a channel not confirmed for 30 days with its videos (id,
   title and uploads list all came from the API; `register` makes it again from the seed) —
   also when the key is missing (the run then only purges), and the match page never shows
   a row or channel not confirmed for 30 days.

Every request first passes the runner's ownership check (OwnershipLost) and reserves its unit
in the shared Pacific-day count (services/youtube_units.py, Codex N4).
"""

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import String, delete, literal_column, or_, select, update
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
    YouTubePageTokenInvalid,
    YouTubeStopped,
)
from app.seed.video_channels import OWN_SUPER_CUPS, ROUND_HEADLINE_HANDLES, SEASON_COMPETITIONS
from app.services.match_videos import (
    AFTER_MATCH,
    EXTRA_ALIASES,
    HISTORY,
    MATCH_SPAN,
    ChannelRef,
    Decision,
    FixtureRef,
    TeamIndex,
    decide,
)
from app.services.youtube_units import DailyUnitsReached, UnitBudget
from app.sync.registry import JobContext, JobPartialFailure, register_job

logger = logging.getLogger(__name__)
UNITS = "units"
BACKFILL_JOB = "video_backfill"
# hold_reason of a backfilled video that fits its match and waits for the operator's approval.
REVIEW = "backfill_review"
RECENT = timedelta(days=7)
RECHECK_RECENT = timedelta(hours=20)
RECHECK_OLD = timedelta(days=7)
CHANNEL_RECHECK = timedelta(days=7)
KEEP_FOR = timedelta(days=30)
PENDING_FOR = timedelta(days=3)
RECHECK_ROWS = 500
MAX_PAGES = 5
# Unanswered upload ids kept per channel (the earliest first).
MAX_UNRESOLVED = 200
# Units the upload scan leaves for the next run's channel and link re-checks (Codex A3·S6).
RECHECK_SHARE = 100
SCAN_OVERLAP = timedelta(hours=1)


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


def _penalties(score: dict | None) -> tuple[int | None, int | None]:
    given = (score or {}).get("penalty") or {}
    return given.get("home"), given.get("away")


def fixtures_around(session: Session, start: datetime, end: datetime) -> list[FixtureRef]:
    """Stored matches that an upload between `start` and `end` may show, with the 60 days
    before and after them (the other meetings of the same teams: legs, replays)."""
    rows = session.scalars(
        select(Fixture).where(
            Fixture.kickoff_at >= start - MATCH_SPAN - AFTER_MATCH - HISTORY,
            Fixture.kickoff_at <= end + HISTORY,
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
            f.goals_home,
            f.goals_away,
            *_penalties(f.score),
        )
        for f in rows
    ]


class Matcher:
    """Decisions for uploads between `start` and `end`. The matches and names are read once;
    each video is decided with only those of its own upload time, so its result never depends
    on which other videos are decided with it (hourly run = `rematch`, Codex N2)."""

    def __init__(self, session: Session, start: datetime, end: datetime) -> None:
        self.fixtures = fixtures_around(session, start, end)
        self._names: dict[int, list[str]] = {}
        for name, team_id in team_names(session, _teams(self.fixtures, end)):
            self._names.setdefault(team_id, []).append(name)
        self._indexes: dict[frozenset[int], TeamIndex] = {}

    def decide(self, title: str, published_at: datetime | None, channel: ChannelRef) -> Decision:
        if published_at is None:
            return decide(title, None, channel, (), TeamIndex([]))
        first = published_at - MATCH_SPAN - AFTER_MATCH - HISTORY
        last = published_at + HISTORY
        fixtures = [f for f in self.fixtures if first <= f.kickoff_at <= last]
        # Names of teams that played up to this upload only: later matches are there to tell
        # legs apart, not to add names ("Derby" of a later cup tie).
        teams = _teams(fixtures, published_at)
        index = self._indexes.get(teams)
        if index is None:
            names = [(name, t) for t in sorted(teams) for name in self._names.get(t, ())]
            index = self._indexes[teams] = TeamIndex(names)
        return decide(title, published_at, channel, fixtures, index)


def _teams(fixtures: Iterable[FixtureRef], until: datetime) -> frozenset[int]:
    return frozenset(
        t for f in fixtures if f.kickoff_at <= until for t in (f.home_team_id, f.away_team_id)
    )


def channel_ref(channel: VideoChannel) -> ChannelRef:
    """The one rule of what a channel may be linked to: new uploads, renamed videos, `rematch`
    and the backfill all use it."""
    return ChannelRef(
        channel.channel_id,
        channel.tier,
        frozenset(channel.competition_ids),
        SEASON_COMPETITIONS.get(channel.handle or "", {}),
        round_headlines=(channel.handle or "") in ROUND_HEADLINE_HANDLES,
        own_super_cup=OWN_SUPER_CUPS.get(channel.handle or ""),
    )


def _playable(state: VideoState) -> bool:
    return state.privacy == "public" and state.plays_in_korea


def candidate_row(state: VideoState, decision: Decision, now: datetime) -> VideoCandidate:
    linked = decision.state == "linked"
    return VideoCandidate(
        video_id=state.video_id,
        channel_id=state.channel_id,
        title=state.title,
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


def _read_pages(
    client: YouTubeClient,
    playlist_id: str,
    token: str | None,
    keep_after: datetime,
    stop_at: datetime,
    found: list[str],
    undated: list[str],
) -> tuple[bool, str | None, datetime | None]:
    """Up to MAX_PAGES pages from `token`. Uploads after `keep_after` go to `found`, those
    without a time (private / deleted) to `undated`. Returns (reached, token to carry on from,
    newest upload time seen).

    Reached when the list ends, or a page's items all have a time at or before `stop_at` — one
    old item never stops the scan (Codex S4: the list is not strictly time-ordered). A page
    that is old but for undated items proves less: one more page is read, and the scan stops
    when that one has nothing new either (Codex N4). A new video further down than that is
    missed; reading on would cost every such channel MAX_PAGES units an hour."""
    newest: datetime | None = None
    quiet = False  # the page before had old items, undated ones and nothing new
    for _ in range(MAX_PAGES):
        uploads, token = client.uploads(playlist_id, token)
        dated = [u.published_at for u in uploads if u.published_at is not None]
        for upload in uploads:
            if upload.published_at is None:
                undated.append(upload.video_id)
            elif upload.published_at > keep_after:
                found.append(upload.video_id)
        if dated:
            newest = max(newest or dated[0], *dated)
        nothing_new = all(t <= stop_at for t in dated)
        if token is None or (
            nothing_new and (quiet or (bool(dated) and len(dated) == len(uploads)))
        ):
            return True, None, newest
        quiet = nothing_new and bool(dated)
    return False, token, newest


@dataclass(frozen=True)
class Scan:
    uploads: list[str]
    undated: list[str]  # private / deleted when listed: no time, no state expected yet
    point: datetime | None  # new scan point; None: the point stays
    token: str | None  # page to carry on from next run
    head: datetime | None  # newest upload seen while a carry-on is open


def _scan_channel(client: YouTubeClient, channel: VideoChannel, now: datetime) -> Scan:
    """Uploads after the channel's scan point less an hour (re-read and de-duplicated by id:
    same-time and late-listed uploads are not lost), never before the 99-hour window (older
    ones can no longer be linked). A run stopped by the page cap keeps the point and leaves its
    token and the newest time it saw (`scan_head`); the next run reads the newest pages only
    down to that head, then carries on down from the token to the point (Codex S4). Raises
    YouTubeError when a page fails (nothing moves)."""
    window = now - MATCH_SPAN - AFTER_MATCH
    floor = window
    if channel.scanned_through is not None:
        floor = max(window, channel.scanned_through - SCAN_OVERLAP)
    open_head = channel.scan_head if channel.scan_token else None
    found: list[str] = []
    undated: list[str] = []
    playlist = channel.uploads_playlist_id
    top_stop = max(floor, open_head) if open_head else floor
    reached, token, newest = _read_pages(client, playlist, None, floor, top_stop, found, undated)
    head = max((t for t in (newest, open_head) if t is not None), default=None)
    if not reached:
        logger.warning("video uploads of %s: page cap reached", channel.channel_id)
        return Scan(found, undated, None, token, head)
    if channel.scan_token:
        try:
            reached, token, _ = _read_pages(
                client, playlist, channel.scan_token, floor, floor, found, undated
            )
        except YouTubePageTokenInvalid:
            # The saved page is gone: drop it and keep the point, so the next run reads down
            # from the newest page to the point again (Codex A2).
            logger.warning("video uploads of %s: saved page token expired", channel.channel_id)
            return Scan(found, undated, None, None, None)
        if not reached:
            return Scan(found, undated, None, token, head)
    return Scan(found, undated, head or channel.scanned_through or now, None, None)


def _new_uploads(
    client: YouTubeClient, channels: Sequence[VideoChannel], known: set[str], now: datetime
) -> tuple[dict[str, list[VideoChannel]], list[str], dict[str, "Scan"]]:
    """New uploads with every channel that listed them, the channels that failed and each
    scanned channel's new scan point and carry-on token (stored by the caller once the videos
    are stored). New undated uploads are queried only if their first-seen time can be kept."""
    found: dict[str, list[VideoChannel]] = {}
    failed: list[str] = []
    points: dict[str, Scan] = {}
    for channel in channels:
        try:
            scan = _scan_channel(client, channel, now)
        except YouTubeStopped:
            raise
        except YouTubeError as exc:
            logger.warning("video uploads failed for %s: %s", channel.channel_id, exc)
            failed.append(channel.channel_id)
            continue
        kept = {v: seen for v, seen in _kept_unresolved(channel, now).items() if v not in known}
        dated = dict.fromkeys(v for v in scan.uploads if v not in known)
        # Keep room for dated uploads first. An undated ID that cannot be remembered would
        # otherwise be treated as new on every scan, even after its retry window.
        slots = max(0, MAX_UNRESOLVED - len(kept.keys() | dated.keys()))
        undated = dict.fromkeys(v for v in scan.undated if v not in known)
        new_undated = [v for v in undated if v not in kept]
        retry = [v for v in undated if v in kept and _still_asked(kept[v], now)]
        for video_id in dict.fromkeys([*dated, *retry, *new_undated[:slots]]):
            found.setdefault(video_id, []).append(channel)
        points[channel.channel_id] = scan
    return found, failed, points


def apply_check(
    row: VideoCandidate,
    state: VideoState | None,
    now: datetime,
    redecide: Callable[[str], Decision] | None = None,
) -> bool:
    """Update a linked / unavailable row from a fresh videos.list answer. True: delete the row
    (deleted or private video: its data goes, the next candidate or none is shown). A changed
    title is decided again (`redecide`): a preview renamed into another match moves or is held."""
    if state is None or state.privacy == "private":
        return True
    if state.title != row.title and redecide is not None:
        decision = redecide(state.title)
        row.fixture_id, row.kind, row.hold_reason = (
            decision.fixture_id,
            decision.kind,
            decision.hold_reason,
        )
        row.state = decision.state
    row.title, row.privacy = state.title, state.privacy
    row.embeddable, row.plays_in_korea = state.embeddable, state.plays_in_korea
    row.checked_at = now
    if row.state in ("linked", "unavailable"):
        row.state = "linked" if _playable(state) and row.fixture_id is not None else "unavailable"
    return False


def recheck_due(now: datetime):
    """Rows to confirm now: recent uploads after 20 hours, older ones after 7 days."""
    return (
        VideoCandidate.state.in_(("linked", "unavailable")),
        VideoCandidate.removed.is_(False),
        or_(
            VideoCandidate.checked_at < now - RECHECK_OLD,
            (VideoCandidate.published_at >= now - RECENT)
            & (VideoCandidate.checked_at < now - RECHECK_RECENT),
        ),
    )


def _recheck(session: Session, client: YouTubeClient, now: datetime) -> str | None:
    """Confirm due rows again. Returns the failure (the rows stay as they were) or None."""
    rows = list(
        session.scalars(
            select(VideoCandidate)
            .where(*recheck_due(now))
            .order_by(VideoCandidate.checked_at)
            .limit(RECHECK_ROWS)
        )
    )
    if not rows:
        return None
    times = [r.published_at for r in rows if r.published_at]
    matcher = Matcher(session, min(times, default=now), max(times, default=now))
    channels = {c.channel_id: c for c in session.scalars(select(VideoChannel))}
    for start in range(0, len(rows), 50):
        batch = rows[start : start + 50]
        try:
            states = client.videos([r.video_id for r in batch])
        except YouTubeStopped:
            raise
        except YouTubeError as exc:
            # A failed lookup proves nothing: every link stays as it is (2026-12-14 rule).
            logger.warning("video recheck kept as is: %s", exc)
            return f"recheck ({exc})"
        for row in batch:
            channel = channels.get(row.channel_id)

            def redecide(title: str, row=row, channel=channel) -> Decision:
                if channel is None:
                    return Decision("held", None, None, "channel_gone")
                return matcher.decide(title, row.published_at, channel_ref(channel))

            if apply_check(row, states.get(row.video_id), now, redecide):
                session.delete(row)
    return None


def _drop_channels(session: Session, channel_ids: Sequence[str]) -> None:
    """The channel row (its id, title and uploads list all came from the API) and its videos.
    The operator's choices live in the seed (`register` makes it again)."""
    if channel_ids:
        session.execute(delete(VideoCandidate).where(VideoCandidate.channel_id.in_(channel_ids)))
        session.execute(delete(VideoChannel).where(VideoChannel.channel_id.in_(channel_ids)))


def _refresh_channels(session: Session, client: YouTubeClient, now: datetime) -> None:
    """Channel titles and upload lists come from the API too: every channel (collecting,
    publishing or neither) is confirmed every 7 days. One missing from a valid answer is gone:
    its row and videos are deleted at once (Codex R3·S3)."""
    due = list(
        session.scalars(
            select(VideoChannel).where(VideoChannel.confirmed_at < now - CHANNEL_RECHECK)
        )
    )
    gone: list[str] = []
    for start in range(0, len(due), 50):
        batch = due[start : start + 50]
        found = client.channels([c.channel_id for c in batch])
        for channel in batch:
            fresh = found.get(channel.channel_id)
            if fresh is None:
                logger.warning(
                    "video channel %s is gone: row and videos deleted", channel.channel_id
                )
                gone.append(channel.channel_id)
                continue
            channel.title, channel.uploads_playlist_id = fresh.title, fresh.uploads_playlist_id
            channel.confirmed_at = now
    session.flush()
    for channel in due:
        if channel.channel_id in gone:
            session.expunge(channel)
    _drop_channels(session, gone)


def _still_asked(seen: datetime, now: datetime) -> bool:
    return seen >= now - MATCH_SPAN - AFTER_MATCH


def _kept_unresolved(channel: VideoChannel, now: datetime) -> dict[str, datetime]:
    """The channel's unanswered uploads with the time each was first seen. They are asked for
    99 hours (later they can no longer be linked); the id then stays, unasked, until 30 days,
    so a private video still on the list does not start over every run (Codex N3). Values that
    are no past time with a zone are dropped."""
    stored = channel.unresolved
    kept: dict[str, datetime] = {}
    for video_id, value in stored.items() if isinstance(stored, dict) else ():
        try:
            seen = datetime.fromisoformat(value)
        except (TypeError, ValueError):
            continue
        if seen.tzinfo is not None and now - KEEP_FOR <= seen <= now:
            kept[video_id] = seen
    return kept


def _store_unresolved(
    channel: VideoChannel, unanswered: Iterable[str], done: set[str], now: datetime
) -> None:
    """Earlier entries keep their first-seen time; stored videos (`done`) leave the list; the
    earliest MAX_UNRESOLVED stay."""
    seen = {v: t for v, t in _kept_unresolved(channel, now).items() if v not in done}
    for video_id in unanswered:
        seen.setdefault(video_id, now)
    if len(seen) > MAX_UNRESOLVED:
        logger.warning("video uploads of %s: %d unanswered ids", channel.channel_id, len(seen))
    earliest = sorted(seen.items(), key=lambda item: item[1])[:MAX_UNRESOLVED]
    channel.unresolved = {v: t.isoformat() for v, t in earliest}


def _unresolved_to_clean(session: Session, now: datetime) -> list[tuple[VideoChannel, dict]]:
    """Channels whose stored list must change, with the list they should have: ids past 30
    days go; a channel that no longer collects keeps none. Reads only."""
    changes = []
    for channel in session.scalars(select(VideoChannel)):
        kept = _kept_unresolved(channel, now) if channel.collect else {}
        clean = {v: t.isoformat() for v, t in kept.items()}
        if clean != channel.unresolved:
            changes.append((channel, clean))
    return changes


@dataclass(frozen=True)
class Outcome:
    state: str
    fixture_id: int | None
    kind: str | None
    hold_reason: str | None


@dataclass(frozen=True)
class Rematch:
    video_id: str
    before: Outcome
    after: Outcome
    revision: str


# PostgreSQL creates a new row version on every UPDATE, including a title or freshness change
# that leaves the matching outcome unchanged. Carry that version through both apply and undo.
_VIDEO_REVISION = literal_column("video_candidates.xmin::text", type_=String())


def _outcome(
    matcher: Matcher, row: VideoCandidate, channel: VideoChannel, now: datetime
) -> Outcome:
    """What the stored row becomes when decided again. Reads only."""
    decision = matcher.decide(row.title, row.published_at, channel_ref(channel))
    if decision.state == "pending" and row.first_seen_at < now - PENDING_FOR:
        decision = Decision("held", None, decision.kind, "match_not_finished")
    state = decision.state
    if state == "linked" and not (row.privacy == "public" and row.plays_in_korea):
        state = "unavailable"
    return Outcome(state, decision.fixture_id, decision.kind, decision.hold_reason)


def _redecide_pending(session: Session, now: datetime) -> None:
    rows = list(session.scalars(select(VideoCandidate).where(VideoCandidate.state == "pending")))
    if not rows:
        return
    times = [r.published_at for r in rows if r.published_at]
    matcher = Matcher(session, min(times, default=now), max(times, default=now))
    for row in rows:
        new = _outcome(matcher, row, session.get(VideoChannel, row.channel_id), now)
        row.state, row.fixture_id = new.state, new.fixture_id
        row.kind, row.hold_reason = new.kind, new.hold_reason


def rematch_stored(session: Session, now: datetime) -> list[Rematch]:
    """What today's rules would change in the stored rows, from their stored titles and times
    (no request; Codex A1: the hourly re-check only decides again when a title changes).
    Nothing is written, not even to the session's objects (Codex N2): see `apply_rematch`."""
    rows = list(
        session.execute(
            select(VideoCandidate, _VIDEO_REVISION).where(
                VideoCandidate.removed.is_(False),
                # Backfilled videos become public by their own approval only.
                VideoCandidate.hold_reason.is_distinct_from(REVIEW),
            )
        )
    )
    times = [r.published_at for r, _ in rows if r.published_at]
    matcher = Matcher(session, min(times, default=now), max(times, default=now))
    channels = {c.channel_id: c for c in session.scalars(select(VideoChannel))}
    changes = []
    for row, revision in rows:
        if row.channel_id not in channels:
            continue
        before = Outcome(row.state, row.fixture_id, row.kind, row.hold_reason)
        after = _outcome(matcher, row, channels[row.channel_id], now)
        if after != before:
            changes.append(Rematch(row.video_id, before, after, revision))
    return changes


def apply_rematch(session: Session, changes: Iterable[Rematch]) -> tuple[list[Rematch], list[str]]:
    """Apply to the inspected row versions only. Return inverse changes for updated rows."""
    inverse = []
    skipped = []
    for change in changes:
        old, new = change.before, change.after
        result = session.execute(
            update(VideoCandidate)
            .where(
                VideoCandidate.video_id == change.video_id,
                VideoCandidate.removed.is_(False),
                _VIDEO_REVISION == change.revision,
                VideoCandidate.state == old.state,
                VideoCandidate.fixture_id.is_not_distinct_from(old.fixture_id),
                VideoCandidate.kind.is_not_distinct_from(old.kind),
                VideoCandidate.hold_reason.is_not_distinct_from(old.hold_reason),
            )
            .values(
                state=new.state,
                fixture_id=new.fixture_id,
                kind=new.kind,
                hold_reason=new.hold_reason,
            )
            .execution_options(synchronize_session=False)
            .returning(_VIDEO_REVISION)
        ).scalar_one_or_none()
        if result is None:
            skipped.append(change.video_id)
        else:
            inverse.append(Rematch(change.video_id, new, old, result))
    return inverse, skipped


def _expired(now: datetime):
    return or_(
        VideoCandidate.checked_at < now - KEEP_FOR,
        (VideoCandidate.state.in_(("held", "pending")))
        & (VideoCandidate.first_seen_at < now - KEEP_FOR),
    )


def _stale_channels(now: datetime):
    """Channels YouTube has not confirmed for 30 days."""
    return VideoChannel.confirmed_at < now - KEEP_FOR


def _old_checkpoints(now: datetime):
    """Backfill runs whose saved position (video ids and times) holds anything past 30 days,
    by when it was read: a later run may have copied it (Codex N8)."""
    return (
        SyncRun.job == BACKFILL_JOB,
        SyncRun.params["oldest_read"].astext < (now - KEEP_FOR).isoformat(),
        SyncRun.params.has_key("channels"),
    )


def purge_expired(session: Session, now: datetime) -> int:
    """Rows not confirmed for 30 days; channels not confirmed for 30 days go whole (S3); so do
    the positions saved by the backfill."""
    session.execute(
        update(SyncRun)
        .where(*_old_checkpoints(now))
        .values(params=SyncRun.params.op("-")("channels"))
        .execution_options(synchronize_session=False)
    )
    stale = list(session.scalars(select(VideoChannel.channel_id).where(_stale_channels(now))))
    result = session.execute(delete(VideoCandidate).where(_expired(now)))
    _drop_channels(session, stale)
    for channel, clean in _unresolved_to_clean(session, now):
        channel.unresolved = clean
    return result.rowcount or 0


def _can_call(session: Session) -> bool:
    """A key and a stored channel: channels are confirmed even when none collects (S3)."""
    if not settings.youtube_api_key.get_secret_value():
        return False
    return session.scalar(select(VideoChannel.channel_id).limit(1)) is not None


def _ready(session: Session, params: Mapping[str, Any]) -> bool:
    """Precheck: run when there is something to collect (a key and a channel) or expired rows
    to delete (the 30-day rule holds without a key too); otherwise no run and no row."""
    if _can_call(session):
        return True
    now = datetime.now(UTC)
    expired = select(VideoCandidate.video_id).where(_expired(now)).limit(1)
    stale = select(VideoChannel.channel_id).where(_stale_channels(now)).limit(1)
    if session.scalar(expired) is not None or session.scalar(stale) is not None:
        return True
    if session.scalar(select(SyncRun.id).where(*_old_checkpoints(now)).limit(1)) is not None:
        return True
    return bool(_unresolved_to_clean(session, now))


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
    # The 30-day rule never waits on YouTube: the purge is committed before any request, so a
    # failed request cannot roll it back (Codex A3).
    session.commit()
    if not _can_call(session):
        logger.info("videos: no key or channel, %d purged", purged)
        return
    client = YouTubeClient()
    budget = UnitBudget()
    full_limit = budget.limit
    client.before_request = ctx.guard
    client.before_spend = budget.reserve
    client.before_send = budget.confirm_day
    failed: list[str] = []
    stopped: str | None = None
    try:
        _refresh_channels(session, client, now)
        # Stored links are confirmed before new uploads are read, so a long upload scan never
        # uses up the day's units the 30-day re-check needs (Codex S6).
        recheck_failed = _recheck(session, client, now)
        if recheck_failed:
            failed.append(recheck_failed)
        session.flush()
        channels = list(session.scalars(select(VideoChannel).where(VideoChannel.collect.is_(True))))
        known = set(session.scalars(select(VideoCandidate.video_id)))
        # New uploads may not use the units kept for the next run's re-check (Codex A3·S6).
        budget.limit = max(0, full_limit - RECHECK_SHARE)
        found, upload_failed, points = _new_uploads(client, channels, known, now)
        failed.extend(upload_failed)
        # Uploads not answered before are asked again with the new ones (99 hours at most).
        for channel in channels:
            for video_id, seen in _kept_unresolved(channel, now).items():
                owners = found.get(video_id, [])
                if video_id not in known and channel not in owners and _still_asked(seen, now):
                    found[video_id] = [*owners, channel]
        states = client.videos_in_batches(found)
        times = [s.published_at for s in states.values() if s.published_at]
        stored: set[str] = set()
        if states:
            matcher = Matcher(session, min(times, default=now), max(times, default=now))
            for video_id, state in states.items():
                # Listed by several channels: the one the answer names, if it is among them.
                owner = next((c for c in found[video_id] if c.channel_id == state.channel_id), None)
                if owner is None:
                    continue  # never ours to link; kept below and asked again
                stored.add(video_id)
                session.add(
                    candidate_row(
                        state,
                        matcher.decide(state.title, state.published_at, channel_ref(owner)),
                        now,
                    )
                )
        # Read but not answered (or under another channel): asked again next run.
        for channel in channels:
            unanswered = [v for v, owners in found.items() if channel in owners and v not in stored]
            _store_unresolved(channel, unanswered, known | stored, now)
        # The scan points move only now: every page and every new video's state was read.
        for channel in channels:
            if channel.channel_id in points:
                scan = points[channel.channel_id]
                channel.scan_token, channel.scan_head = scan.token, scan.head
                if scan.point is not None:
                    channel.scanned_through = scan.point
        _redecide_pending(session, now)
        session.flush()
    except DailyUnitsReached as exc:
        stopped = str(exc)
    except YouTubeStopped as exc:
        stopped = str(exc)
    except YouTubeError as exc:
        # Transient or malformed answers: what was stored before stays, the 30-day purge
        # (already committed) included (Codex A3).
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
