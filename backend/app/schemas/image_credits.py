"""'이미지 출처' responses (chat 01, image decision 2026-12-01, guide §6 '이미지')."""

from pydantic import Field

from app.schemas.common import ApiModel


class PhotoLicense(ApiModel):
    name: str  # "CC BY-SA"
    version: str  # "4.0"
    url: str


class PhotoCredit(ApiModel):
    """One shown player photo and what its license asks us to state. The photo itself is not
    repeated here: it is shown only next to the player's own records."""

    player_id: int
    player_name: str
    # Korean name (Wikidata label), when there is one.
    player_name_ko: str | None
    # Commons file name and its description page (the original source).
    file: str
    source_page: str
    author: str
    # The account that uploaded the file, when it differs from the author.
    uploader: str | None
    license: PhotoLicense
    changes: str


class ImageCreditsMeta(ApiModel):
    page: int
    size: int
    total: int


class ImageCreditsResponse(ApiModel):
    data: list[PhotoCredit]
    meta: ImageCreditsMeta


class CreditPlayer(ApiModel):
    """A search candidate: a player with a shown photo."""

    player_id: int
    name: str
    name_ko: str | None


class CreditPlayersResponse(ApiModel):
    data: list[CreditPlayer]
    meta: dict[str, object] = Field(default_factory=dict)
