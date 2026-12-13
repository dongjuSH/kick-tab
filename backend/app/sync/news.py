"""News sync: Brave Search news per league/UEFA query -> classify -> store (P-08, 2026-12-01).

One request per query (competition) when it is due (2026-12-03). The job runs every hour on
the hour; a query is due when its latest slot of the KST day has passed without a request:
slots every NEWS_MATCHDAY_INTERVAL_HOURS from 00:00 KST on a day its competition has a
match (KST date), every NEWS_OFFDAY_INTERVAL_HOURS otherwise. After downtime each query
therefore gets one request for its latest slot, never one per missed slot. A transient
failure (timeout, connection, 5xx) is retried once in the same run; otherwise a failed
query waits for its next slot. Stored: title, source domain, original link and publish time
only, until NEWS_RETENTION_HOURS after publication; the provider description is read in memory for
classification and never stored. The same article from several queries (same normalized
URL, or the same title syndicated under another URL) is stored once.

Before every request, retries included, the run checks our own request count against the
daily limit (NEWS_DAILY_REQUEST_LIMIT, KST day) and the monthly spend stop
(NEWS_MONTHLY_BUDGET_USD at NEWS_COST_PER_1000_USD, UTC month = Brave billing month, free
credit not counted): reaching either stops collection for that day / month. Every run of
the job (scheduled or manual) is a sync_runs row, so every request it sends is counted.
Visitors never trigger a request; the API serves stored rows only.
"""

import hashlib
import logging
import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import settings
from app.core.kst import KST, kst_today
from app.models.fixture import Fixture
from app.models.news import NewsArticle, NewsArticleTeam
from app.models.reference import TeamAlias, TeamCompetitionSeason
from app.models.sync_run import SyncRun
from app.notifications.discord import NewsAlertNotice, notify_news
from app.providers.brave_news import (
    BraveNewsClient,
    BraveNewsConfigError,
    BraveNewsError,
    BraveNewsStopped,
    BraveNewsTransient,
    listed_source,
)
from app.services.news_classify import (
    AliasIndex,
    classify,
    names_other_competition,
    plain_text,
    uefa_in_headline,
)
from app.sync.registry import JobContext, JobPartialFailure, register_job

logger = logging.getLogger(__name__)

# Query -> the competition whose fixtures set its refresh interval.
QUERY_COMPETITIONS = {
    "프리미어리그": 39,
    "라리가": 140,
    "세리에A": 135,
    "분데스리가": 78,
    "리그앙": 61,
    "챔피언스리그": 2,
    "유로파리그": 3,
    "컨퍼런스리그": 848,
}
QUERIES = tuple(QUERY_COMPETITIONS)
# A day whose only fixtures of the competition are called off is not a matchday.
_NOT_PLAYED = ("cancelled", "postponed")
# sync_runs.params key: one [query, ISO time] per request the run sent, retries included
# (Codex 2026-12-03: counted by the request's own time, not the run's start, so a run that
# starts just before midnight or a month's end counts its later requests in the new period).
REQUESTS = "requests"
# No run lasts this long (hourly job, one instance at a time): runs started this much before
# a period may hold requests inside it.
RUN_SPAN = timedelta(hours=1)
# sync_runs.params key: when a request limit stopped the run (its day / month for the
# one-alert-per-period check, not the run's start; Codex 2026-12-03).
STOPPED_AT = "stopped_at"
_TRACKING = ("utm_", "fbclid", "gclid")
# Brave titles are page <title>s: the site and section often follow the headline
# ("… - 마이데일리", "… < 해외축구 < 뉴스 < 기사본문 - 포포투", "… | 위키트리",
# "… : 라리가 : 재경일보"). Only such tails at the very end are cut (user decision 2026-12-03).
_TITLE_TAILS = (
    re.compile(r"\s+<\s+[^<>]+(?:\s+<\s+[^<>]+)*?\s+<\s+기사본문.*$"),  # breadcrumb
    re.compile(r"(?:\s+:\s+[^:]{1,15}){2}$"),  # " : 섹션 : 매체"
    # " | 매체", " - 매체": a site name of one or two words only ("손흥민 - 토트넘 레전드의
    # 귀환" keeps its tail).
    re.compile(r"\s+\|\s+[^|\s]{1,20}(?:\s[^|\s]{1,20})?$"),
    re.compile(r"\s+-\s+[^-\s]{1,20}(?:\s[^-\s]{1,20})?$"),
)
# Failed refreshes in a row (limit stops not counted) that send one operator alert.
FAILURE_ALERT_AFTER = 3
# Prefix of the stored summary of a run stopped by a limit (sync_runs.error_summary).
STOPPED = "Stopped:"


def normalize_url(url: str) -> str | None:
    """http(s) only; lowercase host without www./m., no fragment or tracking params."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username:
        return None
    host = parts.hostname.lower()
    for prefix in ("www.", "m."):
        if host.startswith(prefix):
            host = host[len(prefix) :]
    query = urlencode(
        [(k, v) for k, v in parse_qsl(parts.query) if not k.lower().startswith(_TRACKING)]
    )
    return urlunsplit(("https", host, parts.path.rstrip("/") or "/", query, ""))


def url_hash(normalized: str) -> str:
    return hashlib.sha256(normalized.encode()).hexdigest()


def headline(title: str) -> str:
    """The headline without the site / section tail Brave's page titles carry."""
    text = plain_text(title)
    for tail in _TITLE_TAILS:
        cut = tail.sub("", text).strip()
        if len(cut) >= 10:  # never leave a stub of a headline
            text = cut
    return text


# A headline judged on its own may lack a badge or team (Korean headlines rarely name the
# competition, a player's name is not a team): only these reasons mean "not football news".
_NOT_FOOTBALL = frozenset({"no_football_context", "other_sport", "women", "low_quality"})


def football_headline(
    title: str, index: AliasIndex, participation: dict[int, frozenset[int]]
) -> bool:
    """The headline alone reads as football news (user decision 2026-12-03)."""
    return classify(title, "", index, participation).excluded_reason not in _NOT_FOOTBALL


# Every hour on the hour (KST is a whole-hour offset, so UTC hours are KST hours); the run
# sends requests only for the queries that are due, and a precheck skips an hour with none.
NEWS_SCHEDULE = {"trigger": "cron", "minute": 0}


def kst_midnight(now: datetime) -> datetime:
    return now.astimezone(KST).replace(hour=0, minute=0, second=0, microsecond=0)


def latest_slot(now: datetime, interval_hours: int) -> datetime:
    """The last refresh time at or before `now`: 00:00 KST plus whole intervals."""
    hours = now.astimezone(KST).hour // interval_hours * interval_hours
    return kst_midnight(now) + timedelta(hours=hours)


def matchday_competitions(session: Session, day: date) -> set[int]:
    """Competitions of the queries with a match on this KST date."""
    return set(session.scalars(
        select(Fixture.competition_id).distinct().where(
            Fixture.competition_id.in_(QUERY_COMPETITIONS.values()),
            Fixture.kickoff_date_kst == day,
            Fixture.status.not_in(_NOT_PLAYED),
        )
    ))


def interval_hours(competition_id: int, matchdays: set[int]) -> int:
    if competition_id in matchdays:
        return settings.news_matchday_interval_hours
    return settings.news_offday_interval_hours


def _requests_since(session: Session, since: datetime) -> list[tuple[str | None, datetime]]:
    """(query, time) of every recorded request at or after `since`. A run without request
    times (stored before 2026-12-03) counts its requests at its start, query unknown."""
    rows = session.execute(
        select(SyncRun.started_at, SyncRun.api_requests, SyncRun.params[REQUESTS]).where(
            SyncRun.job == "news", SyncRun.started_at >= since - RUN_SPAN
        )
    ).all()
    found: list[tuple[str | None, datetime]] = []
    for started_at, count, requests in rows:
        if isinstance(requests, list):
            found += [(query, datetime.fromisoformat(at)) for query, at in requests]
        else:
            found += [(None, started_at)] * count
    return [(query, at) for query, at in found if at >= since]


def last_sent(session: Session, now: datetime) -> dict[str, datetime]:
    """When each query last got a request today (KST); slots never reach back further."""
    sent: dict[str, datetime] = {}
    for query, at in _requests_since(session, kst_midnight(now)):
        if query is not None and (query not in sent or at > sent[query]):
            sent[query] = at
    return sent


def due_queries(session: Session, now: datetime) -> list[str]:
    """Queries whose latest slot has passed without a request (failed ones included:
    they wait for the next slot)."""
    matchdays = matchday_competitions(session, kst_today(now))
    sent = last_sent(session, now)
    return [
        query
        for query, competition_id in QUERY_COMPETITIONS.items()
        if query not in sent
        or sent[query] < latest_slot(now, interval_hours(competition_id, matchdays))
    ]


def _forced(params: Mapping[str, Any]) -> bool:
    """`force=true` (manual run): every query now, whether due or not."""
    return str(params.get("force", "")).strip().lower() in ("1", "true", "yes")


def _any_due(session: Session, params: Mapping[str, Any]) -> bool:
    """Precheck: a query is due, unless a limit already stopped collection for this KST
    day / UTC month (no row and no request every hour until the limit resets)."""
    if _forced(params):
        return True
    now = datetime.now(UTC)
    if not due_queries(session, now):
        return False
    kind = limit_reached(recorded_usage(session, now))
    return not (kind and _stopped_already(session, kind, now))


@dataclass(frozen=True)
class Usage:
    """Brave requests sent in this KST day and this UTC month (by each request's time)."""

    today: int
    month: int


def _month_start(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def recorded_usage(
    session: Session, now: datetime, own: Iterable[datetime] = ()
) -> Usage:
    """Recorded requests plus `own`, the running job's requests not yet saved."""
    day, month = kst_midnight(now), _month_start(now)
    times = [at for _, at in _requests_since(session, min(day, month))] + list(own)
    return Usage(sum(at >= day for at in times), sum(at >= month for at in times))


def limit_reached(usage: Usage) -> str | None:
    """'daily' / 'monthly' when one more request would go over a limit, else None."""
    if usage.today + 1 > settings.news_daily_request_limit:
        return "daily"
    cost = (usage.month + 1) * settings.news_cost_per_1000_usd / 1000
    if cost > settings.news_monthly_budget_usd:
        return "monthly"
    return None


def _stop_summary(kind: str, usage: Usage) -> str:
    if kind == "daily":
        return (
            f"{STOPPED} daily request limit {settings.news_daily_request_limit} "
            f"({usage.today} used today, KST)"
        )
    spent = usage.month * settings.news_cost_per_1000_usd / 1000
    return (
        f"{STOPPED} monthly budget ${settings.news_monthly_budget_usd:g} "
        f"(${spent:.2f} used this month, UTC)"
    )


def _stopped_already(session: Session, kind: str, now: datetime) -> bool:
    """A run of this KST day (daily limit) or UTC month (spend stop) was stopped by it."""
    since = kst_midnight(now) if kind == "daily" else _month_start(now)
    rows = session.execute(
        select(SyncRun.started_at, SyncRun.params[STOPPED_AT]).where(
            SyncRun.job == "news",
            SyncRun.started_at >= since - RUN_SPAN,
            SyncRun.error_summary.contains(f"{STOPPED} {kind}"),
        )
    ).all()
    return any(
        (datetime.fromisoformat(at) if isinstance(at, str) else started_at) >= since
        for started_at, at in rows
    )


def _alert_stop_once(session: Session, kind: str, summary: str, now: datetime) -> None:
    """One alert per KST day (daily limit) or UTC month (spend stop), not one per run."""
    if _stopped_already(session, kind, now):
        return
    title = (
        "뉴스 수집 중지 · 하루 호출 상한" if kind == "daily" else "뉴스 수집 중지 · 월 사용액 기준"
    )
    notify_news(NewsAlertNotice(title, summary, now))


def _alert_repeated_failure(session: Session, summary: str, now: datetime) -> None:
    """Alert once when this failure makes FAILURE_ALERT_AFTER failed refreshes in a row."""
    earlier = session.execute(
        select(SyncRun.status, SyncRun.error_summary)
        .where(SyncRun.job == "news", SyncRun.status.in_(("succeeded", "failed")))
        .order_by(SyncRun.started_at.desc())
        .limit(FAILURE_ALERT_AFTER)
    ).all()

    def failure(row: tuple[str, str | None]) -> bool:
        return row[0] == "failed" and STOPPED not in (row[1] or "")

    streak = [failure(row) for row in earlier]
    previous = FAILURE_ALERT_AFTER - 1
    if len(streak) >= previous and all(streak[:previous]) and not (
        len(streak) > previous and streak[previous]
    ):
        notify_news(NewsAlertNotice(
            "뉴스 수집 연속 실패",
            f"{FAILURE_ALERT_AFTER}회 연속 실패 — 마지막: {summary}",
            now,
        ))


def _alias_index(session: Session) -> AliasIndex:
    rows = session.execute(
        select(TeamAlias.alias, TeamAlias.team_id).where(
            TeamAlias.for_news, TeamAlias.ambiguous.is_(False)
        )
    ).all()
    return AliasIndex.build((alias, team_id) for alias, team_id in rows)


def _participation(session: Session) -> dict[int, frozenset[int]]:
    """Current-season competitions per team (league and UEFA team lists, seen fixtures)."""
    rows = session.execute(
        select(TeamCompetitionSeason.team_id, TeamCompetitionSeason.competition_id).where(
            TeamCompetitionSeason.season == settings.current_season
        )
    ).all()
    grouped: dict[int, set[int]] = {}
    for team_id, competition_id in rows:
        grouped.setdefault(team_id, set()).add(competition_id)
    return {team: frozenset(ids) for team, ids in grouped.items()}


def reapply_rules(
    session: Session, index: AliasIndex, participation: dict[int, frozenset[int]],
    now: datetime,
) -> None:
    """Stored articles follow the current rules as far as the headline allows (the description
    is not kept): the site tail is cut; a source off the list or a headline that is not
    football goes; team links are the headline's teams; a competition with no badge named
    first in the headline, or a UEFA badge the headline does not support, drops the badge; a missing
    badge the headline alone gives is added (an article stored under an older rule); an
    article left with neither badge nor team goes, and so does a later copy of a title.
    """
    stored = session.scalars(
        select(NewsArticle)
        .where(NewsArticle.expires_at > now, NewsArticle.fetched_at < now)
        .order_by(NewsArticle.id)
    ).all()
    kept_titles: set[str] = set()
    for article in stored:
        article.title = headline(article.title)
        by_title = classify(article.title, "", index, participation)
        if (names_other_competition(article.title) and by_title.badge is None) or (
            article.badge == "UEFA" and not uefa_in_headline(article.title, index, participation)
        ):
            article.badge = None
        elif article.badge is None:
            article.badge = by_title.badge
        teams = by_title.team_ids
        if not (
            listed_source(article.source_domain)
            and football_headline(article.title, index, participation)
            and (article.badge is not None or teams)
        ) or title_key(article.title) in kept_titles:
            # Cutting the tail can make two stored titles equal (Codex 2026-12-03): the
            # earliest article that stays takes the title, later copies go.
            session.delete(article)
            continue
        kept_titles.add(title_key(article.title))
        session.execute(
            delete(NewsArticleTeam).where(
                NewsArticleTeam.article_id == article.id, NewsArticleTeam.team_id.not_in(teams)
            )
        )
        if teams:
            session.execute(
                insert(NewsArticleTeam)
                .values([{"article_id": article.id, "team_id": t} for t in teams])
                .on_conflict_do_nothing()
            )


def title_key(title: str) -> str:
    """Duplicate key of a (cleaned) headline."""
    return " ".join(unicodedata.normalize("NFKC", title).casefold().split())


def _client() -> BraveNewsClient:
    return BraveNewsClient()


@register_job(
    "news",
    description="Brave news per league/UEFA query when due (hourly check; force=true: all 8)",
    schedule=NEWS_SCHEDULE,
    precheck=_any_due,
)
def sync_news(ctx: JobContext) -> None:
    session = ctx.session
    now = datetime.now(UTC)
    retention = timedelta(hours=settings.news_retention_hours)
    index = _alias_index(session)
    participation = _participation(session)
    # Stored rows first follow the current rules (cleaned titles, so the duplicate check
    # below compares like with like).
    reapply_rules(session, index, participation, now)
    seen_hashes = set(session.scalars(select(NewsArticle.url_hash)))
    seen_titles = {title_key(title) for title in session.scalars(select(NewsArticle.title))}
    queries = list(QUERIES) if _forced(ctx.params) else due_queries(session, now)
    sent: list[tuple[str, datetime]] = []
    failed: list[str] = []
    stopped: str | None = None
    usage = Usage(0, 0)
    stats = {"fetched": 0, "stored": 0, "duplicate": 0, "excluded": 0, "old": 0}

    client = _client()
    try:
        for query in queries:
            items, halt = None, False
            for attempt in (1, 2):
                # Checked at the request's own time: a run crossing midnight (KST) or a
                # month's end (UTC) counts against the new period from then on.
                client.pace()
                while True:
                    checked_at = datetime.now(UTC)
                    usage = recorded_usage(session, checked_at, (t for _, t in sent))
                    # The DB round-trip can cross midnight or a month's end too. Use the
                    # time after it; if its accounting period changed, read that period
                    # again before deciding whether this request may be sent.
                    at = datetime.now(UTC)
                    if (
                        kst_midnight(at) == kst_midnight(checked_at)
                        and _month_start(at) == _month_start(checked_at)
                    ):
                        break
                stopped = limit_reached(usage)
                if stopped:
                    ctx.recorded[STOPPED_AT] = at.isoformat()
                    break
                before = client.request_count
                try:
                    ctx.guard()
                    items = client.search(query)
                    break
                except BraveNewsTransient as exc:
                    # Timeout, connection or 5xx: one more try now, then the next slot.
                    logger.warning("news query failed (try %s): %s", attempt, exc)
                    if attempt == 2:
                        failed.append(query)
                except (BraveNewsStopped, BraveNewsConfigError):
                    # No key, or the provider refused the key / plan / rate: no further calls.
                    failed.append(query)
                    halt = True
                    break
                except BraveNewsError as exc:
                    logger.warning("news query failed: %s", exc)
                    failed.append(query)
                    break
                finally:
                    ctx.other_api_requests = client.request_count
                    if client.request_count > before:
                        sent.append((query, at))
                        ctx.recorded[REQUESTS] = [[q, t.isoformat()] for q, t in sent]
            if stopped or halt:
                break
            if items is None:
                continue
            for item in items:
                stats["fetched"] += 1
                link = normalize_url(item.url)
                title = headline(item.title)
                published = item.published_at
                if not link or not title or published is None:
                    stats["excluded"] += 1
                    continue
                if published + retention <= now:
                    stats["old"] += 1
                    continue
                digest = url_hash(link)
                if digest in seen_hashes or title_key(title) in seen_titles:
                    stats["duplicate"] += 1
                    continue
                # "Is this football" is judged on the headline alone (user decision 2026-12-03:
                # some sites' descriptions carry site-wide text, so an unrelated page got a
                # badge); the badge and teams still use the description, which Korean
                # headlines need for the competition name. The description is then dropped.
                # Brave already keeps only the listed sources (Goggle); checked again so a
                # Goggle that stops applying cannot let other sites in.
                result = classify(title, item.description, index, participation)
                if not (
                    listed_source(urlsplit(link).hostname or "")
                    and football_headline(title, index, participation)
                    and result.keep
                ):
                    stats["excluded"] += 1
                    continue
                article_id = session.scalar(
                    insert(NewsArticle)
                    .values(
                        url_hash=digest,
                        url=item.url.strip(),
                        source_domain=urlsplit(link).hostname or "",
                        title=title,
                        published_at=published,
                        badge=result.badge,
                        fetched_at=now,
                        expires_at=published + retention,
                    )
                    .on_conflict_do_nothing(index_elements=[NewsArticle.url_hash])
                    .returning(NewsArticle.id)
                )
                if article_id is not None and result.team_ids:
                    links = [{"article_id": article_id, "team_id": t} for t in result.team_ids]
                    session.execute(
                        insert(NewsArticleTeam).values(links).on_conflict_do_nothing()
                    )
                seen_hashes.add(digest)
                seen_titles.add(title_key(title))
                stats["stored"] += 1
    finally:
        client.close()

    # Paid answers already received are kept even when a later query fails or stops.
    session.commit()
    logger.info(
        "news: queries %s, %s, requests %s",
        [q for q, _ in sent], stats, client.request_count,
    )

    if stopped:
        summary = _stop_summary(stopped, usage)
        stopped_at = datetime.fromisoformat(ctx.recorded[STOPPED_AT])
        _alert_stop_once(session, stopped, summary, stopped_at)
        raise JobPartialFailure(summary)
    if failed:
        summary = f"Failed queries: {len(failed)} of {len(queries)}"
        _alert_repeated_failure(session, summary, now)
        raise JobPartialFailure(summary)


def _any_expired(session: Session, _params: Mapping[str, Any]) -> bool:
    return session.scalar(
        select(NewsArticle.id).where(NewsArticle.expires_at <= datetime.now(UTC)).limit(1)
    ) is not None


@register_job(
    "news_expire",
    description="Delete news past NEWS_RETENTION_HOURS (no external request)",
    schedule={"trigger": "cron", "minute": 30},
    precheck=_any_expired,
)
def expire_news(ctx: JobContext) -> None:
    """Runs apart from collection (Codex 2026-12-03): the 72-hour limit holds while a
    request limit has stopped collection for the rest of a day or month."""
    removed = ctx.session.execute(
        delete(NewsArticle).where(NewsArticle.expires_at <= datetime.now(UTC))
    ).rowcount
    ctx.session.commit()
    logger.info("news_expire: removed %s", removed)
