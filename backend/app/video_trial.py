"""Dry run of the video matching on recent uploads (chat 04, 2026-12-14). Writes nothing to
the database: channels are resolved from the seed, matches read from the stored fixtures.

    uv run python -m app.video_trial [--days 7] [--csv out.csv] [key ...]

Reads each channel's uploads back to `days` + 2 (playlistItems.list, 1 unit a page, at most 20
pages) and their states (videos.list, 1 unit per 50), within the shared daily count
(services/youtube_units.py). Prints per channel: uploads read, linked, pending and held by
reason, and the units used; the CSV lists every decision for review. The CSV holds YouTube API
data: keep it outside the repository and delete it within 30 days (policy III.E.4).
"""

import argparse
import csv
import sys
from collections import Counter
from datetime import UTC, datetime, timedelta

from app.db.session import get_sessionmaker
from app.providers.youtube import YouTubeClient, YouTubeError
from app.seed.video_channels import CHANNELS
from app.services.match_videos import ChannelRef
from app.services.youtube_units import DailyUnitsReached, UnitBudget
from app.sync.videos import Matcher

MAX_PAGES = 20


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.video_trial")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--csv")
    parser.add_argument("keys", nargs="*")
    args = parser.parse_args(argv)
    now = datetime.now(UTC)
    since = now - timedelta(days=args.days + 2)
    seeds = [c for c in CHANNELS if not args.keys or c.key in args.keys]
    decisions = []
    with YouTubeClient() as client, get_sessionmaker()() as session:
        budget = UnitBudget()  # the shared daily count (Codex N4)
        client.before_spend = budget.reserve
        client.before_send = budget.confirm_day
        matcher = Matcher(session, since, now)
        fixtures = {f.id: f for f in matcher.fixtures}
        for seed in seeds:
            before = client.request_count
            try:
                channel = client.channel(handle=seed.handle)
                if channel is None:
                    print(f"{seed.key}: no channel for {seed.handle}")
                    continue
                ids, token = [], None
                for _ in range(MAX_PAGES):
                    uploads, token = client.uploads(channel.uploads_playlist_id, token)
                    ids += [
                        u.video_id for u in uploads if u.published_at and u.published_at >= since
                    ]
                    if not token or any(u.published_at and u.published_at < since for u in uploads):
                        break
                states = client.videos_in_batches(ids)
            except (YouTubeError, DailyUnitsReached) as exc:
                print(f"{seed.key}: stopped ({exc}), units so far {client.request_count}")
                return 1
            ref = ChannelRef(
                channel.channel_id, seed.tier, frozenset(seed.competition_ids),
                round_headlines=seed.round_headlines, own_super_cup=seed.own_super_cup,
            )
            counts: Counter[str] = Counter()
            for state in states.values():
                decision = matcher.decide(state.title, state.published_at, ref)
                key = decision.state if decision.state != "held" else f"held:{decision.hold_reason}"
                counts[key] += 1
                fixture = fixtures.get(decision.fixture_id) if decision.fixture_id else None
                decisions.append(
                    {
                        "channel": seed.key,
                        "video_id": state.video_id,
                        "title": state.title,
                        "published_at": state.published_at.isoformat()
                        if state.published_at
                        else "",
                        "state": decision.state,
                        "kind": decision.kind or "",
                        "hold_reason": decision.hold_reason or "",
                        "fixture_id": decision.fixture_id or "",
                        "fixture_kickoff": fixture.kickoff_at.isoformat() if fixture else "",
                        "embeddable": state.embeddable,
                        "plays_in_korea": state.plays_in_korea,
                        "privacy": state.privacy,
                    }
                )
            print(
                f"{seed.key} ({channel.title}): {len(states)} uploads, "
                f"units {client.request_count - before}, {dict(counts)}"
            )
        session.rollback()
    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8-sig") as out:
            writer = csv.DictWriter(
                out, fieldnames=list(decisions[0]) if decisions else ["channel"]
            )
            writer.writeheader()
            writer.writerows(decisions)
    print(f"total units: {client.request_count}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
