"""GET /api/v1/images/{sha256}: crests, flags and player photos from our own address (chat 01,
image decision 2026-12-01). Browsers reach it through the site's /api proxy, so no visitor
request goes to a provider or to Supabase."""

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.db.session import get_db
from app.services.images import ImageStorage, ImageStorageError, cached_file, served_asset

router = APIRouter(prefix="/images", tags=["images"])
Db = Annotated[Session, Depends(get_db)]

# The address changes with the content, so a year-long cache is safe. The CSP keeps an SVG
# opened directly from running script on our origin; nosniff keeps the declared type.
IMAGE_HEADERS = {
    "Cache-Control": "public, max-age=31536000, immutable",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
    "X-Content-Type-Options": "nosniff",
}
NOT_FOUND = "이미지를 찾을 수 없습니다."


def _from_storage(sha256: str) -> bytes:
    storage = ImageStorage()
    try:
        return storage.download(sha256)
    finally:
        storage.close()


@router.get(
    "/{sha256}",
    response_class=FileResponse,
    responses={200: {"content": {"image/*": {}}, "description": "The image file"}},
)
def read_image(sha256: str, db: Db) -> FileResponse:
    asset = served_asset(db, sha256)
    if asset is None:
        # Unknown, malformed or taken down: the screen shows its placeholder.
        raise ApiError(404, "NOT_FOUND", NOT_FOUND)
    try:
        path = cached_file(asset.sha256, _from_storage)
    except ImageStorageError as error:
        raise ApiError(503, "UPSTREAM_UNAVAILABLE", "이미지를 잠시 불러올 수 없습니다.") from error
    return FileResponse(
        path,
        media_type=asset.content_type,
        headers={**IMAGE_HEADERS, "ETag": f'"{asset.sha256}"'},
    )
