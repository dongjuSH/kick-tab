"""Public image assets (chat 01, image decision 2026-12-01, guide §6 '이미지').

- Kept copy: a private Supabase Storage bucket, one object per file named by its SHA-256.
- Served copy: each server's disk cache, filled from Storage the first time a file is asked
  for, so Storage is read once per file per server (free-plan egress stays tiny).
- Public address: `/api/v1/images/{sha256}` on our own domain. A changed file gets a new
  address, so browsers may keep a file for a year.
- Choice and take-down live in `image_assets`: an API response names an image only for an
  active asset, and the image route refuses a hash that no active asset uses.
"""

import hashlib
import logging
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import settings
from app.models.image_asset import IMAGE_KINDS, ImageAsset

logger = logging.getLogger(__name__)

IMAGE_ROUTE = "/api/v1/images"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
# Formats we keep. SVG is allowed for flags and crests; the route adds a sandboxing CSP so
# an SVG opened directly cannot run script on our origin.
CONTENT_TYPES = frozenset({"image/png", "image/jpeg", "image/webp", "image/gif", "image/svg+xml"})
# A crest or a small photo is far below this; anything bigger is refused rather than kept.
MAX_BYTES = 2 * 1024 * 1024


class ImageStorageError(Exception):
    """Storage could not be reached or refused the request. Safe message only."""


class ImageRefused(ValueError):
    """The image server answered with something other than 200 (`status`)."""

    def __init__(self, status: int) -> None:
        super().__init__(f"HTTP {status}")
        self.status = status


def fetch_image(client: httpx.Client, url: str) -> tuple[bytes, str]:
    """Download one image: the type is checked from the headers before the body is read, and
    the body is read in pieces and cut off as soon as it passes MAX_BYTES (a huge or endless
    answer never fills memory; Content-Length is not trusted). ValueError for a file we do not
    keep, ImageRefused for a non-200 answer; network errors are httpx errors."""
    with client.stream("GET", url) as response:
        if response.status_code != 200:
            raise ImageRefused(response.status_code)
        content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if content_type not in CONTENT_TYPES:
            raise ValueError(f"unsupported image type: {content_type or '-'}")
        data = bytearray()
        for chunk in response.iter_bytes():
            data += chunk
            if len(data) > MAX_BYTES:
                raise ValueError("image is too large")
    return bytes(data), content_type


def image_url(sha256: str) -> str:
    return f"{IMAGE_ROUTE}/{sha256}"


class ImageStorage:
    """Supabase Storage REST client for one private bucket (backend only)."""

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        key = settings.supabase_storage_key.get_secret_value()
        if not settings.supabase_url or not key:
            raise ImageStorageError("SUPABASE_URL and SUPABASE_STORAGE_KEY are not set")
        headers = {"apikey": key}
        # Legacy service-role keys are JWTs and also go in Authorization; the newer secret
        # keys (sb_secret_...) are accepted in the apikey header alone.
        if key.startswith("eyJ"):
            headers["Authorization"] = f"Bearer {key}"
        self.bucket = settings.image_bucket
        self._client = httpx.Client(
            base_url=f"{settings.supabase_url.rstrip('/')}/storage/v1",
            headers=headers,
            timeout=30.0,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            return self._client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            # A timeout or broken connection is reported like a refusal (route: 503), with the
            # error type only - never the URL or headers, which carry the key.
            raise ImageStorageError(f"storage unreachable ({type(exc).__name__})") from None

    def ensure_bucket(self) -> bool:
        """Create the private bucket if it is missing. True when it was created."""
        response = self._request("GET", f"/bucket/{self.bucket}")
        if response.status_code == 200:
            return False
        created = self._request(
            "POST", "/bucket", json={"id": self.bucket, "name": self.bucket, "public": False}
        )
        if created.status_code not in (200, 201):
            raise ImageStorageError(f"bucket create failed ({created.status_code})")
        return True

    def upload(self, sha256: str, data: bytes, content_type: str) -> None:
        response = self._request(
            "POST",
            f"/object/{self.bucket}/{sha256}",
            content=data,
            headers={"Content-Type": content_type, "x-upsert": "true"},
        )
        if response.status_code not in (200, 201):
            raise ImageStorageError(f"upload failed ({response.status_code})")

    def download(self, sha256: str) -> bytes:
        response = self._request("GET", f"/object/{self.bucket}/{sha256}")
        if response.status_code != 200:
            raise ImageStorageError(f"download failed ({response.status_code})")
        return response.content


def cache_path(sha256: str, cache_dir: Path | None = None) -> Path:
    root = cache_dir or settings.image_cache_dir
    return root / sha256[:2] / sha256


def cached_file(
    sha256: str,
    fetch: Callable[[str], bytes],
    cache_dir: Path | None = None,
) -> Path:
    """The file on this server's disk, filled from Storage (`fetch`) the first time. The bytes
    are checked against the hash before they are kept, so a bad copy is never served."""
    path = cache_path(sha256, cache_dir)
    if path.is_file():
        return path
    data = fetch(sha256)
    if hashlib.sha256(data).hexdigest() != sha256:
        raise ImageStorageError("stored file does not match its hash")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    temp.write_bytes(data)
    os.replace(temp, path)
    return path


def served_asset(session: Session, sha256: str) -> ImageAsset | None:
    """An active asset using this file, or None (unknown or taken down)."""
    if not SHA256_RE.match(sha256):
        return None
    return session.scalars(
        select(ImageAsset)
        .where(ImageAsset.sha256 == sha256, ImageAsset.status == "active")
        .limit(1)
    ).first()


@dataclass(frozen=True)
class SavedAsset:
    sha256: str
    stored: bool  # False: the subject already had a chosen asset and it was kept


def save_asset(
    session: Session,
    storage: ImageStorage,
    *,
    kind: str,
    subject: str,
    source_url: str,
    data: bytes,
    content_type: str,
    replace: bool = False,
    replace_blocked: str | None = None,
    now: datetime | None = None,
) -> SavedAsset:
    """Keep one image as the subject's public asset. A subject that already has an asset
    keeps it unless `replace` (a chosen image is never overwritten by a later run), and a
    taken-down asset is never replaced or re-activated here — except, with `replace` and
    `replace_blocked`, one a job took down itself with exactly that reason (the player photo
    audit withdraws a wrong photo so a right one can take its place later; a take-down by a
    person is never touched)."""
    if kind not in IMAGE_KINDS:
        raise ValueError(f"unknown image kind: {kind}")
    content_type = content_type.split(";")[0].strip().lower()
    if content_type not in CONTENT_TYPES:
        raise ValueError(f"unsupported image type: {content_type}")
    if not data or len(data) > MAX_BYTES:
        raise ValueError("image is empty or too large")
    sha256 = hashlib.sha256(data).hexdigest()
    current = session.scalars(
        select(ImageAsset).where(ImageAsset.kind == kind, ImageAsset.subject == subject)
    ).first()
    own_block = (current is not None and current.status == "blocked"
                 and replace_blocked is not None and current.blocked_reason == replace_blocked)
    if current is not None and (not replace or (current.status == "blocked" and not own_block)):
        return SavedAsset(current.sha256, stored=False)
    storage.upload(sha256, data, content_type)
    values = {
        "kind": kind,
        "subject": subject,
        "source_url": source_url,
        "sha256": sha256,
        "content_type": content_type,
        "byte_size": len(data),
        "fetched_at": now or datetime.now(UTC),
    }
    stmt = insert(ImageAsset).values(**values)
    # The same rules again at the moment of writing (Codex 지적 N4): another run may have kept
    # an asset, or a take-down may have landed, since the check above. Without `replace` an
    # existing row is never touched; with it, only an active row is replaced.
    if replace:
        replaceable = ImageAsset.status == "active"
        if replace_blocked is not None:
            replaceable = replaceable | (ImageAsset.blocked_reason == replace_blocked)
        stmt = stmt.on_conflict_do_update(
            index_elements=["kind", "subject"],
            set_={**{k: stmt.excluded[k] for k in values if k not in ("kind", "subject")},
                  "status": "active", "blocked_reason": None, "blocked_at": None,
                  "updated_at": stmt.excluded.fetched_at},
            where=replaceable,
        )
    else:
        stmt = stmt.on_conflict_do_nothing(index_elements=["kind", "subject"])
    if session.execute(stmt.returning(ImageAsset.sha256)).scalar() is None:
        kept = session.scalars(
            select(ImageAsset.sha256).where(ImageAsset.kind == kind, ImageAsset.subject == subject)
        ).first()
        return SavedAsset(kept or sha256, stored=False)
    return SavedAsset(sha256, stored=True)


def set_blocked(
    session: Session, kind: str, subject: str, reason: str | None, *, now: datetime | None = None
) -> bool:
    """Take one asset down (reason kept) or, with reason None, put it back. True if found."""
    blocked = reason is not None
    result = session.execute(
        update(ImageAsset)
        .where(ImageAsset.kind == kind, ImageAsset.subject == subject)
        .values(
            status="blocked" if blocked else "active",
            blocked_reason=reason,
            blocked_at=(now or datetime.now(UTC)) if blocked else None,
            updated_at=now or datetime.now(UTC),
        )
    )
    return result.rowcount > 0


def withdraw_asset(session: Session, kind: str, subject: str, sha256: str, reason: str, *,
                   now: datetime | None = None) -> bool:
    """Take an asset down for a job, only while it is still the active file the job checked
    (same hash): a take-down someone already made, or a file replaced meanwhile, is left as it
    is. True if this call took it down."""
    result = session.execute(
        update(ImageAsset)
        .where(ImageAsset.kind == kind, ImageAsset.subject == subject,
               ImageAsset.status == "active", ImageAsset.sha256 == sha256)
        .values(status="blocked", blocked_reason=reason, blocked_at=now or datetime.now(UTC),
                updated_at=now or datetime.now(UTC))
    )
    return result.rowcount > 0


class AssetIndex:
    """kind + subject -> public URL of the active asset, reloaded at most every TTL seconds
    so API responses do not query the table per team or player. A failed reload keeps the
    last good map until the next TTL instead of failing the response."""

    def __init__(self, load: Callable[[], dict[tuple[str, str], str]], ttl: float) -> None:
        self._load = load
        self._ttl = ttl
        self._lock = threading.Lock()
        self._urls: dict[tuple[str, str], str] = {}
        self._loaded_at = float("-inf")

    def url(self, kind: str, subject: str | int | None) -> str | None:
        if subject is None:
            return None
        with self._lock:
            if time.monotonic() - self._loaded_at >= self._ttl:
                try:
                    self._urls = self._load()
                except Exception:  # noqa: BLE001 - a missing image must not fail the page
                    logger.warning("Image asset index reload failed", exc_info=True)
                self._loaded_at = time.monotonic()
            return self._urls.get((kind, str(subject)))

    def reset(self) -> None:
        with self._lock:
            self._loaded_at = float("-inf")


def load_active_urls(session: Session) -> dict[tuple[str, str], str]:
    rows = session.execute(
        select(ImageAsset.kind, ImageAsset.subject, ImageAsset.sha256).where(
            ImageAsset.status == "active"
        )
    )
    return {(kind, subject): image_url(sha) for kind, subject, sha in rows}


def _load_index() -> dict[tuple[str, str], str]:
    from app.db.session import get_sessionmaker

    with get_sessionmaker()() as session:
        return load_active_urls(session)


# One index per process; API responses ask it for crest, flag and photo URLs.
assets = AssetIndex(_load_index, settings.image_index_ttl_seconds)


def crest_image(team_id: int | None) -> str | None:
    """The team's crest at our address, or None (not kept yet or taken down: placeholder)."""
    return assets.url("crest", team_id)


def flag_image(country: str | None) -> str | None:
    """The flag for a country name as written in the flag seed (`flag_country`)."""
    return assets.url("flag", country)


def player_image(player_id: int | None) -> str | None:
    """A licensed player photo at our address, or None (placeholder). Provider photos are
    never sent (image decision 2026-12-01)."""
    return assets.url("player_photo", player_id)
