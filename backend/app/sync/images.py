"""Public images (chat 01, image decision 2026-12-01). Each run is kept in sync_runs.

    uv run python -m app.sync image_crests_flags [kind=crest|flag] [team=33] [replace=1]
    uv run python -m app.sync image_block kind=crest subject=33 reason="구단 요청"
    uv run python -m app.sync image_unblock kind=crest subject=33

Crests and flags are copied once from API-Football's image server (no API key, no request
quota) into our Storage; a subject that already has an asset is skipped unless `replace=1`, and
a taken-down asset is never replaced. The provider's stand-in pictures ('image not available',
'official logo soon') are kept but taken down, so those teams show the plain placeholder like
any team without a crest (user decision 2026-12-01). If the provider later adds a real crest:
`image_unblock` then `image_crests_flags team=<id> replace=1`.

A blocked asset disappears from API responses within the asset index TTL and the image route
stops serving it at once (copies already in a visitor's browser cache are not recalled); the
team or player keeps its name and data.
"""

import logging
import time
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models.image_asset import IMAGE_KINDS, ImageAsset
from app.models.reference import Team
from app.services.images import ImageStorage, fetch_image, save_asset, set_blocked
from app.services.team_detail import flag_sources
from app.sync.registry import JobContext, JobPartialFailure, register_job

logger = logging.getLogger(__name__)

# Only the provider's image server is fetched; any other address in the data is skipped.
PROVIDER_IMAGE_HOST = "media.api-sports.io"
USER_AGENT = "KickTab (https://kicktab.app)"
# A gentle pace for the image server: about 4 files a second.
DOWNLOAD_INTERVAL_SECONDS = 0.25
COMMIT_EVERY = 25
# The provider's stand-in pictures, by content hash (found in the first full copy, 82 teams).
PROVIDER_PLACEHOLDERS = frozenset({
    "72f0bbb253ab54961cd5d66148e55aceb3e6bc9823da43e57a6e0812e5427430",  # image not available
    "7670cc2d08b0b4a846ac6ec076c99d3767c4d2b9322e2d31cd05871422ddbbda",  # image not available
    "78e6132b4b2566fbab177137480d0f883aee9c2370bd9a668787263c1a2d9138",  # official logo soon
})
PLACEHOLDER_REASON = "공급사 대체 그림(엠블럼 아님)"


def take_down_provider_placeholders(session: Session, now: datetime) -> int:
    """Take down active crests that are the provider's stand-in picture. Returns the count."""
    result = session.execute(
        update(ImageAsset)
        .where(
            ImageAsset.kind == "crest",
            ImageAsset.status == "active",
            ImageAsset.sha256.in_(PROVIDER_PLACEHOLDERS),
        )
        .values(status="blocked", blocked_reason=PLACEHOLDER_REASON, blocked_at=now,
                updated_at=now)
    )
    return result.rowcount


def _wanted(ctx: JobContext) -> list[tuple[str, str, str]]:
    """(kind, subject, provider URL) to copy: crests of every team with a provider logo and
    the flag seed's countries, minus subjects that already have an asset."""
    kinds = str(ctx.params.get("kind", "crest,flag")).split(",")
    team = ctx.params.get("team")
    wanted: list[tuple[str, str, str]] = []
    if "crest" in kinds:
        query = select(Team.id, Team.logo_url).where(Team.logo_url.is_not(None))
        if team is not None:
            query = query.where(Team.id == int(team))
        wanted += [("crest", str(team_id), url) for team_id, url in ctx.session.execute(query)]
    if "flag" in kinds and team is None:
        wanted += [("flag", country, url) for country, url in flag_sources().items()]
    if str(ctx.params.get("replace", "")) == "1":
        return wanted
    kept = set(ctx.session.execute(select(ImageAsset.kind, ImageAsset.subject)).tuples())
    return [item for item in wanted if (item[0], item[1]) not in kept]


def _download(client: httpx.Client, url: str) -> tuple[bytes, str]:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname != PROVIDER_IMAGE_HOST:
        raise ValueError("not the provider image server")
    return fetch_image(client, url)


@register_job(
    "image_crests_flags",
    description="Copy missing crests and flags into our image storage (image server, no API key)",
    # 04:30 KST daily, after `reference` adds new teams; only new subjects are fetched.
    schedule={"trigger": "cron", "hour": 19, "minute": 30},
)
def sync_crests_flags(ctx: JobContext) -> None:
    wanted = _wanted(ctx)
    failed = _copy(ctx, wanted) if wanted else []
    taken_down = take_down_provider_placeholders(ctx.session, datetime.now(UTC))
    ctx.session.commit()
    logger.info("Crests and flags: %d new, %d failed, %d provider stand-in pictures taken down",
                len(wanted) - len(failed), len(failed), taken_down)
    if failed:
        shown = ", ".join(failed[:10])
        raise JobPartialFailure(f"{len(failed)} of {len(wanted)} images failed: {shown}")


def _copy(ctx: JobContext, wanted: list[tuple[str, str, str]]) -> list[str]:
    """Download and keep each wanted file. Returns the subjects that failed."""
    replace = str(ctx.params.get("replace", "")) == "1"
    storage = ImageStorage()
    client = httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=20.0)
    failed: list[str] = []
    try:
        storage.ensure_bucket()
        for index, (kind, subject, url) in enumerate(wanted, 1):
            if index > 1:
                time.sleep(DOWNLOAD_INTERVAL_SECONDS)
            try:
                data, content_type = _download(client, url)
                save_asset(
                    ctx.session, storage, kind=kind, subject=subject, source_url=url,
                    data=data, content_type=content_type, replace=replace,
                )
            except (httpx.HTTPError, ValueError) as exc:
                logger.warning("%s %s skipped: %s", kind, subject, exc)
                failed.append(f"{kind}:{subject}")
            if index % COMMIT_EVERY == 0:
                ctx.session.commit()
        ctx.session.commit()
    finally:
        client.close()
        storage.close()
    return failed


def _target(ctx: JobContext) -> tuple[str, str]:
    kind = str(ctx.params.get("kind", ""))
    subject = str(ctx.params.get("subject", ""))
    if kind not in IMAGE_KINDS or not subject:
        raise ValueError(f"kind must be one of {', '.join(IMAGE_KINDS)} and subject is required")
    return kind, subject


@register_job("image_block", description="Take one public image down (kind, subject, reason)")
def block_image(ctx: JobContext) -> None:
    kind, subject = _target(ctx)
    reason = str(ctx.params.get("reason", "")).strip()
    if not reason:
        raise ValueError("reason is required")
    if not set_blocked(ctx.session, kind, subject, reason, now=datetime.now(UTC)):
        raise ValueError(f"no {kind} asset for {subject}")
    ctx.session.commit()
    logger.info("Image %s %s blocked", kind, subject)


@register_job("image_unblock", description="Put one taken-down public image back (kind, subject)")
def unblock_image(ctx: JobContext) -> None:
    kind, subject = _target(ctx)
    if not set_blocked(ctx.session, kind, subject, None, now=datetime.now(UTC)):
        raise ValueError(f"no {kind} asset for {subject}")
    ctx.session.commit()
    logger.info("Image %s %s put back", kind, subject)
