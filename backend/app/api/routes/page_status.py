"""Whether a public page exists, for the frontend proxy before it renders (10 SEO B).

With Cache Components the page shell is sent first, so a page cannot change its status once
it renders. The proxy asks here first and answers 404 (no such page) or 503 (cannot tell
now) itself. Each kind uses the very rule its page's own API uses, so the two never
disagree: a team as GET /teams/{id} (and its season tabs), a match as GET /fixtures/{id},
a standings page as GET /standings. Only stored data is read; nothing reaches the provider.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.errors import ApiError
from app.api.routes import matches, standings, teams
from app.config import settings
from app.db.session import get_db
from app.schemas.common import DataResponse

router = APIRouter(tags=["page-status"])
Db = Annotated[Session, Depends(get_db)]
Id = Annotated[int | None, Query(gt=0, le=2_147_483_647)]
UNKNOWN = "페이지 상태를 지금 확인할 수 없습니다. 잠시 후 다시 확인해 주세요."
# `/standings` without a league opens the Premier League (frontend `DEFAULT_LEAGUE`), so the
# plain address is checked as that league (Codex N1, 2026-12-05).
DEFAULT_STANDINGS_LEAGUE = 39


@router.get("/page-status")
def read_page_status(
    db: Db,
    kind: Annotated[Literal["team", "match", "standings"], Query()],
    id: Id = None,  # noqa: A002 - the page's own id
    league: Id = None,
    season: Annotated[int | None, Query(ge=1)] = None,
) -> DataResponse[dict[str, str]]:
    """200 the page exists; 404 it does not (the same answer its API gives); 503 it cannot
    be told now (team membership unknown, the store not reachable). Anything else on the
    page (an empty stage, extra or unrelated conditions) is left to the page and to the
    canonical rules (C), never turned into a 404 here."""
    try:
        if kind == "team":
            if id is None:
                raise ApiError(404, "NOT_FOUND", "팀을 찾을 수 없습니다.")
            teams._access(db, id)
            if season is not None:
                teams._season(season)
        elif kind == "match":
            if id is None:
                raise ApiError(404, "NOT_FOUND", matches.NOT_FOUND)
            matches._fixture(db, id)
        else:
            standings._league(
                db, league or DEFAULT_STANDINGS_LEAGUE, season or settings.current_season
            )
    except SQLAlchemyError:
        raise ApiError(503, "UPSTREAM_UNAVAILABLE", UNKNOWN) from None
    return DataResponse(data={"status": "ok"})
