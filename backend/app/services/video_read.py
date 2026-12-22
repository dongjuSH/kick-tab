"""The official video shown on a match page (chat 04, 2026-12-14). DB only, no API call.

Only rows and channels confirmed by YouTube within 30 days are shown (policy III.E.4,
Codex N3): an expired row is hidden at once, even before the job deletes it."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models.video import VideoCandidate, VideoChannel
from app.schemas.match_detail import MatchVideo
from app.services.match_videos import rank

KEEP_FOR = timedelta(days=30)


def shown(now: datetime) -> tuple:
    """Conditions of a video a match page may show (rows joined with their channel)."""
    fresh = now - KEEP_FOR
    return (
        VideoCandidate.state == "linked",
        VideoCandidate.removed.is_(False),
        VideoCandidate.privacy == "public",
        VideoCandidate.plays_in_korea.is_(True),
        VideoChannel.publish.is_(True),
        VideoCandidate.checked_at >= fresh,
        VideoChannel.confirmed_at >= fresh,
    )


def published_video(
    session: Session, fixture_id: int, now: datetime | None = None
) -> MatchVideo | None:
    """Best linked video of a publishing channel that is public and plays in Korea: one that
    plays in KickTab first (the tab's purpose; a channel that blocks embedding is link only),
    then domestic highlights > domestic key moments > overseas, then the earliest upload."""
    rows = session.execute(
        select(VideoCandidate, VideoChannel)
        .join(VideoChannel, VideoChannel.channel_id == VideoCandidate.channel_id)
        .where(VideoCandidate.fixture_id == fixture_id, *shown(now or datetime.now(UTC)))
    ).all()
    if not rows:
        return None
    def plays(video: VideoCandidate, channel: VideoChannel) -> bool:
        return settings.video_player_enabled and video.embeddable and channel.embed

    video, channel = min(
        rows,
        key=lambda r: (
            not plays(r[0], r[1]),
            rank(r[1].tier, r[0].kind),
            r[0].published_at or r[0].first_seen_at,
        ),
    )
    return MatchVideo(
        video_id=video.video_id,
        title=video.title,
        kind=video.kind or "highlight",
        channel_title=channel.title,
        language=channel.language,
        url=f"https://www.youtube.com/watch?v={video.video_id}",
        playable=plays(video, channel),
    )
