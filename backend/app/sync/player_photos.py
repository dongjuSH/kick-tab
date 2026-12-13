"""Player photos from Wikimedia Commons (chat 01, image decision 2026-12-01). Kept in sync_runs.

    uv run python -m app.sync player_photos [player=276] [limit=200] [recheck=1|ambiguous]
        [names=all] [audit=1] [before=2026-12-04T09:00Z]

Players whose photo appears on a screen (squad, player rankings, goalkeeper saves, match
ratings) and who have a birth date are matched once; a player without a photo is asked again
after RECHECK_DAYS (`recheck=1`: now, e.g. after a rule change; `recheck=ambiguous`: only the
namesake cases; `before=<time>` with either: only players last asked before that time, so a run
that stopped midway is resumed by running it again with the same time).
A kept photo is never replaced by a later run, and a taken-down one stays down
(`image_block kind=player_photo subject=<id>`). Requests go one at a time: Wikidata every
SPARQL_INTERVAL, Commons every COMMONS_INTERVAL seconds. A refusal stops the run and keeps what
was saved (`JobPartialFailure`). Matched players' search names are then read once (Wikidata
Korean and English labels and aliases, Korean Wikipedia redirects) for '이미지 출처'.

When every image of a matched item is refused, a crop is shown on its original's passed review
(`judge_crop`, 2026-12-04). The birth-date-and-name match is never relaxed. Every file is also
refused when it is another person's photo (`depicts_someone_else`: Commons says it depicts
another person, not our player, and its name is that person's). `audit=1` applies that test to
the photos already kept first: a failing one is taken down (AUDIT_REASON, only while it is
still the active file checked — a person's take-down is never touched, nothing deleted) and the
player is asked again in the same run; a later correct photo may replace that take-down only.
"""

import logging
import time
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import Text, cast, delete, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.image_asset import ImageAsset
from app.models.player_photo import PlayerNameAlias, PlayerPhoto
from app.models.standings import Player
from app.services.images import ImageStorage, save_asset, withdraw_asset
from app.services.player_photos import (
    CHANGES,
    DATES_PER_QUERY,
    FILES_PER_QUERY,
    OUTSIDE_UNREVIEWED,
    QIDS_PER_QUERY,
    REVIEW_PENDING,
    TITLES_PER_QUERY,
    Candidate,
    FileCredit,
    ItemNames,
    PlayerNames,
    Wikimedia,
    WikimediaError,
    clean_alias,
    depicts_someone_else,
    judge_crop,
    judge_file,
    match_player,
)
from app.services.reference import normalize_name
from app.sync.registry import JobContext, JobPartialFailure, register_job

logger = logging.getLogger(__name__)

RECHECK_DAYS = 30
# WDQS answered 429 after 23 queries 2 s apart (2026-12-04); a refusal is never asked again.
SPARQL_INTERVAL = 10.0
COMMONS_INTERVAL = 1.0
COMMIT_EVERY = 25
# Candidate files judged per player (an item rarely has more than a few images).
MAX_FILES_PER_PLAYER = 10

# Take-down reason of the audit; only a take-down with this reason is replaced by the job.
AUDIT_REASON = "자동 점검: 사진 속 인물이 다른 선수로 표시됨"

# Everyone whose photo a screen can show (guide §6 '이미지' photo paths).
SHOWN_PLAYERS = text("""
    SELECT player_id FROM squad_members
    UNION SELECT player_id FROM player_rankings
    UNION SELECT player_id FROM player_season_stats WHERE position = 'Goalkeeper'
    UNION SELECT (p->'player'->>'id')::int FROM fixture_details d,
        jsonb_array_elements(d.players) b, jsonb_array_elements(b->'players') p
        WHERE d.players IS NOT NULL AND p->'player'->>'id' ~ '^[0-9]+$'
""")


def _targets(session: Session, params: dict, now: datetime,
             also: Iterable[int] = ()) -> list[Player]:
    """Players to ask now; `also`: players the audit just withdrew, asked in the same run."""
    if "player" in params:
        ids = {int(params["player"])}
    else:
        ids = {row[0] for row in session.execute(SHOWN_PLAYERS)}
    recheck = str(params.get("recheck", ""))
    recheck_days = 0 if recheck in ("1", "ambiguous") else RECHECK_DAYS
    asked_before = now - timedelta(days=recheck_days)
    if recheck and "before" in params:
        asked_before = datetime.fromisoformat(str(params["before"]).replace("Z", "+00:00"))
        if asked_before.tzinfo is None:
            raise ValueError("before= needs a time zone, e.g. 2026-12-04T09:00Z")
    query = (
        select(Player)
        .outerjoin(PlayerPhoto, PlayerPhoto.player_id == Player.id)
        .where(Player.id.in_(ids), Player.birth_date.is_not(None))
        .where(
            or_(
                PlayerPhoto.player_id.is_(None),
                (PlayerPhoto.status != "matched")
                & (PlayerPhoto.checked_at < asked_before),
                Player.id.in_(list(also)),
            )
        )
        .order_by(Player.id)
    )
    if recheck == "ambiguous":
        # Players the audit just withdrew are asked too (Codex 검토 2026-12-04).
        query = query.where(or_(PlayerPhoto.status == "ambiguous", Player.id.in_(list(also))))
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
    wiki.before_request = ctx.guard
    counts: dict[str, int] = defaultdict(int)
    try:
        if str(params.get("audit", "")) == "1":
            withdrawn = _audit_kept(session, wiki, now, params, counts)
            counts["withdrawn"] = len(withdrawn)
            players = _targets(session, params, now, also=withdrawn)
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

    # Each group of birth dates is finished (Wikidata, then Commons) before the next one, so a
    # refusal midway keeps every photo found so far (2026-12-04: WDQS 429 after 23 queries).
    storage = ImageStorage()
    try:
        storage.ensure_bucket()
        for start in range(0, len(dates), DATES_PER_QUERY):
            if start:
                time.sleep(SPARQL_INTERVAL)
            chunk = dates[start:start + DATES_PER_QUERY]
            matched = _match_chunk(session, wiki, chunk, by_date, now, counts)
            _keep_photos(session, wiki, storage, matched, now, counts)
    finally:
        storage.close()


def _match_chunk(session: Session, wiki: Wikimedia, chunk: list[date],
                 by_date: dict[date, list[Player]], now: datetime,
                 counts: dict[str, int]) -> list[tuple[Player, Candidate]]:
    """Wikidata: who is who. Players without a match or an image are recorded here."""
    found = wiki.candidates(chunk)
    matched: list[tuple[Player, Candidate]] = []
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
    return matched


def _keep_photos(session: Session, wiki: Wikimedia, storage: ImageStorage,
                 matched: list[tuple[Player, Candidate]], now: datetime,
                 counts: dict[str, int]) -> None:
    """Commons: which files may be shown, then keep one per player."""
    for batch in _file_batches(matched):
        time.sleep(COMMONS_INTERVAL)
        names = [f for _, item in batch for f in _files_of(item)]
        pages = wiki.files(names)
        time.sleep(COMMONS_INTERVAL)
        depicts = _depictions(wiki, names, pages)
        people = _people(wiki, depicts)
        for index, (player, item) in enumerate(batch, 1):
            seen = _Seen(pages, depicts, people, item.qid, _names(player))
            credit, reasons = None, []
            for name in _files_of(item):
                judged = seen.judge(name)
                if isinstance(judged, FileCredit):
                    credit = judged
                    break
                reasons.append(judged)
            if credit is None:
                credit, route = _other_routes(wiki, player, item, seen, reasons)
                if credit is not None:
                    counts[route] += 1
            if credit is None:
                _record(session, player.id, "no_photo", now, qid=item.qid,
                        note="; ".join(reasons))
                counts["no_photo"] += 1
                continue
            time.sleep(COMMONS_INTERVAL)
            try:
                data, content_type = wiki.thumbnail(credit.thumb_url)
                # Only players without a kept photo are asked: an asset they still have
                # was withdrawn by the audit and may be replaced (a person's take-down
                # never is).
                saved = save_asset(session, storage, kind="player_photo",
                                   subject=str(player.id), source_url=credit.source_page,
                                   data=data, content_type=content_type, replace=True,
                                   replace_blocked=AUDIT_REASON, now=now)
            except ValueError as exc:  # unexpected type or size: keep the placeholder
                _record(session, player.id, "no_photo", now, qid=item.qid, note=str(exc))
                counts["no_photo"] += 1
                continue
            if not saved.stored:
                # Taken down meanwhile (by a person) or kept by another run: the credit
                # is recorded only together with the file it belongs to.
                _record(session, player.id, "no_photo", now, qid=item.qid,
                        note="image asset not replaced (taken down or kept)")
                counts["not_stored"] += 1
                continue
            _record(session, player.id, "matched", now, qid=item.qid, credit=credit,
                    note=f"원본 검수: {credit.original_page}" if credit.original_page else None)
            counts["matched"] += 1
            if index % COMMIT_EVERY == 0:
                session.commit()
        session.commit()


def _canonical(name: str, pages: dict[str, dict]) -> str:
    """The file's name after Commons resolved redirects and spelling ('Old.jpg' moved to
    'Chris Willock.jpg'); the asked name when Commons did not answer for it."""
    page = pages.get(name)
    return str(page["title"]).removeprefix("File:") if page and page.get("title") else name


def _depictions(wiki: Wikimedia, names: list[str],
                pages: dict[str, dict]) -> dict[str, set[str]]:
    """Depicts per asked name, read under each file's current name: a moved file keeps its
    structured data under the new name only (Codex 검토 2026-12-04)."""
    canon = {name: _canonical(name, pages) for name in names}
    found = wiki.depictions(set(canon.values()))
    return {name: found[c] for name, c in canon.items() if c in found}


def _people(wiki: Wikimedia, depicts: dict[str, set[str]]) -> dict[str, set[str]]:
    """Every item these files depict that is a person, with their names (asked only when there
    are any). Our own players are included: in one batch, A's photo may depict B (Codex 검토);
    each file is then judged against its own player only."""
    depicted = {q for found in depicts.values() for q in found}
    if not depicted:
        return {}
    time.sleep(COMMONS_INTERVAL)
    return wiki.people(depicted)


@dataclass
class _Seen:
    """What Commons told us about one batch's files, judged for one matched player."""

    pages: dict[str, dict]
    depicts: dict[str, set[str]]
    people: dict[str, set[str]]
    qid: str
    player: PlayerNames

    def judge(self, name: str) -> FileCredit | str:
        """Refused when it is another person's photo (a wrong Wikidata image), otherwise by
        the license rules."""
        if depicts_someone_else(self.depicts.get(name, set()), self.people, self.qid,
                                _canonical(name, self.pages), self.player):
            return "depicts someone else"
        return judge_file(self.pages[name]) if name in self.pages else "file missing"


def _audit_kept(session: Session, wiki: Wikimedia, now: datetime, params: dict,
                counts: dict[str, int]) -> list[int]:
    """Kept photos on screen checked with the depicts test, under each file's current name (a
    file moved after it was kept keeps its structured data under the new name — Codex 재검토
    2026-12-04). A failing one is taken down (AUDIT_REASON) only while it is still the active
    file checked, and only then is its row set to no_photo. A file Commons no longer has is
    counted as `audit_unchecked` and left as it is. Returns the players withdrawn (asked again
    in the same run)."""
    query = (select(PlayerPhoto.player_id, PlayerPhoto.wikidata_qid, PlayerPhoto.commons_file,
                    Player.name, Player.firstname, Player.lastname, ImageAsset.sha256)
             .join(Player, Player.id == PlayerPhoto.player_id)
             .join(ImageAsset, (ImageAsset.kind == "player_photo")
                   & (ImageAsset.subject == cast(PlayerPhoto.player_id, Text)))
             .where(PlayerPhoto.status == "matched", ImageAsset.status == "active")
             .order_by(PlayerPhoto.player_id))
    if "player" in params:
        query = query.where(PlayerPhoto.player_id == int(params["player"]))
    rows = session.execute(query).all()
    withdrawn: list[int] = []
    for start in range(0, len(rows), FILES_PER_QUERY):
        chunk = rows[start:start + FILES_PER_QUERY]
        names = [row.commons_file for row in chunk]
        time.sleep(COMMONS_INTERVAL)
        # Commons answers a deleted file with a page marked missing (or leaves it out).
        pages = {name: page for name, page in wiki.files(names).items()
                 if not page.get("missing")}
        counts["audit_unchecked"] += sum(name not in pages for name in names)
        time.sleep(COMMONS_INTERVAL)
        depicts = _depictions(wiki, names, pages)
        people = _people(wiki, depicts)
        for row in chunk:
            if row.commons_file not in pages:
                continue
            player = PlayerNames(row.name, row.firstname, row.lastname)
            if not depicts_someone_else(depicts.get(row.commons_file, set()), people,
                                        row.wikidata_qid,
                                        _canonical(row.commons_file, pages), player):
                continue
            if not withdraw_asset(session, "player_photo", str(row.player_id), row.sha256,
                                  AUDIT_REASON, now=now):
                continue  # taken down or replaced meanwhile: left as it is
            _record(session, row.player_id, "no_photo", now, qid=row.wikidata_qid,
                    note=f"depicts someone else (audit): {row.commons_file}")
            withdrawn.append(row.player_id)
        session.commit()
    return withdrawn


def _other_routes(wiki: Wikimedia, player: Player, item: Candidate, seen: _Seen,
                  reasons: list[str]) -> tuple[FileCredit | None, str]:
    """A photo of the same matched item by another route, or None (reasons get why).

    A refused outside-source image (or one whose review is pending) that is a crop: its
    original's passed review covers it (`judge_crop`)."""
    pages = seen.pages
    outside = [n for n in _files_of(item)
               if seen.judge(n) in (OUTSIDE_UNREVIEWED, REVIEW_PENDING)]
    if outside:
        time.sleep(COMMONS_INTERVAL)
        # The crop's page is read under its current name (a redirect page names no original).
        asked = {_canonical(n, pages): n for n in outside}
        crops = {asked[c]: original for c, original in wiki.originals(asked).items()
                 if c in asked}
        if crops:
            time.sleep(COMMONS_INTERVAL)
            originals = wiki.files(set(crops.values()))
            for name, original in crops.items():
                judged = (judge_crop(pages[name], originals[original]) if original in originals
                          else "original missing")
                if isinstance(judged, FileCredit):
                    return judged, "via_original"
                reasons.append(judged)
    return None, ""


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
