"""Operator commands for the backfill of past match videos (chat 04, 2026-12-22). The job and
its rules: app/sync/video_backfill.py.

    uv run python -m app.video_backfill run --season 2026 [--pages N] [--held FILE]
                                            [--restart | --keep-position]
    uv run python -m app.video_backfill status
    uv run python -m app.video_backfill sample --season 2026 --csv FILE [--held FILE ...]
    uv run python -m app.video_backfill approve --season 2026 [--apply]
    uv run python -m app.video_backfill undo RUN_ID [--apply]             # latest run only

`run` finds videos and keeps them for review: nothing is public before `approve --apply`.
It stops at 1,500 units of the shared day and carries on from there next time. `--pages` caps
the new pages read per channel. `--held` writes the held highlights of this run to a new CSV.
`sample` (no API call) writes the waiting videos to check by eye; a wrong one is taken out with
`python -m app.video_admin remove <video id>`. `approve` spends one unit per 50 videos. After a
change of the matching rules, `--restart` reads again from the newest uploads and
`--keep-position` carries on. The CSVs hold YouTube API data: keep them outside the repository
and delete them within 30 days.
"""

import argparse
import csv
import logging
import random
import sys
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.session import get_sessionmaker
from app.models.fixture import Fixture
from app.models.reference import Competition, Team
from app.models.sync_run import SyncRun
from app.models.video import VideoCandidate, VideoChannel
from app.providers.youtube import YouTubeClient, YouTubeError
from app.seed.video_channels import CHANNELS
from app.services.match_videos import (
    AFTER_MATCH,
    HISTORY,
    MATCH_SPAN,
    NORMAL_FINISHES,
    TeamIndex,
)
from app.services.video_read import shown
from app.services.youtube_units import DailyUnitsReached, UnitBudget
from app.sync import jobs  # noqa: F401  (registers the jobs)
from app.sync.runner import run_job, waiting_lock
from app.sync.video_backfill import (
    LOCK_WAIT,
    SEASONS,
    approve_staged,
    covered,
    latest_checkpoint,
    rules_version,
    run_rows,
    season_start,
    staged,
    undo_run,
)
from app.sync.videos import BACKFILL_JOB, KEEP_FOR, RECHECK_SHARE, team_names

# Videos to check by eye, per group; a video is in one group only.
SAMPLES = {"met_again": 100, "season_edge": 30, "broadcaster": 50, "random": 200}
SEASON_EDGE = timedelta(days=21)
UNLINKED = 100
COMPETITIONS = sorted({c for seed in CHANNELS for c in seed.competition_ids})


def run(
    season: int, pages: int | None, held: str | None, restart: bool, keep_position: bool
) -> int:
    params: dict[str, object] = {"season": season}
    if pages:
        params["pages"] = pages
    if held:
        # One file a run, so all of it falls due at once; a path that cannot be written stops
        # here, before any unit.
        open(held, "x", encoding="utf-8").close()
        params["held"] = str(Path(held).resolve())
        print(f"{held}: delete by {date.today() + KEEP_FOR}")
    if restart:
        params["restart"] = True
    if keep_position:
        params["keep_position"] = True
    outcome = run_job(BACKFILL_JOB, params)
    print(f"run {outcome.run_id}: {outcome.status}, {outcome.api_requests} units")
    if outcome.error_summary:
        print(outcome.error_summary)
    status()
    return 0 if outcome.status == "succeeded" else 1


def status() -> int:
    with get_sessionmaker()() as session:
        for season in SEASONS:
            waiting = len(
                session.scalars(select(VideoCandidate.video_id).where(*staged(season))).all()
            )
            print(f"season {season}: {waiting} videos wait for approval")
        latest = latest_checkpoint(session)
        if latest is None:
            print("no saved position")
            return 0
        titles = dict(session.execute(select(VideoChannel.channel_id, VideoChannel.title)).all())
        params = latest.params
        stopped = f", stopped: {params['stopped']}" if "stopped" in params else ""
        print(f"latest run {latest.id}: season {params['season']}, {latest.status}{stopped}")
        for channel_id, title in titles.items():
            state = params["channels"].get(channel_id)
            if state is None:
                print(f"{title}: not started")
                continue
            seasons = ", ".join(f"{s} {covered(state, s)}" for s in SEASONS)
            rules = "" if state["rules"] == rules_version() else " (read with earlier rules)"
            print(f"{title}: {seasons}; {state['pages']} pages back to {state['oldest']}{rules}")
            print(f"  staged {state['staged']}  held {state['held']}  undated {state['undated']}")
            print(
                f"  probe {state['probe']}  unanswered {len(state['missing'])}"
                f"  dropped {state['dropped']}"
            )
    return 0


def _name(teams: dict[int, Team], team_id: int) -> str:
    team = teams[team_id]
    return team.name_ko or team.name_en


def sample(season: int, path: str, held_files: list[str]) -> int:
    """Waiting videos to check by eye, the likeliest mix-ups first, and finished matches
    that would still have none, each with the held titles that name both teams; prints the
    coverage per competition."""
    held = _held_rows(held_files)
    with get_sessionmaker()() as session:
        links, unlinked = _sample_rows(session, season)
        near = {f.id: _held_for(session, f, held) for f in unlinked}
        fixtures = [row[1] for row in links] + unlinked
        ids = {t for f in fixtures for t in (f.home_team_id, f.away_team_id)}
        teams = {t.id: t for t in session.scalars(select(Team).where(Team.id.in_(ids)))}
        names = dict(session.execute(select(Competition.id, Competition.name_en)).all())
    with open(path, "x", newline="", encoding="utf-8-sig") as out:
        writer = csv.writer(out)
        writer.writerow(
            ["group", "competition", "round", "kickoff", "home", "away", "score"]
            + ["channel", "published_at", "title", "url"]
        )

        def match(f: Fixture) -> list:
            score = f"{f.goals_home}-{f.goals_away}"
            home, away = _name(teams, f.home_team_id), _name(teams, f.away_team_id)
            return [names[f.competition_id], f.round, f.kickoff_at, home, away, score]

        for group, f, video, channel in links:
            url = f"https://www.youtube.com/watch?v={video.video_id}"
            writer.writerow([group, *match(f), channel.title, video.published_at, video.title, url])
        for f in unlinked:
            writer.writerow(["no_video", *match(f), "", "", " | ".join(near[f.id]), ""])
    groups = dict(Counter(row[0] for row in links))
    print(f"{path}: {groups}, {len(unlinked)} matches without a video")
    print(f"delete by {date.today() + KEEP_FOR}")
    return 0


def _held_rows(files: list[str]) -> list[tuple[datetime, str, str]]:
    rows = []
    for file in files:
        with open(file, newline="", encoding="utf-8") as source:
            for _, _, published_at, reason, read, title in csv.reader(source):
                if published_at:
                    rows.append((datetime.fromisoformat(published_at), f"{reason}/{read}", title))
    return rows


def _held_for(session: Session, f: Fixture, held: list[tuple[datetime, str, str]]) -> list[str]:
    """Held titles that name both teams, uploaded in the match's window."""
    end = f.kickoff_at + MATCH_SPAN + AFTER_MATCH
    near = [(reason, title) for at, reason, title in held if f.kickoff_at <= at <= end]
    if not near:
        return []
    pair = {f.home_team_id, f.away_team_id}
    index = TeamIndex(team_names(session, pair))
    return [f"[{reason}] {title}" for reason, title in near if index.scan(title).teams == pair]


def _sample_rows(session: Session, season: int):
    fixtures = {
        f.id: f
        for f in session.scalars(
            select(Fixture).where(
                Fixture.season == season,
                Fixture.competition_id.in_(COMPETITIONS),
                Fixture.status == "finished",
                Fixture.finish_type.in_(NORMAL_FINISHES),
            )
        )
    }

    def videos(*conditions):
        return session.execute(
            select(VideoCandidate, VideoChannel)
            .join(VideoChannel, VideoChannel.channel_id == VideoCandidate.channel_id)
            .where(*conditions)
            .order_by(VideoCandidate.video_id)
        ).all()

    public = {v.fixture_id for v, _ in videos(*shown(datetime.now(UTC)))}
    waiting = [
        (fixtures[v.fixture_id], v, c)
        for v, c in videos(*staged(season))
        if v.fixture_id in fixtures
    ]
    would_show = {
        f.id for f, v, c in waiting if c.publish and v.privacy == "public" and v.plays_in_korea
    }
    totals = Counter(f.competition_id for f in fixtures.values())
    now_on = Counter(f.competition_id for f in fixtures.values() if f.id in public)
    after = Counter(f.competition_id for f in fixtures.values() if f.id in public | would_show)
    for competition_id, total in sorted(totals.items()):
        print(
            f"competition {competition_id}: {now_on[competition_id]} of {total} matches show a"
            f" video, {after[competition_id]} after approval"
        )

    meetings = defaultdict(list)
    for f in fixtures.values():
        meetings[frozenset((f.home_team_id, f.away_team_id))].append(f)

    def met_again(f: Fixture, _channel) -> bool:
        """The same teams met again within 60 days (legs, a cup and a league match)."""
        pair = meetings[frozenset((f.home_team_id, f.away_team_id))]
        return any(o.id != f.id and abs(o.kickoff_at - f.kickoff_at) <= HISTORY for o in pair)

    edges = (
        min((f.kickoff_at for f in fixtures.values()), default=season_start(season)),
        max((f.kickoff_at for f in fixtures.values()), default=season_start(season)),
    )
    groups = {
        "met_again": met_again,
        "season_edge": lambda f, _: any(abs(f.kickoff_at - e) <= SEASON_EDGE for e in edges),
        "broadcaster": lambda _, channel: channel.tier == "domestic",
        "random": lambda *_: True,
    }
    pick = random.Random(season)  # the same sample when asked again
    links, taken = [], set()
    for group, belongs in groups.items():
        rows = [r for r in waiting if r[1].video_id not in taken and belongs(r[0], r[2])]
        rows = pick.sample(rows, min(SAMPLES[group], len(rows)))
        taken |= {video.video_id for _, video, _ in rows}
        links += [(group, *row) for row in rows]
    empty = [f for i, f in fixtures.items() if i not in public | would_show]
    return links, pick.sample(empty, min(UNLINKED, len(empty)))


def approve(season: int, apply: bool) -> int:
    with get_sessionmaker()() as session:
        waiting = len(session.scalars(select(VideoCandidate.video_id).where(*staged(season))).all())
    if not apply:
        print(f"{waiting} videos of season {season} would be asked for again and published")
        print(f"about {-(-waiting // 50)} units; nothing written")
        return 0
    with waiting_lock("videos", LOCK_WAIT) as free:
        if not free:
            print("the videos job is running; try again when it is over")
            return 1
        with YouTubeClient() as client, get_sessionmaker()() as session:
            # Past the backfill's stop line, but not into the units of the hourly re-check.
            budget = UnitBudget(limit=max(0, settings.youtube_daily_unit_limit - RECHECK_SHARE))
            client.before_spend = budget.reserve
            client.before_send = budget.confirm_day
            try:
                counts = approve_staged(session, client, season, datetime.now(UTC))
                print(f"season {season}: {dict(counts)}, {client.request_count} units")
            except (YouTubeError, DailyUnitsReached) as exc:
                print(f"stopped ({exc}): what was approved stays, run it again for the rest")
                return 1
    return 0


def undo(run_id: int, apply: bool) -> int:
    with (
        waiting_lock(BACKFILL_JOB, timedelta(0)) as free,
        waiting_lock("videos", LOCK_WAIT if apply else timedelta(0)) as videos_free,
    ):
        if not free or (apply and not videos_free):
            print("a videos job is running; try again when it is over")
            return 1
        with get_sessionmaker()() as session:
            latest = latest_checkpoint(session)
            if latest is None or latest.id != run_id:
                # An earlier run's rows lie before a later run's position: never a gap.
                print(f"only the latest run can be undone: {latest.id if latest else 'none'}")
                return 1
            if not apply:
                print(f"run {run_id}: {run_rows(session, latest)} rows would go")
                return 0
            deleted = undo_run(session, session.get(SyncRun, run_id))
            session.commit()
    print(f"run {run_id}: {deleted} rows deleted")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.video_backfill")
    sub = parser.add_subparsers(dest="command", required=True)
    cmd = sub.add_parser("run")
    cmd.add_argument("--season", type=int, choices=SEASONS, required=True)
    cmd.add_argument("--pages", type=int)
    cmd.add_argument("--held", metavar="FILE")
    again = cmd.add_mutually_exclusive_group()
    again.add_argument("--restart", action="store_true")
    again.add_argument("--keep-position", action="store_true")
    sub.add_parser("status")
    cmd = sub.add_parser("sample")
    cmd.add_argument("--season", type=int, choices=SEASONS, required=True)
    cmd.add_argument("--csv", required=True, metavar="FILE")
    cmd.add_argument("--held", nargs="*", default=[], metavar="FILE")
    cmd = sub.add_parser("approve")
    cmd.add_argument("--season", type=int, choices=SEASONS, required=True)
    cmd.add_argument("--apply", action="store_true")
    cmd = sub.add_parser("undo")
    cmd.add_argument("run_id", type=int)
    cmd.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its lines hold the API key
    if args.command == "run":
        return run(args.season, args.pages, args.held, args.restart, args.keep_position)
    if args.command == "sample":
        return sample(args.season, args.csv, args.held)
    if args.command == "approve":
        return approve(args.season, args.apply)
    if args.command == "undo":
        return undo(args.run_id, args.apply)
    return status()


if __name__ == "__main__":
    sys.exit(main())
