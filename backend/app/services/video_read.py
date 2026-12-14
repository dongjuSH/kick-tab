"""The official video shown on a match page (chat 04, 2026-12-14). DB only, no API call."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models.video import VideoCandidate, VideoChannel
from app.schemas.match_detail import MatchVideo
from app.services.match_videos import rank


def published_video(session: Session, fixture_id: int) -> MatchVideo | None:
    """Best linked video of a publishing channel that is public and plays in Korea:
    domestic highlights > domestic key moments > overseas, then the earliest upload."""
    rows = session.execute(
        select(VideoCandidate, VideoChannel)
        .join(VideoChannel, VideoChannel.channel_id == VideoCandidate.channel_id)
        .where(
            VideoCandidate.fixture_id == fixture_id,
            VideoCandidate.state == "linked",
            VideoCandidate.removed.is_(False),
            VideoCandidate.privacy == "public",
            VideoCandidate.plays_in_korea.is_(True),
            VideoChannel.publish.is_(True),
        )
    ).all()
    if not rows:
        return None
    video, channel = min(
        rows, key=lambda r: (rank(r[1].tier, r[0].kind), r[0].published_at or r[0].first_seen_at)
    )
    return MatchVideo(
        video_id=video.video_id,
        title=video.title,
        kind=video.kind or "highlight",
        channel_title=channel.title,
        language=channel.language,
        url=f"https://www.youtube.com/watch?v={video.video_id}",
        playable=settings.video_player_enabled and video.embeddable,
    )
