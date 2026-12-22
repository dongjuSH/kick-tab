"""Past match videos: the channels' upload lists read further back, once per season (chat 04).

Manual only (`python -m app.video_backfill`); the hourly `videos` job reads new uploads.

- Nothing it finds is public: a video that fits a match is stored as held for review
  (`REVIEW`) and shown only after `approve`, which asks YouTube for its state again, decides it
  with the rules of that moment and takes the matches of one season only (Codex N1).
- Newest first, 50 uploads a page with their titles (playlistItems.list, 1 unit). Uploads whose
  listed title links to a match are asked for their state (videos.list, 1 unit per 50) and
  decided again from that answer; the free places of such a request go to held and undated
  uploads, to measure what the listed titles miss (`probe`, Codex N6). Other held uploads are
  counted, not stored.
- Stored rows are never touched: a known video id is skipped and a row that appeared meanwhile
  wins (ON CONFLICT DO NOTHING).
- The position is saved in this run's own `sync_runs.params` in the transaction that stores
  the videos of the pages before it, so a killed run loses at most FLUSH_PAGES pages of
  reading. The next run carries on from the latest run that saved one, whatever its status.
- A saved page is read again and must hold the uploads it held (new uploads may have pushed
  them down). A refused token or a page that no longer fits starts the channel again from the
  newest page: that costs units, never a gap. The newest HEAD_PAGES are read again on every
  resume; an older video made public further down than that, above the saved page, is not seen.
- A season's walk ends when QUIET_PAGES dated pages in a row, in time order, are older than
  its 1 July ("reached": nothing below them was read), or the list ends ("list_end", which may
  be before the season's start: `covered`).
- Every row of a run carries the run's own `first_seen_at`, so `undo` finds exactly them.
- The `videos` lock is held only while rows are written: the hourly job is not kept waiting.
"""

import csv
import hashlib
import logging
import random
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from contextlib import AbstractContextManager
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import settings
from app.models.fixture import Fixture
from app.models.reference import Competition
from app.models.sync_run import SyncRun
from app.models.video import VideoCandidate, VideoChannel
from app.providers.youtube import (
    Upload,
    VideoState,
    YouTubeClient,
    YouTubeError,
    YouTubePageTokenInvalid,
    YouTubeStopped,
)
from app.seed import video_channels
from app.services import match_videos
from app.services.match_videos import AFTER_MATCH, MATCH_SPAN, ChannelRef, Decision
from app.services.youtube_units import DailyUnitsReached, UnitBudget
from app.sync.registry import JobContext, JobPartialFailure, register_job
from app.sync.runner import waiting_lock
from app.sync.videos import (
    BACKFILL_JOB,
    KEEP_FOR,
    REVIEW,
    UNITS,
    Matcher,
    candidate_row,
    channel_ref,
)

logger = logging.getLogger(__name__)
SEASONS = (2026, 2025)
# The day's count (shared) at which the backfill stops: the rest is the hourly job's.
STOP_LINE = 1500
FLUSH_VIDEOS = 50
FLUSH_PAGES = 10
QUIET_PAGES = 3
HEAD_PAGES = 2
# Pages read after a resume before the saved uploads must have shown up.
CONFIRM_PAGES = 10
CONFIRM_IDS = 3
MISSING_TRIES = 3
MAX_MISSING = 200
MATCHER_SPAN = timedelta(days=14)
LOCK_WAIT = timedelta(minutes=10)

VideosLock = Callable[[], AbstractContextManager[bool]]


def season_start(season: int) -> datetime:
    return datetime(season, 7, 1, tzinfo=UTC)


def rules_version() -> str:
    """The matching rules and channel rights a position was read with."""
    digest = hashlib.sha256()
    for module in (match_videos, video_channels):
        digest.update(Path(module.__file__).read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()[:12]


def latest_checkpoint(session: Session) -> SyncRun | None:
    """The newest run with a saved position; `undo` takes a run's position away."""
    return session.scalar(
        select(SyncRun)
        .where(SyncRun.job == BACKFILL_JOB, SyncRun.params.has_key("channels"))
        .order_by(SyncRun.id.desc())
        .limit(1)
    )


def complete(state: Mapping[str, Any] | None, season: int) -> bool:
    """Nothing more to read for the season (not a claim that all of it was listed)."""
    if not state:
        return False
    if state["state"] == "list_end":
        return True
    return state["state"] == "reached" and state["until"] <= season_start(season).isoformat()


def covered(state: Mapping[str, Any], season: int) -> str:
    """How far the season was read, for the operator."""
    if not complete(state, season):
        return "open"
    if state["state"] == "list_end" and (state["oldest"] or "9") > season_start(season).isoformat():
        return f"list ends at {(state['oldest'] or 'no dated upload')[:10]}, earlier not covered"
    return "read to its start"


def _fresh_state(now: datetime) -> dict[str, Any]:
    return {
        "state": "open",  # open / reached (`until`) / list_end
        "until": None,
        "token": None,  # request token of the last stored page (None: the newest page)
        "tail": {},  # that page's uploads and their times (None: undated)
        "read_at": now.isoformat(),
        "oldest": None,
        "pages": 0,
        "staged": 0,
        "held": {},
        "undated": 0,
        "probe": {},  # held / undated uploads asked all the same, and what became of them
        "missing": {},  # asked and not answered: [tries, first asked]
        "dropped": {},  # why an unanswered or foreign video is no longer looked at
        "rules": rules_version(),
    }


def load_channels(saved: Mapping[str, Any], now: datetime) -> dict[str, Any]:
    """The positions of an earlier run without what is past 30 days: copying them into a new
    run never makes them younger (policy III.E.4, Codex N8)."""
    cutoff = (now - KEEP_FOR).isoformat()
    channels = {}
    for channel_id, state in saved.items():
        if state["read_at"] < cutoff:
            continue
        state = channels[channel_id] = deepcopy(state)
        state["missing"] = {v: m for v, m in state["missing"].items() if m[1] >= cutoff}
    return channels


def oldest_read(channels: Mapping[str, Any]) -> str:
    """When the oldest YouTube data in the positions was read (`purge_expired` goes by it)."""
    return min(
        t
        for state in channels.values()
        for t in (state["read_at"], *(first for _, first in state["missing"].values()))
    )


class _Restart(Exception):  # noqa: N818 - a step of the walk, never leaves this module
    pass


class _Decider:
    """The common matching rule (`Matcher`, `channel_ref`), less competitions without a page."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.active = frozenset(
            session.scalars(select(Competition.id).where(Competition.active.is_(True)))
        )
        self._matcher: tuple[datetime, datetime, Matcher] | None = None

    def matcher(self, times: Iterable[datetime]) -> Matcher:
        times = list(times)
        first, last = min(times), max(times)
        if self._matcher is None or not (self._matcher[0] <= first and last <= self._matcher[1]):
            # The walk goes back in time: the next pages are covered too. A decision never
            # depends on this span (Matcher judges each video by its own time).
            start, last = first - MATCHER_SPAN, last + timedelta(days=1)
            self._matcher = (start, last, Matcher(self.session, start, last))
        return self._matcher[2]

    def ref(self, channel: VideoChannel) -> ChannelRef:
        ref = channel_ref(channel)
        return replace(
            ref,
            competition_ids=ref.competition_ids & self.active,
            by_season={s: ids & self.active for s, ids in ref.by_season.items()},
        )

    def decide(
        self, title: str | None, published_at: datetime | None, channel: VideoChannel
    ) -> Decision:
        if published_at is None:
            return Decision("held", None, None, "no_upload_time")
        matcher = self.matcher([published_at])
        return matcher.decide(title or "", published_at, self.ref(channel))


class Backfill:
    """One run over the channels. `save(channels)` writes the position and commits."""

    def __init__(
        self,
        session: Session,
        client: YouTubeClient,
        season: int,
        channels: dict[str, Any],
        stamp: datetime,
        save: Callable[[dict[str, Any]], None],
        lock: VideosLock,
        max_pages: int | None = None,
        held_file: str | None = None,
    ) -> None:
        self.session, self.client, self.save, self.lock = session, client, save, lock
        self.until = season_start(season)
        self.season, self.channels, self.stamp = season, channels, stamp
        self.max_pages, self.held_file = max_pages, held_file
        self.decider = _Decider(session)
        self._asked: set[str] = set()  # by this run, whatever the answer
        self._pick = random.Random(stamp.isoformat())

    def channel(self, channel: VideoChannel) -> None:
        saved = self.channels.get(channel.channel_id)
        if complete(saved, self.season):
            if self._to_retry(saved):
                self._flush(channel, deepcopy(saved), {}, [])
            return
        if not saved:
            self._walk(channel, _fresh_state(self.stamp))
            return
        try:
            self._head(channel, saved)
            self._walk(channel, deepcopy(self.channels[channel.channel_id]))
        except (_Restart, YouTubePageTokenInvalid) as exc:
            logger.warning(
                "video backfill of %s: saved page lost, reading from the newest page again (%s)",
                channel.channel_id,
                exc,
            )
            again = _fresh_state(self.stamp)
            again["missing"], again["dropped"] = saved["missing"], saved["dropped"]
            self._walk(channel, again)

    def _head(self, channel: VideoChannel, saved: Mapping[str, Any]) -> None:
        """The newest pages again before a resume: older videos made public since are listed
        there (Codex N2). The saved position stays where it is."""
        state, token = deepcopy(saved), None
        wanted: dict[str, Upload] = {}
        held: list[tuple[Upload, Decision]] = []
        for _ in range(HEAD_PAGES):
            uploads, token = self.client.uploads(channel.uploads_playlist_id, token, titles=True)
            self._sort(channel, state, uploads, set(), wanted, held)
            if token is None:
                break
        if wanted:
            # Held uploads were counted when they were first read.
            self._flush(channel, state, wanted, [])

    def _walk(self, channel: VideoChannel, state: dict[str, Any]) -> None:
        token, expected = state["token"], dict(state["tail"])
        confirmed = not expected
        state["state"], state["until"] = "open", self.until.isoformat()
        wanted: dict[str, Upload] = {}
        held: list[tuple[Upload, Decision]] = []
        quiet = read = new = unsaved = 0
        previous: datetime | None = None  # newest time of the page before
        while True:
            uploads, following = self.client.uploads(
                channel.uploads_playlist_id, token, titles=True
            )
            read += 1
            unsaved += 1
            dated = [u.published_at for u in uploads if u.published_at is not None]
            times = {
                u.video_id: u.published_at.isoformat() if u.published_at else None for u in uploads
            }
            seen = {v for v, t in times.items() if v in expected and expected[v] == t}
            if confirmed:
                new += 1
            else:  # finding the saved page again is not part of `--pages` (Codex N2)
                known = [t for t in expected.values() if t]
                if len(seen) >= min(CONFIRM_IDS, len(expected)):
                    confirmed = True
                elif following is None or read >= CONFIRM_PAGES:
                    raise _Restart("saved uploads not found")
                elif dated and known and max(dated).isoformat() < min(known):
                    raise _Restart("list is past the saved uploads")
            state["pages"] += 1
            self._sort(channel, state, uploads, seen, wanted, held)
            if dated:
                state["oldest"] = min(state["oldest"] or "9", min(dated).isoformat())
            # Only dated pages in time order count as old: a page without times, or one newer
            # than the page before it, starts the count again (Codex N3).
            if not dated or max(dated) >= self.until:
                quiet = 0
            else:
                quiet = 1 if previous is not None and max(dated) > previous else quiet + 1
            previous = max(dated) if dated else None
            if uploads:
                state["token"], state["tail"] = token, times
                state["read_at"] = datetime.now(UTC).isoformat()
            if following is None:
                state["state"] = "list_end"
            elif quiet >= QUIET_PAGES and confirmed:
                state["state"] = "reached"
            full = self.max_pages is not None and new >= self.max_pages
            last = full or state["state"] != "open"
            # Nothing is saved before the resumed position is confirmed.
            if confirmed and (last or len(wanted) >= FLUSH_VIDEOS or unsaved >= FLUSH_PAGES):
                self._flush(channel, state, wanted, held)
                wanted, held, unsaved = {}, [], 0
            if last:
                return
            token = following

    def _sort(
        self,
        channel: VideoChannel,
        state: dict[str, Any],
        uploads: list[Upload],
        seen: set[str],
        wanted: dict[str, Upload],
        held: list[tuple[Upload, Decision]],
    ) -> None:
        """The page's new uploads: `wanted` when the listed title links to a match."""
        # Newer uploads are the hourly job's: their match may not be over yet.
        newest = self.stamp - MATCH_SPAN - AFTER_MATCH
        fresh = [
            u
            for u in uploads
            if u.video_id not in seen and (u.published_at is None or u.published_at <= newest)
        ]
        stored = self._known(u.video_id for u in fresh)
        for upload in fresh:
            if upload.video_id in stored:
                continue
            decision = self.decider.decide(upload.title, upload.published_at, channel)
            if upload.published_at is None:
                state["undated"] += 1
            if decision.state == "linked":
                wanted[upload.video_id] = upload
            else:
                held.append((upload, decision))

    def _known(self, video_ids: Iterable[str]) -> set[str]:
        ids = list(video_ids)
        if not ids:
            return set()
        return set(
            self.session.scalars(
                select(VideoCandidate.video_id).where(VideoCandidate.video_id.in_(ids))
            )
        )

    def _to_retry(self, state: Mapping[str, Any]) -> list[str]:
        """Unanswered videos of earlier runs: once a run, MISSING_TRIES times in all."""
        return [
            v
            for v, (tries, _) in state["missing"].items()
            if tries < MISSING_TRIES and v not in self._asked
        ]

    def _probes(self, held: list[tuple[Upload, Decision]], room: int) -> dict[str, str]:
        """Held uploads for the free places of a request: those whose title or time the list
        may give differently first (nothing of a match recognised, or no time)."""
        weak = ("no_upload_time", "no_team", "one_team", "no_match_in_window")
        reasons = {
            u.video_id: d.hold_reason or d.state
            for u, d in held
            if d.hold_reason != "not_highlight" and u.video_id not in self._asked
        }
        first = [v for v, r in reasons.items() if r in weak]
        rest = [v for v, r in reasons.items() if r not in weak]
        self._pick.shuffle(first)
        self._pick.shuffle(rest)
        return {v: reasons[v] for v in [*first, *rest][:room]}

    def _flush(
        self,
        channel: VideoChannel,
        state: dict[str, Any],
        wanted: Mapping[str, Upload],
        held: list[tuple[Upload, Decision]],
    ) -> None:
        """Ask for the states of the wanted videos, stage those that link and save the position."""
        missing, held = dict(state["missing"]), list(held)
        ids = [v for v in wanted if v not in self._asked and missing.get(v, [0])[0] < MISSING_TRIES]
        ids = list(dict.fromkeys([*ids, *self._to_retry(state)]))
        probes = self._probes(held, -len(ids) % 50) if ids else {}
        probes = {v: r for v, r in probes.items() if v not in ids}
        states = self.client.videos_in_batches([*ids, *probes])
        self._asked |= {*ids, *probes}
        now = datetime.now(UTC)
        rows, dropped = [], Counter(state["dropped"])
        for video_id, answer in states.items():
            missing.pop(video_id, None)
            if answer.channel_id != channel.channel_id:
                dropped["other_channel"] += 1  # not this channel's to link
                continue
            decision = self.decider.decide(answer.title, answer.published_at, channel)
            if decision.state == "linked":
                rows.append(staged_row(answer, decision, now, self.stamp))
            elif video_id not in probes:
                held.append((Upload(video_id, answer.published_at, answer.title), decision))
        for video_id in ids:
            if video_id in states:
                continue
            tries, first = missing.get(video_id, (0, now.isoformat()))
            if tries == 0 and len(missing) >= MAX_MISSING:
                dropped["missing_list_full"] += 1
                continue
            # A video given up stays on the list, unasked, so it does not start over.
            missing[video_id] = [tries + 1, first]
            if tries + 1 == MISSING_TRIES:
                dropped["never_answered"] += 1
        probe = Counter(state["probe"])
        probe["asked"] += len(probes)
        for row in rows:
            if row.video_id in probes:
                probe[f"fits ({probes[row.video_id]})"] += 1
        counts = Counter(state["held"])
        counts.update(d.hold_reason or d.state for _, d in held)
        state.update(missing=missing, dropped=dict(dropped), probe=dict(+probe), held=dict(counts))
        with self.lock() as free:
            if not free:
                raise JobPartialFailure("the videos job did not finish in time")
            state["staged"] += sum(self._add(row) for row in rows)
            self.save({**self.channels, channel.channel_id: state})
        self.channels[channel.channel_id] = deepcopy(state)
        self._write_held(channel, held, {*ids, *probes})

    def _add(self, row: VideoCandidate) -> bool:
        """False: the video is stored already, and stays as it is."""
        values = {k: v for k, v in vars(row).items() if not k.startswith("_")}
        added = self.session.execute(
            insert(VideoCandidate)
            .values(**values)
            .on_conflict_do_nothing(index_elements=[VideoCandidate.video_id])
            .returning(VideoCandidate.video_id)
        ).scalar_one_or_none()
        return added is not None

    def _write_held(
        self, channel: VideoChannel, held: list[tuple[Upload, Decision]], asked: set[str]
    ) -> None:
        """Highlights that were held, for the review of wrong refusals. YouTube API data: one
        file a run, gone within 30 days (policy III.E.4). `listed`: only the list's title was
        read; `asked`: the video itself."""
        rows = [(u, d) for u, d in held if d.hold_reason != "not_highlight"]
        if not self.held_file or not rows:
            return
        with open(self.held_file, "a", newline="", encoding="utf-8") as out:
            writer = csv.writer(out)
            for upload, decision in rows:
                writer.writerow(
                    [
                        channel.channel_id,
                        upload.video_id,
                        upload.published_at.isoformat() if upload.published_at else "",
                        decision.hold_reason or decision.state,
                        "asked" if upload.video_id in asked else "listed",
                        upload.title,
                    ]
                )


def staged_row(
    answer: VideoState, decision: Decision, now: datetime, stamp: datetime
) -> VideoCandidate:
    """Held, so no match page shows it, with the match it would go to."""
    row = candidate_row(answer, decision, now)
    row.state, row.hold_reason, row.first_seen_at = "held", REVIEW, stamp
    return row


def staged(season: int):
    """Rows of the season's matches waiting for approval (the operator's removals are not)."""
    return (
        VideoCandidate.state == "held",
        VideoCandidate.hold_reason == REVIEW,
        VideoCandidate.removed.is_(False),
        VideoCandidate.fixture_id.in_(select(Fixture.id).where(Fixture.season == season)),
    )


def approve_staged(
    session: Session, client: YouTubeClient, season: int, now: datetime
) -> Counter[str]:
    """Publish the reviewed rows: each is asked for again and decided with today's rules. One
    that is gone or no longer fits is deleted; one that now goes to another match waits for a
    new review. Commits per 50, so a stopped approval carries on where it was."""
    decider, counts = _Decider(session), Counter()
    channels = {c.channel_id: c for c in session.scalars(select(VideoChannel))}
    rows = list(
        session.scalars(
            select(VideoCandidate).where(*staged(season)).order_by(VideoCandidate.published_at)
        )
    )
    for start in range(0, len(rows), 50):
        batch = rows[start : start + 50]
        states = client.videos([r.video_id for r in batch])
        for row in batch:
            answer = states.get(row.video_id)
            if answer is None or answer.privacy == "private" or answer.channel_id != row.channel_id:
                session.delete(row)
                counts["deleted: gone"] += 1
                continue
            decision = decider.decide(answer.title, answer.published_at, channels[row.channel_id])
            if decision.state != "linked":
                session.delete(row)
                counts[f"deleted: {decision.hold_reason}"] += 1
                continue
            fresh = candidate_row(answer, decision, now)
            moved = decision.fixture_id != row.fixture_id
            row.state = "held" if moved else fresh.state
            row.hold_reason = REVIEW if moved else None
            for name in ("title", "published_at", "kind", "fixture_id", "privacy", "embeddable"):
                setattr(row, name, getattr(fresh, name))
            row.plays_in_korea, row.checked_at = fresh.plays_in_korea, now
            counts["another match: review again" if moved else row.state] += 1
        session.commit()
    return counts


def _of_run(run: SyncRun):
    return (
        VideoCandidate.first_seen_at == datetime.fromisoformat(run.params["stamp"]),
        VideoCandidate.removed.is_(False),
    )


def run_rows(session: Session, run: SyncRun) -> int:
    """The rows `undo_run` would delete. Reads only."""
    return session.scalar(select(func.count()).select_from(VideoCandidate).where(*_of_run(run)))


def undo_run(session: Session, run: SyncRun) -> int:
    """Delete the rows `run` added, approved or not (but not those the operator took down), and
    its position, so the next run carries on from the one before it."""
    deleted = session.execute(delete(VideoCandidate).where(*_of_run(run))).rowcount
    params = {k: v for k, v in run.params.items() if k not in ("channels", "oldest_read")}
    run.params = {**params, "undone": datetime.now(UTC).isoformat()}
    return deleted or 0


def _order(channel: VideoChannel) -> tuple:
    """What a match page prefers comes first: domestic, then channels that play in KickTab."""
    return (channel.tier != "domestic", not channel.embed, channel.channel_id)


@register_job(
    BACKFILL_JOB,
    description="Past match videos of a season (manual: python -m app.video_backfill)",
)
def backfill_videos(ctx: JobContext) -> None:
    session, params = ctx.session, ctx.params
    season = int(params["season"])
    if season not in SEASONS:
        raise JobPartialFailure(f"season {season} is not a backfill season")
    # This run's row: its job lock is held, so it is the only running one.
    run_id = session.scalar(
        select(func.max(SyncRun.id)).where(SyncRun.job == BACKFILL_JOB, SyncRun.status == "running")
    )
    stamp = datetime.now(UTC)
    before = latest_checkpoint(session)
    channels: dict[str, Any] = {}
    if before and not params.get("restart"):
        channels = load_channels(before.params["channels"], stamp)
        # What was held under other rules or rights was not stored: reading on would leave it
        # out silently (Codex N9). The operator chooses.
        if not params.get("keep_position") and any(
            s["rules"] != rules_version() for s in channels.values()
        ):
            raise JobPartialFailure("the matching rules changed: use --restart or --keep-position")
    client = YouTubeClient()
    budget = UnitBudget(limit=min(settings.youtube_daily_unit_limit, STOP_LINE))
    client.before_request = ctx.guard
    client.before_spend = budget.reserve
    client.before_send = budget.confirm_day

    def save(saved: dict[str, Any]) -> None:
        # Only this row holds the position: the runner adds to it at the end and never writes
        # an older one over it (Codex N4).
        position = {
            "stamp": stamp.isoformat(),
            "channels": saved,
            "oldest_read": oldest_read(saved),
        }
        session.execute(
            update(SyncRun)
            .where(SyncRun.id == run_id)
            .values(params={**params, **position})
            .execution_options(synchronize_session=False)
        )
        session.commit()

    failed: list[str] = []
    try:
        backfill = Backfill(
            session,
            client,
            season,
            channels,
            stamp,
            save,
            lambda: waiting_lock("videos", LOCK_WAIT),
            max_pages=int(params["pages"]) if params.get("pages") else None,
            held_file=params.get("held"),
        )
        rows = session.scalars(select(VideoChannel).where(VideoChannel.collect.is_(True)))
        for channel in sorted(rows, key=_order):
            try:
                backfill.channel(channel)
            except YouTubeStopped:
                raise
            except YouTubeError as exc:
                session.rollback()
                logger.warning("video backfill of %s failed: %s", channel.channel_id, exc)
                failed.append(f"{channel.channel_id} ({exc})")
    except DailyUnitsReached as exc:
        # The normal end of a day's share: the next run carries on.
        session.rollback()
        ctx.recorded["stopped"] = str(exc)
    except YouTubeStopped as exc:
        session.rollback()
        raise JobPartialFailure(f"stopped: {exc}") from None
    finally:
        ctx.recorded[UNITS] = client.request_count
        ctx.other_api_requests = client.request_count
        client.close()
    if failed:
        raise JobPartialFailure(f"failed channels: {', '.join(failed)}")
