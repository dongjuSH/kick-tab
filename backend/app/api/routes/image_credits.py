"""'이미지 출처' (chat 01, image decision 2026-12-01): the credit of every shown player photo and
the player search that narrows it. Only photos on screen now (matched, not taken down)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.player_photo import PlayerPhoto
from app.models.standings import Player
from app.schemas.image_credits import (
    CreditPlayer,
    CreditPlayersResponse,
    ImageCreditsMeta,
    ImageCreditsResponse,
    PhotoCredit,
    PhotoLicense,
)
from app.services.image_credits import (
    SUGGEST_LIMIT,
    korean_labels,
    search_players,
    shown_photos,
)
from app.services.team_detail import display_text

router = APIRouter(tags=["images"])
Db = Annotated[Session, Depends(get_db)]
PAGE_SIZE = 20
Words = Annotated[str | None, Query(min_length=1, max_length=40, description="Player name")]


@router.get("/image-credits/players")
def search_credit_players(
    db: Db, q: Annotated[str, Query(min_length=1, max_length=40)]
) -> CreditPlayersResponse:
    """Search candidates (autocomplete): players with a shown photo, best first, at most 10."""
    return CreditPlayersResponse(data=[
        CreditPlayer(player_id=m.player_id, name=display_text(m.name) or m.name, name_ko=m.name_ko)
        for m in search_players(db, q)[:SUGGEST_LIMIT]
    ])


@router.get("/image-credits")
def read_image_credits(
    db: Db,
    q: Words = None,
    player: Annotated[
        int | None, Query(gt=0, le=2_147_483_647, description="Picked player")
    ] = None,
    page: Annotated[int, Query(ge=1)] = 1,
) -> ImageCreditsResponse:
    """Author, original page, license (name, version, link) and changes of each shown player
    photo, 20 per page: every photo by player name, the players matching `q` (best first), or
    only `player` (a picked candidate; `q` is then not used). A page past the end is empty."""
    start = (page - 1) * PAGE_SIZE
    shown = shown_photos()
    if player is not None:
        rows = db.execute(shown.where(PlayerPhoto.player_id == player)).all()
        total, rows = len(rows), rows[start:start + PAGE_SIZE]
    elif q:
        ids = [m.player_id for m in search_players(db, q)]
        total, wanted = len(ids), ids[start:start + PAGE_SIZE]
        found = {photo.player_id: (photo, name) for photo, name in
                 db.execute(shown.where(PlayerPhoto.player_id.in_(wanted))).all()}
        rows = [found[i] for i in wanted if i in found]
    else:
        total = db.scalar(select(func.count()).select_from(shown.subquery())) or 0
        rows = db.execute(
            shown.order_by(Player.name, Player.id).offset(start).limit(PAGE_SIZE)
        ).all()
    labels = korean_labels(db, [photo.player_id for photo, _ in rows])
    return ImageCreditsResponse(
        data=[_credit(photo, name, labels.get(photo.player_id)) for photo, name in rows],
        meta=ImageCreditsMeta(page=page, size=PAGE_SIZE, total=total),
    )


def _credit(photo: PlayerPhoto, name: str, name_ko: str | None) -> PhotoCredit:
    return PhotoCredit(
        player_id=photo.player_id,
        player_name=display_text(name) or name,
        player_name_ko=name_ko,
        file=photo.commons_file,
        source_page=photo.source_page,
        author=photo.author,
        # The uploader is named only when it is someone else than the author.
        uploader=photo.uploader
        if (photo.uploader or "").casefold() != photo.author.casefold() else None,
        license=PhotoLicense(
            name=photo.license_name, version=photo.license_version, url=photo.license_url
        ),
        changes=photo.changes,
    )
