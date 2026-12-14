"""Operator commands for match videos (chat 04, 2026-12-14). No admin screen.

    uv run python -m app.video_admin register [key ...]     # seed channels -> video_channels
    uv run python -m app.video_admin publish <channel> on|off  # its linked videos shown or not
    uv run python -m app.video_admin collect <channel> on|off  # stop / resume reading it
    uv run python -m app.video_admin remove <video_id>      # take a wrong link down for good
    uv run python -m app.video_admin stats                  # linked / held counts per channel

`<channel>` is a seed key (e.g. coupangplay) or a channel id. `register` spends one unit per
channel (channels.list); a new channel starts collecting, published as its seed says (all eight
are, user decision 2026-12-14).
"""

import argparse
import sys
from collections import Counter

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from app.db.session import get_sessionmaker
from app.models.video import VideoCandidate, VideoChannel
from app.providers.youtube import YouTubeClient, YouTubeError
from app.seed.video_channels import CHANNELS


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
        for seed in seeds:
            try:
                channel = client.channel(handle=seed.handle)
            except YouTubeError as exc:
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
            # `publish` is set on the first registration only: a channel the operator stopped
            # stays stopped when the seed is registered again.
            session.execute(
                insert(VideoChannel)
                .values(**values, publish=seed.publish)
                .on_conflict_do_update(
                    index_elements=[VideoChannel.channel_id],
                    set_={k: v for k, v in values.items() if k != "channel_id"}
                    | {"updated_at": func.now()},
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
    with get_sessionmaker()() as session:
        done = session.execute(
            update(VideoCandidate).where(VideoCandidate.video_id == video_id).values(removed=True)
        ).rowcount
        session.commit()
    print(f"{video_id}: {'removed' if done else 'not found'}")
    return 0 if done else 1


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
        flags = f"collect={on_off[channel.collect]} publish={on_off[channel.publish]}"
        print(f"{channel.title} ({channel.channel_id}) {flags}")
        print(f"  {dict(states)}  held: {dict(holds)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.video_admin")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("register").add_argument("keys", nargs="*")
    for name in ("publish", "collect"):
        cmd = sub.add_parser(name)
        cmd.add_argument("channel")
        cmd.add_argument("state", choices=("on", "off"))
    sub.add_parser("remove").add_argument("video_id")
    sub.add_parser("stats")
    args = parser.parse_args(argv)
    if args.command == "register":
        return register(args.keys)
    if args.command in ("publish", "collect"):
        return toggle(args.command, args.channel, args.state)
    if args.command == "remove":
        return remove(args.video_id)
    return stats()


if __name__ == "__main__":
    sys.exit(main())
