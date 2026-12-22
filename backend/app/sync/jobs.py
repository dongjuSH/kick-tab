"""Import point for job modules so the CLI and scheduler see every @register_job."""

from app.sync import (  # noqa: F401
    api_quota,
    fixtures,
    images,
    lineup_records,
    name_ko,
    news,
    player_photos,
    reference,
    retention,
    standings,
    team_detail,
    top5,
    video_backfill,
    videos,
)
