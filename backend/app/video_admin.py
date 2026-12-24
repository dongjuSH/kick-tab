"""Operator commands for match videos (chat 04, 2026-12-14). No admin screen.

    uv run python -m app.video_admin register [key ...]     # seed channels -> video_channels
    uv run python -m app.video_admin publish <channel> on|off  # its linked videos shown or not
    uv run python -m app.video_admin collect <channel> on|off  # stop / resume reading it
    uv run python -m app.video_admin embed <channel> on|off    # play in KickTab or link only
    uv run python -m app.video_admin remove <video_id>      # take a wrong link down for good
    uv run python -m app.video_admin stats                  # linked / held counts per channel
    uv run python -m app.video_admin rematch [--apply FILE | --undo FILE]
                                                            # stored rows decided again (no API)

`<channel>` is a seed key (e.g. coupangplay) or a channel id. `register` spends one unit per
channel (channels.list); a new channel starts collecting, published as its seed says (all eight
are, user decision 2026-12-14).
"""

import argparse
import json
import os
import sys
from collections import Counter
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from app.db.session import get_sessionmaker
from app.models.video import VideoCandidate, VideoChannel
from app.providers.youtube import YouTubeClient, YouTubeError
from app.seed.video_channels import CHANNELS
from app.services.youtube_units import DailyUnitsReached, UnitBudget
from app.sync.runner import waiting_lock
from app.sync.videos import Outcome, Rematch, apply_rematch, rematch_stored

# Commands that decide or take down videos wait for a running collection or backfill save
# (Codex N5): a video it is about to store is there when they look.
LOCK_WAIT = timedelta(minutes=5)
BUSY = "the videos job is running; try again when it is over"


def _channel_id(session, value: str) -> str | None:
    seed = next((c for c in CHANNELS if c.key == value), None)
    if seed is not None:
        return session.scalar(
            select(VideoChannel.channel_id).where(VideoChannel.handle == seed.handle)
        )
    return session.scalar(select(VideoChannel.channel_id).where(VideoChannel.channel_id == value))


def register(keys: list[str]) -> int:
    seeds = [c for c in CHANNELS if not keys or c.key in keys]
    with YouTubeClient() as client, get_sessionmaker()() as session:
        budget = UnitBudget()  # the shared daily count (Codex N4)
        client.before_spend = budget.reserve
        client.before_send = budget.confirm_day
        for seed in seeds:
            try:
                channel = client.channel(handle=seed.handle)
            except (YouTubeError, DailyUnitsReached) as exc:
                print(f"{seed.key}: lookup failed ({exc})")
                return 1
            if channel is None:
                print(f"{seed.key}: no channel for {seed.handle}")
                continue
            values = {
                "channel_id": channel.channel_id,
                "handle": seed.handle,
                "title": channel.title,
                "tier": seed.tier,
                "language": seed.language,
                "competition_ids": list(seed.competition_ids),
                "uploads_playlist_id": channel.uploads_playlist_id,
            }
            # `publish` and `embed` are set on the first registration only: the operator's
            # later choice stays when the seed is registered again.
            session.execute(
                insert(VideoChannel)
                .values(**values, publish=seed.publish, embed=seed.embed)
                .on_conflict_do_update(
                    index_elements=[VideoChannel.channel_id],
                    set_={k: v for k, v in values.items() if k != "channel_id"}
                    | {"updated_at": func.now(), "confirmed_at": func.now()},
                )
            )
            print(f"{seed.key}: {channel.channel_id} {channel.title}")
        session.commit()
        print(f"units used: {client.request_count}")
    return 0


def toggle(column: str, value: str, on: str) -> int:
    with get_sessionmaker()() as session:
        channel_id = _channel_id(session, value)
        if channel_id is None:
            print(f"unknown channel: {value}")
            return 1
        session.execute(
            update(VideoChannel)
            .where(VideoChannel.channel_id == channel_id)
            .values({column: on == "on", "updated_at": func.now()})
        )
        session.commit()
        print(f"{channel_id}: {column} {on}")
    return 0


def remove(video_id: str) -> int:
    with waiting_lock("videos", LOCK_WAIT) as free, get_sessionmaker()() as session:
        if not free:
            print(BUSY)
            return 1
        done = session.execute(
            update(VideoCandidate).where(VideoCandidate.video_id == video_id).values(removed=True)
        ).rowcount
        session.commit()
    print(f"{video_id}: {'removed' if done else 'not found'}")
    return 0 if done else 1


def rematch(apply: str | None, undo: str | None) -> int:
    """Preview changes, apply with a recovery file, or undo the recorded row versions."""
    if not (apply or undo):
        return _rematch(None, None)
    with waiting_lock("videos", LOCK_WAIT) as free:
        if not free:
            print(BUSY)
            return 1
        return _rematch(apply, undo)


def _rematch(apply: str | None, undo: str | None) -> int:
    with get_sessionmaker()() as session:
        if undo:
            saved = json.loads(Path(undo).read_text(encoding="utf-8"))
            changes = [
                Rematch(c["video_id"], Outcome(**c["before"]), Outcome(**c["after"]), c["revision"])
                for c in saved["undo"]
            ]
        else:
            changes = rematch_stored(session, datetime.now(UTC))
        for c in changes:
            old, new = c.before, c.after
            print(
                f"{c.video_id}: {old.state} {old.fixture_id or old.hold_reason}"
                f" -> {new.state} {new.fixture_id or new.hold_reason}"
            )
        if not (apply or undo):
            print(f"{len(changes)} would change (nothing written)")
            return 0
        if apply:
            with open(apply, "x", encoding="utf-8") as file:
                inverse, skipped = apply_rematch(session, changes)
                # Persist the inverse before committing. If the transaction rolls back, its
                # returned row versions will not be visible and undo will skip them.
                json.dump({"undo": [asdict(c) for c in inverse]}, file, indent=1)
                file.flush()
                os.fsync(file.fileno())
                session.commit()
        else:
            inverse, skipped = apply_rematch(session, changes)
            session.commit()
    print(f"{len(inverse)} changed, left alone: {skipped}")
    return 0


def stats() -> int:
    with get_sessionmaker()() as session:
        channels = session.scalars(select(VideoChannel).order_by(VideoChannel.tier)).all()
        rows = session.execute(
            select(
                VideoCandidate.channel_id,
                VideoCandidate.state,
                VideoCandidate.hold_reason,
                VideoCandidate.removed,
            )
        ).all()
    for channel in channels:
        mine = [r for r in rows if r.channel_id == channel.channel_id]
        states = Counter("removed" if r.removed else r.state for r in mine)
        holds = Counter(r.hold_reason for r in mine if r.state == "held")
        on_off = {True: "on", False: "off"}
        flags = (
            f"collect={on_off[channel.collect]} publish={on_off[channel.publish]}"
            f" embed={on_off[channel.embed]}"
        )
        print(f"{channel.title} ({channel.channel_id}) {flags}")
        print(f"  {dict(states)}  held: {dict(holds)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.video_admin")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("register").add_argument("keys", nargs="*")
    for name in ("publish", "collect", "embed"):
        cmd = sub.add_parser(name)
        cmd.add_argument("channel")
        cmd.add_argument("state", choices=("on", "off"))
    sub.add_parser("remove").add_argument("video_id")
    sub.add_parser("stats")
    again = sub.add_parser("rematch").add_mutually_exclusive_group()
    again.add_argument("--apply", metavar="FILE")
    again.add_argument("--undo", metavar="FILE")
    args = parser.parse_args(argv)
    if args.command == "register":
        return register(args.keys)
    if args.command in ("publish", "collect", "embed"):
        return toggle(args.command, args.channel, args.state)
    if args.command == "rematch":
        return rematch(args.apply, args.undo)
    if args.command == "remove":
        return remove(args.video_id)
    return stats()


if __name__ == "__main__":
    sys.exit(main())
