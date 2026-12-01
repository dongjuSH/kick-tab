"""Player photos from Wikimedia Commons (chat 01, image decision 2026-12-01). Kept in sync_runs.

    uv run python -m app.sync player_photos [player=276] [limit=200] [recheck=1|ambiguous]
        [names=all]

Players whose photo appears on a screen (squad, player rankings, goalkeeper saves, match
ratings) and who have a birth date are matched once; a player without a photo is asked again
after RECHECK_DAYS (`recheck=1`: now, e.g. after a rule change; `recheck=ambiguous`: only the
namesake cases). A kept photo is never replaced by a later run, and a taken-down one stays down
(`image_block kind=player_photo subject=<id>`). Requests go one at a time: Wikidata every
SPARQL_INTERVAL, Commons every COMMONS_INTERVAL seconds. A refusal stops the run and keeps what
was saved (`JobPartialFailure`). Matched players' search names are then read once (Wikidata
Korean and English labels and aliases, Korean Wikipedia redirects) for '이미지 출처'.
"""

import logging
import time
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import delete, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.player_photo import PlayerNameAlias, PlayerPhoto
from app.models.standings import Player
from app.services.images import ImageStorage, save_asset
from app.services.player_photos import (
    CHANGES,
    DATES_PER_QUERY,
    FILES_PER_QUERY,
    QIDS_PER_QUERY,
    TITLES_PER_QUERY,
    Candidate,
    FileCredit,
    ItemNames,
    PlayerNames,
    Wikimedia,
    WikimediaError,
    clean_alias,
    judge_file,
    match_player,
)
from app.services.reference import normalize_name
from app.sync.registry import JobContext, JobPartialFailure, register_job

logger = logging.getLogger(__name__)

RECHECK_DAYS = 30
SPARQL_INTERVAL = 2.0
COMMONS_INTERVAL = 1.0
COMMIT_EVERY = 25
# Candidate files judged per player (an item rarely has more than a few images).
MAX_FILES_PER_PLAYER = 10

# Everyone whose photo a screen can show (guide §6 '이미지' photo paths).
SHOWN_PLAYERS = text("""
    SELECT player_id FROM squad_members
    UNION SELECT player_id FROM player_rankings
    UNION SELECT player_id FROM player_season_stats WHERE position = 'Goalkeeper'
    UNION SELECT (p->'player'->>'id')::int FROM fixture_details d,
        jsonb_array_elements(d.players) b, jsonb_array_elements(b->'players') p
        WHERE d.players IS NOT NULL AND p->'player'->>'id' ~ '^[0-9]+$'
""")


def _targets(session: Session, params: dict, now: datetime) -> list[Player]:
    if "player" in params:
        ids = {int(params["player"])}
    else:
        ids = {row[0] for row in session.execute(SHOWN_PLAYERS)}
    recheck = str(params.get("recheck", ""))
    recheck_days = 0 if recheck in ("1", "ambiguous") else RECHECK_DAYS
    query = (
        select(Player)
        .outerjoin(PlayerPhoto, PlayerPhoto.player_id == Player.id)
        .where(Player.id.in_(ids), Player.birth_date.is_not(None))
        .where(
            or_(
                PlayerPhoto.player_id.is_(None),
                (PlayerPhoto.status != "matched")
                & (PlayerPhoto.checked_at < now - timedelta(days=recheck_days)),
            )
        )
        .order_by(Player.id)
    )
    if recheck == "ambiguous":
        query = query.where(PlayerPhoto.status == "ambiguous")
    if "limit" in params:
        query = query.limit(int(params["limit"]))
    return list(session.scalars(query))


def _record(session: Session, player_id: int, status: str, now: datetime, *,
            qid: str | None = None, credit: FileCredit | None = None,
            note: str | None = None) -> None:
    values = {
        "player_id": player_id,
        "status": status,
        "wikidata_qid": qid,
        "commons_file": credit.file if credit else None,
        "source_page": credit.source_page if credit else None,
        "author": credit.author if credit else None,
        "uploader": credit.uploader if credit else None,
        "license_name": credit.license_name if credit else None,
        "license_version": credit.license_version if credit else None,
        "license_url": credit.license_url if credit else None,
        "changes": CHANGES if credit else None,
        "note": note[:300] if note else None,
        "checked_at": now,
        "updated_at": now,
    }
    stmt = insert(PlayerPhoto).values(**values)
    session.execute(stmt.on_conflict_do_update(
        index_elements=["player_id"],
        set_={k: stmt.excluded[k] for k in values if k != "player_id"},
    ))


def _files_of(item: Candidate) -> list[str]:
    """The item's images in a fixed order, at most MAX_FILES_PER_PLAYER of them."""
    return sorted(item.files)[:MAX_FILES_PER_PLAYER]


def _file_batches(
    matched: list[tuple[Player, Candidate]],
) -> list[list[tuple[Player, Candidate]]]:
    """Players grouped so one Commons request names at most FILES_PER_QUERY files (an item
    can have several images; Commons refuses more titles than that)."""
    batches: list[list[tuple[Player, Candidate]]] = []
    current: list[tuple[Player, Candidate]] = []
    count = 0
    for player, item in matched:
        files = len(_files_of(item))
        if current and count + files > FILES_PER_QUERY:
            batches.append(current)
            current, count = [], 0
        current.append((player, item))
        count += files
    if current:
        batches.append(current)
    return batches


def _names(player: Player) -> PlayerNames:
    return PlayerNames(player.name, player.firstname, player.lastname)


@register_job(
    "player_photos",
    description="Match shown players to Wikidata, keep licensed Commons photos and Korean names",
    # 05:00 KST daily, after the squad and statistics jobs; only unmatched players are asked.
    schedule={"trigger": "cron", "hour": 20, "minute": 0},
)
def sync_player_photos(ctx: JobContext) -> None:
    session = ctx.session
    now = datetime.now(UTC)
    params = dict(ctx.params)
    players = _targets(session, params, now)
    wiki = Wikimedia()
    counts: dict[str, int] = defaultdict(int)
    try:
        if players:
            _collect_photos(session, wiki, players, now, counts)
        counts["named"] = _collect_names(session, wiki, now, params)
    except WikimediaError as exc:
        session.commit()
        raise JobPartialFailure(f"stopped: {exc}; saved {dict(counts)}") from exc
    finally:
        ctx.other_api_requests += wiki.requests
        wiki.close()
    logger.info("Player photos: %d players checked, %s", len(players), dict(counts))


def _collect_photos(session: Session, wiki: Wikimedia, players: list[Player], now: datetime,
                    counts: dict[str, int]) -> None:
    by_date: dict[date, list[Player]] = defaultdict(list)
    for player in players:
        by_date[player.birth_date].append(player)
    dates = sorted(by_date)

    # 1. Wikidata: who is who.
    matched: list[tuple[Player, Candidate]] = []
    for start in range(0, len(dates), DATES_PER_QUERY):
        if start:
            time.sleep(SPARQL_INTERVAL)
        chunk = dates[start:start + DATES_PER_QUERY]
        found = wiki.candidates(chunk)
        for born in chunk:
            for player in by_date[born]:
                status, item = match_player(_names(player), found.get(born, {}).values())
                if item is None:
                    _record(session, player.id, status, now)
                    counts[status] += 1
                elif not item.files:
                    _record(session, player.id, "no_photo", now, qid=item.qid,
                            note="Wikidata 대표 사진 없음")
                    counts["no_photo"] += 1
                else:
                    matched.append((player, item))
        session.commit()

    # 2. Commons: which files may be shown, then keep one per player.
    storage = ImageStorage()
    try:
        storage.ensure_bucket()
        for batch in _file_batches(matched):
            time.sleep(COMMONS_INTERVAL)
            pages = wiki.files(f for _, item in batch for f in _files_of(item))
            for index, (player, item) in enumerate(batch, 1):
                credit, reasons = None, []
                for name in _files_of(item):
                    judged = judge_file(pages[name]) if name in pages else "file missing"
                    if isinstance(judged, FileCredit):
                        credit = judged
                        break
                    reasons.append(judged)
                if credit is None:
                    _record(session, player.id, "no_photo", now, qid=item.qid,
                            note="; ".join(reasons))
                    counts["no_photo"] += 1
                    continue
                time.sleep(COMMONS_INTERVAL)
                try:
                    data, content_type = wiki.thumbnail(credit.thumb_url)
                    save_asset(session, storage, kind="player_photo", subject=str(player.id),
                               source_url=credit.source_page, data=data,
                               content_type=content_type, now=now)
                except ValueError as exc:  # unexpected type or size: keep the placeholder
                    _record(session, player.id, "no_photo", now, qid=item.qid, note=str(exc))
                    counts["no_photo"] += 1
                    continue
                _record(session, player.id, "matched", now, qid=item.qid, credit=credit)
                counts["matched"] += 1
                if index % COMMIT_EVERY == 0:
                    session.commit()
            session.commit()
    finally:
        storage.close()


def _collect_names(session: Session, wiki: Wikimedia, now: datetime, params: dict) -> int:
    """Search names of matched players not read yet: the Wikidata Korean label (shown) and
    aliases, the English label and aliases, and the Korean Wikipedia redirects to the item's
    article. Returns players read."""
    query = select(PlayerPhoto.player_id, PlayerPhoto.wikidata_qid).where(
        PlayerPhoto.status == "matched"
    )
    # `names=all`: read every matched player's names again (e.g. after a rule change).
    if str(params.get("names", "")) != "all":
        query = query.where(PlayerPhoto.names_checked_at.is_(None))
    if "player" in params:
        query = query.where(PlayerPhoto.player_id == int(params["player"]))
    by_qid: dict[str, list[int]] = defaultdict(list)
    for player_id, qid in session.execute(query):
        by_qid[qid].append(player_id)
    qids = sorted(by_qid)
    for start in range(0, len(qids), QIDS_PER_QUERY):
        time.sleep(SPARQL_INTERVAL)
        chunk = qids[start:start + QIDS_PER_QUERY]
        found = wiki.item_names(chunk)
        articles = {names.article: qid for qid, names in found.items() if names.article}
        titles = sorted(articles)
        for at in range(0, len(titles), TITLES_PER_QUERY):
            time.sleep(COMMONS_INTERVAL)
            for title, others in wiki.redirects(titles[at:at + TITLES_PER_QUERY]).items():
                if title in articles:
                    found[articles[title]].names.update(others)
        for qid in chunk:
            names = found.get(qid, ItemNames())
            for player_id in by_qid[qid]:
                _store_names(session, player_id, names)
        session.execute(
            update(PlayerPhoto)
            .where(PlayerPhoto.player_id.in_([p for q in chunk for p in by_qid[q]]))
            .values(names_checked_at=now)
        )
        session.commit()
    return sum(len(by_qid[q]) for q in qids)


def _store_names(session: Session, player_id: int, names: ItemNames) -> None:
    rows: dict[str, dict] = {}
    label = clean_alias(names.label) if names.label else None
    for name in sorted(names.names):
        alias = clean_alias(name)
        key = normalize_name(alias)
        if key and key not in rows:
            rows[key] = {"player_id": player_id, "normalized": key, "alias": alias,
                         "is_label": alias == label}
    if label and normalize_name(label) in rows:
        rows[normalize_name(label)].update(alias=label, is_label=True)
    session.execute(delete(PlayerNameAlias).where(PlayerNameAlias.player_id == player_id))
    if rows:
        session.execute(insert(PlayerNameAlias).values(list(rows.values())))
