"""'이미지 출처' (chat 01, image decision 2026-12-01): the shown player photos and their search.

Only photos on screen now are listed: a matched credit whose asset is active (a taken-down
photo leaves the list at once). The search works like the team search: the typed words, with
spaces, case and accents ignored, are looked for in the player's API-Football name and in his
Korean names (Wikidata label and aliases, Korean Wikipedia redirects; no hand-made nicknames),
exact before prefix before contained.
"""

from dataclasses import dataclass

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.models.image_asset import ImageAsset
from app.models.player_photo import PlayerNameAlias, PlayerPhoto
from app.models.standings import Player
from app.services.reference import normalize_name
from app.services.team_search import match_rank

SUGGEST_LIMIT = 10


def shown_photos() -> Select:
    """(PlayerPhoto, Player.name) of every photo on screen now."""
    return (
        select(PlayerPhoto, Player.name)
        .join(Player, Player.id == PlayerPhoto.player_id)
        .join(
            ImageAsset,
            (ImageAsset.kind == "player_photo")
            & (ImageAsset.subject == func.cast(PlayerPhoto.player_id, ImageAsset.subject.type))
            & (ImageAsset.status == "active"),
        )
        .where(PlayerPhoto.status == "matched")
    )


def korean_labels(session: Session, player_ids: list[int]) -> dict[int, str]:
    if not player_ids:
        return {}
    rows = session.execute(
        select(PlayerNameAlias.player_id, PlayerNameAlias.alias).where(
            PlayerNameAlias.player_id.in_(player_ids), PlayerNameAlias.is_label
        )
    )
    return {player_id: alias for player_id, alias in rows}


@dataclass(frozen=True)
class PlayerMatch:
    player_id: int
    name: str
    name_ko: str | None


def search_players(session: Session, raw_query: str) -> list[PlayerMatch]:
    """Players with a shown photo whose name contains the words, best first (the team search
    order: exact > prefix > contained, then names that start with the words, then players with
    a Korean name, then the shown name)."""
    query = normalize_name(raw_query)
    if not query:
        return []
    shown = shown_photos().subquery()
    names = {pid: name for pid, name in session.execute(select(shown.c.player_id, shown.c.name))}
    best: dict[int, int] = {}

    def consider(player_id: int, name: str) -> None:
        rank = match_rank(query, name)
        if rank is not None:
            best[player_id] = min(rank, best.get(player_id, rank))

    for player_id, name in names.items():
        consider(player_id, normalize_name(name))
    aliases = session.execute(
        select(PlayerNameAlias.player_id, PlayerNameAlias.normalized).where(
            PlayerNameAlias.player_id.in_(select(shown.c.player_id)),
            PlayerNameAlias.normalized.contains(query, autoescape=True),
        )
    )
    for player_id, normalized in aliases:
        consider(player_id, normalized)
    labels = korean_labels(session, list(best))

    def order(player_id: int) -> tuple[int, bool, bool, str]:
        display = labels.get(player_id) or names[player_id]
        return (
            best[player_id],
            not normalize_name(display).startswith(query),
            player_id not in labels,
            display,
        )

    return [PlayerMatch(p, names[p], labels.get(p)) for p in sorted(best, key=order)]
