"""AI weekly TOP 5 selection (TOP-001·002, TOP 5 policy 2026-11-02 in the planning docs).

One attempt = candidates -> evidence -> Gemini requests (at most 3, see `gemini_generate`)
-> server validation -> one atomic publication. Week rules (stored in `top5_weeks`):
- 00:00 KST Monday (`scheduled`): the only automatic attempt, which must end by 00:12 KST
  (user decision 2026-11-23: model requests at 00:00, 00:05, 00:10). Failure or no result by
  00:12 -> `delayed`: the delay notice is published and an operator alert is sent once (a
  failed alert is only logged); nothing else is scheduled.
- `manual` (operator command): only for the current week while it is not published.
A published week is never selected again. Until a new result is published, users keep
seeing last week's public result (services.top_matches).

Concurrency: a session-level advisory lock per week admits one attempt at a time; each
attempt has a deadline, and only the attempt that is still the week's current, running
and within its deadline may publish (checked under a row lock), so a late or replaced
attempt can never overwrite the public result.
"""

import json
import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache, partial
from pathlib import Path
from queue import Empty, Queue
from time import monotonic, sleep
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import Engine, event, func, or_, select, text
from sqlalchemy.orm import Session, aliased

from app.config import settings
from app.core.kst import KST, kst_date
from app.core.locks import advisory_key
from app.models.fixture import Fixture
from app.models.match_detail import HeadToHead, TeamForm
from app.models.reference import Competition, CompetitionSeason, Team
from app.models.top_matches import Top5Attempt, Top5Publication, Top5Week, WeeklyTopMatch
from app.notifications.discord import Top5DelayNotice, notify_top5_delay
from app.providers.api_football import ApiFootballClient, ApiFootballError
from app.providers.gemini import LlmError, generate_structured
from app.services.fixtures import (
    FIXTURES_INTERVAL_MINUTES,
    collection_failed,
    collection_period,
    overlaps,
    stored_seasons,
    sync_state,
)
from app.services.head_to_head import (
    EvidenceError,
    ensure_form,
    ensure_meetings,
    recent_form,
    result_for,
)
from app.services.standings import read_standings
from app.services.standings import sync_state as standings_sync_state
from app.services.top_matches import current_kst_week

logger = logging.getLogger(__name__)

# "retry" (the old 00:05 slot) is no longer started; old attempt rows may still carry it.
Trigger = Literal["scheduled", "manual"]
SessionFactory = Callable[[], Session]
ClientFactory = Callable[[], ApiFootballClient]
# TOP 5 has the highest budget priority also when called without a job (10 SEO A).
LIVE_CLIENT: ClientFactory = partial(ApiFootballClient, bucket="live")
Clock = Callable[[], datetime]

PROMPT_VERSION = "2026-11-23.1"
CURATION_PATH = Path(__file__).resolve().parents[1] / "seed" / "top5_curation.json"
TOP_N = 5
# One automatic selection window per week: Monday 00:00-00:12 KST (user decision
# 2026-11-23, was 00:20 since 2026-11-19). Unfinished at 00:12 = delay notice.
WINDOW_MINUTES = 12
REASON_MAX = 60
# TOP 5 is not personalised: a reason never speaks of "관심 팀" or registration, and the
# operator's domestic-attention tier is a selection input only (TOP-002, 2026-11-19).
FORBIDDEN_REASON_WORDS = ("관심 팀", "관심팀", "관심도", "국내 관심", "등록")
# Compared without spaces, so "관심  팀" or "국내관심" are caught too.
_FORBIDDEN_COMPACT = frozenset(w.replace(" ", "") for w in FORBIDDEN_REASON_WORDS)
# The schedule must have been collected recently and completely (TOP-001 완전성): about two
# missed runs of the hourly `fixtures` job are tolerated (was 90 minutes for the 30-minute job).
SCHEDULE_MAX_AGE = timedelta(minutes=FIXTURES_INTERVAL_MINUTES * 5 // 2)
EVIDENCE_WORKERS = 4
DB_WAIT_MS = 5_000
# A scheduler fire may be up to a minute late (job misfire grace).
WINDOW_GRACE = timedelta(seconds=60)
# How often a running manual recovery checks whether a held delay notice is due.
HELD_POLL_SECONDS = 1.0


class SelectionError(Exception):
    """Internal failure cause. Messages are safe to store and to send to the operator."""


def _bounded_session(
    factory: SessionFactory, clock: Clock, deadline: datetime | None = None
) -> Session:
    """Bound every transaction, including transactions reopened by single_flight."""
    session = factory()

    @event.listens_for(session, "after_begin")
    def limits(session, transaction, connection):
        wait = DB_WAIT_MS
        if deadline is not None:
            remaining = int((deadline - clock()).total_seconds() * 1000)
            if remaining <= 0:
                raise SelectionError("No time left for evidence queries")
            wait = min(wait, remaining)
        connection.execute(
            text("SELECT set_config('statement_timeout', :wait, true), "
                 "set_config('lock_timeout', :wait, true)"),
            {"wait": f"{wait}ms"},
        )

    return session


def _collect_evidence(
    jobs: list[Callable[[Session], None]],
    session_factory: SessionFactory,
    deadline: datetime,
    cancelled: threading.Event,
    clock: Clock,
) -> None:
    """Small daemon pool: no executor atexit join, and no queued work after cancellation.

    In-flight HTTP requests retain the provider client's bounded timeouts. Database
    transactions are bounded separately; abandoned workers cannot publish a result.
    """
    pending: Queue[Callable[[Session], None]] = Queue()
    for job in jobs:
        pending.put(job)
    errors: list[BaseException] = []

    def worker() -> None:
        while not cancelled.is_set() and clock() < deadline:
            try:
                job = pending.get_nowait()
            except Empty:
                return
            try:
                if cancelled.is_set():
                    return
                with _bounded_session(session_factory, clock, deadline) as session:
                    job(session)
            except BaseException as exc:  # noqa: BLE001 - passed to the attempt thread
                errors.append(exc)
                cancelled.set()
                return

    threads = [
        threading.Thread(target=worker, name=f"top5-evidence-{i}", daemon=True)
        for i in range(min(EVIDENCE_WORKERS, len(jobs)))
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        while thread.is_alive() and not cancelled.is_set() and clock() < deadline:
            thread.join(timeout=0.05)
    if errors:
        error = errors[0]
        detail = (
            str(error) if isinstance(error, EvidenceError | ApiFootballError)
            else type(error).__name__
        )
        raise SelectionError(f"Evidence failed: {detail}") from None
    if cancelled.is_set() or clock() >= deadline or not pending.empty():
        cancelled.set()
        raise SelectionError("Cancelled after the attempt deadline")


# ---- operator-managed inputs ⑤·⑥ ------------------------------------------------------


@dataclass(frozen=True)
class Curation:
    version: str
    derbies: dict[frozenset[int], str]
    interest: dict[int, str]


@lru_cache(maxsize=1)
def load_curation(path: Path = CURATION_PATH) -> Curation:
    raw = json.loads(path.read_text(encoding="utf-8"))
    derbies = {frozenset(int(t) for t in d["teams"]): d["name"] for d in raw["derbies"]}
    interest = {int(t): tier for tier, teams in raw["interest"].items() for t in teams}
    return Curation(version=raw["version"], derbies=derbies, interest=interest)


# ---- model answer and validation --------------------------------------------------------


class LlmPick(BaseModel):
    fixture_id: int = Field(description="후보 목록의 fixtureId")
    rank: int = Field(ge=1, le=TOP_N, description="1부터 시작하는 순위")
    reason: str = Field(description="한국어 한 줄 선정 이유(40자 이내)")


class LlmSelection(BaseModel):
    picks: list[LlmPick]


def validate_picks(
    picks: list[LlmPick], candidates: dict[int, datetime], week_start: date
) -> list[tuple[int, int, str]]:
    """Candidates only, in the week, no duplicates, exactly min(5, n) ranked 1..n."""
    expected = min(TOP_N, len(candidates))
    if len(picks) != expected:
        raise SelectionError(f"Validation: {len(picks)} picks, expected {expected}")
    ids = [p.fixture_id for p in picks]
    if len(set(ids)) != len(ids):
        raise SelectionError("Validation: duplicate fixture ids")
    unknown = [i for i in ids if i not in candidates]
    if unknown:
        raise SelectionError(f"Validation: not a candidate {unknown[:5]}")
    if sorted(p.rank for p in picks) != list(range(1, expected + 1)):
        raise SelectionError("Validation: ranks are not 1..n")
    start, end = week_bounds(week_start)
    if any(not start <= candidates[i] < end for i in ids):
        raise SelectionError("Validation: kickoff outside the target week")
    items = []
    for pick in sorted(picks, key=lambda p: p.rank):
        reason = " ".join(pick.reason.split())
        if not reason or len(reason) > REASON_MAX or "\n" in pick.reason.strip():
            raise SelectionError(f"Validation: reason of {pick.fixture_id} is not one short line")
        compact = reason.replace(" ", "")
        if any(word in compact for word in _FORBIDDEN_COMPACT):
            raise SelectionError(f"Validation: reason of {pick.fixture_id} implies personalisation")
        items.append((pick.rank, pick.fixture_id, reason))
    return items


# ---- candidates and evidence --------------------------------------------------------------


def week_bounds(week_start: date) -> tuple[datetime, datetime]:
    """KST Monday 00:00 (inclusive) .. next Monday 00:00 (exclusive), in UTC."""
    start = datetime.combine(week_start, time(0, 0), KST).astimezone(UTC)
    return start, start + timedelta(days=7)


def window_end(week_start: date) -> datetime:
    """Monday 00:12 KST: the automatic selection must be published by then."""
    return datetime.combine(week_start, time(0, WINDOW_MINUTES), KST).astimezone(UTC)


def check_schedule(session: Session, now: datetime) -> None:
    """A failed or stale schedule collection is a failure, never "no candidates"."""
    if sync_state(session).never_synced:
        raise SelectionError("Schedule never collected")
    # Only the competition seasons the `fixtures` job refreshes (those that can play in its
    # collection period, not the longer display period) must be complete and fresh. A cup whose
    # stored season ends before the period (Copa del Rey 2026 ends 11-18 until its next round is
    # announced) is not fetched any more and must not block the week (00, 2026-11-23: attempt
    # 4346 failed on it) - neither by its age nor by a failure mark left from when it was still
    # fetched, which no later run clears (Codex N3, 2026-12-06).
    start, end = collection_period(session, kst_date(now)).bounds()
    stored = stored_seasons(session, start, end)
    # The same seasons the job fetches: available ones of active competitions (Codex N7 - an
    # inactive competition is never collected, so its marks would block the week for good).
    rows = [
        row
        for row in session.scalars(
            select(CompetitionSeason)
            .join(Competition, Competition.id == CompetitionSeason.competition_id)
            .where(
                CompetitionSeason.season == settings.current_season,
                CompetitionSeason.availability == "available",
                Competition.active,
            )
        )
        if overlaps(row, start, end, stored)
    ]
    failed = sorted({row.competition_id for row in rows if collection_failed(row)})
    if failed:
        raise SelectionError(f"Schedule incomplete: competitions {failed} failed")
    refreshed = [row.fixtures_synced_at for row in rows]
    if not refreshed or any(at is None or now - at > SCHEDULE_MAX_AGE for at in refreshed):
        minutes = int(SCHEDULE_MAX_AGE.total_seconds() // 60)
        raise SelectionError(f"Schedule not refreshed within {minutes} minutes")


def candidate_rows(session: Session, week_start: date):
    """Every match of the week with a fixed kickoff and both teams that is played or still
    to be played: scheduled (NS), live (not a long suspension) or finished on the pitch.

    Started and finished matches stay candidates (user decision 2026-11-23): a late
    manual recovery on Monday morning must judge the same week as the 00:00 attempt, so a
    big match played at Monday 01:30 KST (Liverpool–Man Utd, week 2026-11-23) is not lost.
    Their evidence is cut at kickoff and no score is given (see `select_week`)."""
    start, end = week_bounds(week_start)
    home, away = aliased(Team), aliased(Team)
    return session.execute(
        select(Fixture, Competition, home, away)
        .join(Competition, Competition.id == Fixture.competition_id)
        .join(home, home.id == Fixture.home_team_id)
        .join(away, away.id == Fixture.away_team_id)
        .where(
            Competition.active,
            or_(
                (Fixture.status == "scheduled") & (Fixture.status_short_raw == "NS"),  # not TBD
                (Fixture.status == "live") & (func.upper(Fixture.status_short_raw) != "SUSP"),
                (Fixture.status == "finished") & Fixture.finish_type.in_(("normal", "aet", "pen")),
            ),
            Fixture.kickoff_at >= start,
            Fixture.kickoff_at < end,
        )
        .order_by(Fixture.kickoff_at, Competition.sort_order, Fixture.id)
    ).all()


def fetch_standings(client: ApiFootballClient, competition_id: int, season: int):
    """team id -> {rank, of, points, played, group} of one competition's table(s); `of` is
    the number of teams in that table, so "상위권" can be judged against its size."""
    result = client.get("/standings", {"league": competition_id, "season": season})
    table: dict[int, dict[str, Any]] = {}
    for entry in result.response or []:
        for group in (entry.get("league") or {}).get("standings") or []:
            for row in group:
                team_id = (row.get("team") or {}).get("id")
                if team_id:
                    table[team_id] = {
                        "rank": row.get("rank"),
                        "of": len(group),
                        "points": row.get("points"),
                        "played": (row.get("all") or {}).get("played"),
                        "group": row.get("group"),
                    }
    return table


def stored_standings(
    session: Session, competition_id: int, season: int
) -> dict[int, dict[str, Any]] | None:
    """The same shape as `fetch_standings`, read from the table 06 keeps in `standings`
    (hourly on match days, daily otherwise). None when that table was never collected, so
    the caller asks the provider instead; a collected table that is empty stays empty."""
    if not standings_sync_state(session, competition_id, season, "standings").collected:
        return None
    table: dict[int, dict[str, Any]] = {}
    for group in read_standings(session, competition_id, season):
        for row, _team in group.rows:
            table[row.team_id] = {
                "rank": row.rank,
                "of": len(group.rows),
                "points": row.points,
                "played": row.played,
                "group": row.group_name,
            }
    return table


def _form_summary(lines: list[str]) -> str | None:
    """"3승 1무 1패" from the compact lines (counted here so the model does not miscount)."""
    if not lines:
        return None
    results = [line.split()[0] for line in lines]
    return f"{results.count('W')}승 {results.count('D')}무 {results.count('L')}패"


def _form_entries(payload: list[dict[str, Any]], team_id: int, before: datetime) -> list[str]:
    """Compact results, newest first: "W 6-1 H" (result, goals for-against, H/A). Dates,
    opponents and competitions are left out to keep the prompt short (2026-11-19: 23k input
    tokens made the main model answer in about 90 s)."""
    lines = []
    for r in recent_form(payload, team_id, before):
        home = r["homeId"] == team_id
        goals = (r["goalsHome"], r["goalsAway"])
        mine, theirs = goals if home else goals[::-1]
        lines.append(f"{result_for(r, team_id)} {mine}-{theirs} {'H' if home else 'A'}")
    return lines


def _meeting_line(meeting: dict[str, Any], team_id: int) -> str:
    """One past meeting from `team_id`'s side: "W 2-0" (result, goals for-against)."""
    goals = (meeting["goalsHome"], meeting["goalsAway"])
    mine, theirs = goals if meeting["homeId"] == team_id else goals[::-1]
    return f"{result_for(meeting, team_id)} {mine}-{theirs}"


def _kickoff_kst(moment: datetime) -> str:
    local = moment.astimezone(KST)
    weekday = "월화수목금토일"[local.weekday()]
    return f"{local:%m/%d}({weekday}) {local:%H:%M}"


@dataclass
class Selection:
    items: list[tuple[int, int, str]]
    kickoffs: dict[int, datetime]
    candidate_count: int
    evidence: dict[str, Any]
    llm_output: dict[str, Any] | None = None
    curation_version: str | None = None


def build_prompt(candidates: list[dict[str, Any]], picks: int) -> str:
    return (
        "너는 축구 경기 일정 서비스 KickTab의 'AI 선정 이번 주 주목 경기 TOP 5' 선정자다.\n"
        f"아래 후보 경기 중에서만 이번 주에 볼 만한 경기를 정확히 {picks}개 골라 1위부터 "
        f"{picks}위까지 순위를 매겨라.\n"
        "[선정 규칙]\n"
        "- fixtureId는 후보 목록에 있는 값만 쓰고 중복하지 않는다.\n"
        "- 후보에는 이번 주에 이미 시작했거나 끝난 경기도 있다. 결과는 주지 않으며 모든 "
        "후보를 경기 전 기준으로 똑같이 판단한다. 이미 치렀다는 이유로 빼거나 넣지 않고, "
        "이유에 결과·스코어를 추측해 쓰지 않는다.\n"
        "- 근거는 제공된 지표만 쓴다: 대회·경기 단계(competition, competitionType, round), 같은 "
        "대회 순위·경기 수·승점 차이(standing, pointsGap), 최근 공식 5경기(recentForm, "
        "formSummary), 최근 맞대결(headToHead), 운영자 더비 목록(derby), 운영자 관리 국내 "
        "주목도 등급(domesticPriority).\n"
        "- 값이 null이거나 비어 있으면 미제공이다. 제공되지 않은 사실(선수, 부상, 이적, 감독, "
        "과거 우승, 시청률·인기 수치 등)을 만들거나 기억으로 보완하지 않는다.\n"
        "- 첫 판단 기준은 국내 팬이 이번 주 일정을 찾아 시청할 만한 대진인지다. "
        "domesticPriority는 운영자가 관리하는 국내 주목도 등급(high/medium)으로, 실제 "
        "시청률이나 인기 수치가 아니다. 한 팀의 등급만으로 자동 선정하지 말고 상대와 경기 "
        "단계도 함께 본다.\n"
        "- 결승·토너먼트·진출 또는 우승 등 구체적 이해관계가 확인되면 일반 리그 경기보다 "
        "우선할 수 있다. 대회별 할당은 두지 않는다.\n"
        "- 컵 대회(competitionType이 cup)는 순위표가 없어 standing이 null이다. 이는 미제공이며 "
        "순위를 추정하지 말고 round(예: Final은 단판 결승, Semi-finals는 4강)로 판단한다.\n"
        "- standing.rank는 순위, standing.of는 그 순위표의 팀 수다.\n"
        "- 리그는 round와 양 팀 경기 수(standing.played)로 시즌 진행 정도를 판단한다. 초반 "
        "순위와 근소한 승점 차이, 특히 중상위권의 단순 맞대결은 강한 근거가 아니다. 서로 다른 "
        "대회나 조의 순위를 직접 비교하지 않는다. UEFA 리그 페이즈는 토너먼트가 아니다.\n"
        "- 등록된 더비라는 사실만으로 우선하지 않는다. 최근 폼과 맞대결은 비슷한 후보를 "
        "비교하는 보조 근거로 쓴다.\n"
        "- recentForm은 최신순 '결과(W/D/L) 득점-실점 H(홈)/A(원정)'이고 formSummary는 그 "
        "승·무·패 수다. headToHead.recent는 최신순이며 이 경기 홈팀 기준 '결과 득점-실점'이다.\n"
        "[이유(reason) 작성 규칙]\n"
        "- 이 경기를 왜 볼 만한지 한국어 한 문장으로, 40자 이내로 쓴다. 문장은 '~경기', "
        "'~맞대결', '~결승'처럼 명사로 끝내도 된다.\n"
        "- 위 지표 중 이 경기에 실제로 확인되는 대회 단계·최근 공식 경기·맞대결·시즌 맥락만 "
        "근거로 쓴다. 지표 이름이나 순위·팀명을 ' · '나 쉼표로 나열하지 않는다.\n"
        "- '상위권'은 순위가 standing.of의 상위 3분의 1 안인 팀에만 쓴다. 두 팀 중 한 팀만 "
        "해당하면 '상위권 맞대결·상위권 경기'라고 하지 말고 그 팀의 사실만 말한다.\n"
        "- 최근 흐름은 formSummary와 recentForm에서 확인되는 만큼만 말한다(예: 최근 공식 "
        "5경기 4승 1무). 연승은 recentForm 맨 앞부터 이어진 승리만 센다.\n"
        "- TOP 5는 사용자별 개인화가 아니다. '관심 팀', '관심도', '국내 관심', '등록' 같은 "
        "표현이나 이를 암시하는 말을 쓰지 않는다. domesticPriority는 선정 판단에만 쓰고 "
        "이유 문장에 드러내지 않는다.\n"
        "- 시즌 초반 근소한 승점 차이나 더비 이름만으로 '우승 결정전', '운명의', '빅매치', "
        "'치열한' 같이 중요도를 부풀리지 않는다. 근거가 직접 보여 주지 않는 수식어나 "
        "목표('~을 노리는')를 쓰지 않는다. 확인되지 않은 수치나 사실을 쓰지 않는다.\n"
        "- 좋은 형식의 예(내용을 그대로 쓰지 말 것): '두 팀 모두 최근 공식 5경기 무패로 맞붙는 "
        "경기', '단판으로 트로피 주인이 정해지는 결승', '최근 맞대결 3연승 흐름이 이어질지 "
        "보는 경기'.\n"
        f"후보 경기({len(candidates)}개, 킥오프는 KST):\n"
        + json.dumps(candidates, ensure_ascii=False, separators=(",", ":"))
    )


def select_week(
    week_start: date,
    now: datetime,
    session_factory: SessionFactory,
    client_factory: ClientFactory,
    generate: Callable[[str, float], tuple[LlmSelection, dict[str, Any]]],
    deadline: datetime,
    cancelled: threading.Event,
    *,
    clock: Clock | None = None,
) -> Selection:
    clock = clock or (lambda: datetime.now(UTC))
    curation = load_curation()
    with _bounded_session(session_factory, clock, deadline) as session:
        check_schedule(session, now)
        rows = candidate_rows(session, week_start)
        if not rows:
            # Confirmed empty week of the supported competitions: no model request.
            return Selection([], {}, 0, {"candidates": []}, None, curation.version)
        fixtures = {f.id: f for f, _, _, _ in rows}
        team_ids = sorted({t for f in fixtures.values() for t in (f.home_team_id, f.away_team_id)})
        tabled = sorted(
            {(c.id, f.season) for f, c, _, _ in rows if c.type in ("league", "uefa")}
        )
        # Tables 06 already stores are read from the DB; only the others cost a request.
        standings: dict[int, dict[int, dict[str, Any]]] = {}
        for competition_id, season in tabled:
            table = stored_standings(session, competition_id, season)
            if table is not None:
                standings[competition_id] = table

    missing = [(c, s) for c, s in tabled if c not in standings]
    if missing:
        client = client_factory()
        try:
            for competition_id, season in missing:
                if cancelled.is_set() or clock() >= deadline:
                    raise SelectionError("Cancelled after the attempt deadline")
                standings[competition_id] = fetch_standings(client, competition_id, season)
        except ApiFootballError as exc:
            raise SelectionError(f"Standings failed: {type(exc).__name__}") from None
        finally:
            client.close()

    jobs: list[Callable[[Session], None]] = []
    for team_id in team_ids:
        jobs.append(lambda s, t=team_id: ensure_form(s, t, now, client_factory, strict=True))
    for fixture_id in fixtures:
        jobs.append(
            lambda s, f=fixture_id: ensure_meetings(
                s, s.get(Fixture, f), now, client_factory, strict=True
            )
        )
    _collect_evidence(jobs, session_factory, deadline, cancelled, clock)

    with _bounded_session(session_factory, clock, deadline) as session:
        forms = {r.team_id: r.payload or [] for r in session.scalars(
            select(TeamForm).where(TeamForm.team_id.in_(team_ids))
        )}
        meetings = {r.fixture_id: r.payload or [] for r in session.scalars(
            select(HeadToHead).where(HeadToHead.fixture_id.in_(list(fixtures)))
        )}
        candidates = []
        kickoffs: dict[int, datetime] = {}
        for fixture, competition, home, away in candidate_rows(session, week_start):
            kickoffs[fixture.id] = fixture.kickoff_at
            table = standings.get(competition.id, {})

            # Evidence as it stood at kickoff: a started or finished candidate must not carry
            # its own result (or later ones) into the recent form or the meetings.
            cut = min(now, fixture.kickoff_at)

            def side(
                team: Team, table: dict[int, dict[str, Any]] = table, cut: datetime = cut
            ) -> dict[str, Any]:
                form = _form_entries(forms.get(team.id, []), team.id, cut)
                return {
                    "teamId": team.id,
                    "name": team.name_ko or team.name_en,
                    # null for cups (no table) and teams outside the table: not provided.
                    "standing": table.get(team.id),
                    "recentForm": form,
                    "formSummary": _form_summary(form),
                    # Operator-managed domestic attention tier: a selection input only,
                    # never written in the reason (TOP-002, not personal favourites).
                    "domesticPriority": curation.interest.get(team.id),
                }

            past = [
                m for m in meetings.get(fixture.id, [])
                if m["fixtureId"] != fixture.id and datetime.fromisoformat(m["kickoffAt"]) < cut
            ]
            past = past[:5]
            h_rank, a_rank = table.get(home.id), table.get(away.id)
            gap = (
                abs(h_rank["points"] - a_rank["points"])
                if h_rank and a_rank and h_rank.get("points") is not None
                and a_rank.get("points") is not None
                and h_rank.get("group") == a_rank.get("group")
                else None
            )
            candidates.append(
                {
                    "fixtureId": fixture.id,
                    "competition": competition.name_ko or competition.short_name,
                    "competitionType": competition.type,
                    "round": fixture.round,
                    "kickoffKst": _kickoff_kst(fixture.kickoff_at),
                    "home": side(home),
                    "away": side(away),
                    "pointsGap": gap,
                    "headToHead": {
                        "meetings": len(past),
                        "homeWins": sum(result_for(m, home.id) == "W" for m in past),
                        "draws": sum(result_for(m, home.id) == "D" for m in past),
                        "awayWins": sum(result_for(m, away.id) == "W" for m in past),
                        # Newest first, from this match's home team: "W 2-0" (for-against).
                        "recent": [_meeting_line(m, home.id) for m in past],
                    },
                    "derby": curation.derbies.get(frozenset((home.id, away.id))),
                }
            )
    if not candidates:
        return Selection([], {}, 0, {"candidates": []}, None, curation.version)

    picks = min(TOP_N, len(candidates))
    evidence = {"candidates": candidates, "standingsCompetitions": [c for c, _ in tabled]}
    remaining = (deadline - clock()).total_seconds() - 5
    if remaining <= 5 or cancelled.is_set():
        raise SelectionError("No time left for the model request")
    try:
        # The model may use all the time left (no fallback model shares it any more).
        answer, raw = generate(build_prompt(candidates, picks), remaining)
    except LlmError as exc:
        error = SelectionError(f"LLM failed: {exc}")
        error.evidence = evidence  # type: ignore[attr-defined]
        error.model_failed = isinstance(exc, ModelFailed)  # type: ignore[attr-defined]
        raise error from None
    try:
        items = validate_picks(answer.picks, kickoffs, week_start)
    except SelectionError as exc:
        exc.evidence = evidence  # type: ignore[attr-defined]
        exc.llm_output = raw  # type: ignore[attr-defined]
        raise
    return Selection(items, kickoffs, len(candidates), evidence, raw, curation.version)


class ModelFailed(LlmError):
    """The TOP 5 model gave no usable answer in this attempt."""


# Model requests inside one attempt (user decision 2026-11-23, paid tier): at most three,
# at fixed times so a busy model is not asked over and over. The attempt lasts 12 minutes
# (Monday 00:00-00:12 KST for the automatic one, the same length for a manual recovery):
# - the first request goes out as soon as the evidence is ready;
# - after a transient error (503/504/500, transport) the next one waits for its slot,
#   6:45 and 1:45 before the model's end, i.e. 00:05 and 00:10 for the 00:00 attempt
#   (whose model time ends at 00:11:45: 10 s window margin + 5 s publication margin);
# - each request may run until the next slot (the last one until the end), never longer;
# - quota (429), bad requests and bad answers are not asked again.
MAX_REQUESTS = 3
RETRY_BEFORE_END = (405.0, 105.0)
# A request with less time than this before its limit is not sent (Neon answered in 23 s).
MIN_REQUEST_SECONDS = 30.0


def gemini_generate(
    prompt: str,
    timeout_seconds: float,
    *,
    call: Callable[..., tuple[LlmSelection, dict[str, Any]]] = generate_structured,
    clock: Callable[[], float] = monotonic,
    sleep: Callable[[float], None] = sleep,
    before_request: Callable[[], None] | None = None,
) -> tuple[LlmSelection, dict[str, Any]]:
    """The configured model within `timeout_seconds` (the attempt's time left), asked again
    after transient errors at the fixed slots above. The raw JSON carries `model`."""
    model = settings.top5_llm_model
    ends = clock() + timeout_seconds
    slots = [clock(), *(ends - lead for lead in RETRY_BEFORE_END)]
    failures: list[str] = []
    sent = 0
    for index, slot in enumerate(slots):
        limit_at = slots[index + 1] if index + 1 < len(slots) else ends
        if limit_at - max(clock(), slot) < MIN_REQUEST_SECONDS:
            continue  # this slot has passed (evidence or an earlier request ran long)
        wait = slot - clock()
        if wait > 0:
            if failures:
                logger.warning(
                    "TOP 5 model %s: %s; request %d in %.0f s",
                    model, failures[-1], sent + 1, wait,
                )
            sleep(wait)
        if before_request is not None:
            before_request()
        sent += 1
        try:
            answer, raw = call(
                prompt, LlmSelection, model=model, api_key=settings.gemini_api_key,
                timeout_seconds=max(1.0, limit_at - clock()),
                thinking_level=settings.top5_llm_thinking_level.strip(),
            )
            return answer, {"model": model, **raw}
        except LlmError as exc:
            failures.append(str(exc))
            if not exc.transient:
                break
    if not failures:
        failures.append(f"not requested: less than {MIN_REQUEST_SECONDS:.0f} s left")
    raise ModelFailed(f"{model}: {' → '.join(failures)}")


# ---- week state, publication ----------------------------------------------------------------


@dataclass
class AttemptOutcome:
    status: Literal["published", "failed", "skipped"]
    week_start: date
    attempt_id: int | None = None
    kind: str | None = None
    message: str | None = None
    api_requests: int = 0
    alert_sent: bool | None = None


@contextmanager
def week_lock(engine: Engine, week_start: date) -> Iterator[bool]:
    """One attempt per week at a time, across processes (held for the whole attempt)."""
    key = advisory_key(f"kicktab-top5:{week_start.isoformat()}")
    with engine.connect() as connection:
        acquired = bool(
            connection.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": key}).scalar()
        )
        connection.commit()
        try:
            yield acquired
        finally:
            if acquired:
                connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
                connection.commit()


def _publish_delay(session: Session, week_start: date) -> bool:
    """Add the delay notice unless it is already the week's latest version (True = added)."""
    latest = session.scalar(
        select(Top5Publication)
        .where(Top5Publication.week_start == week_start)
        .order_by(Top5Publication.version.desc())
        .limit(1)
    )
    if latest is None or latest.kind != "delayed":
        session.add(Top5Publication(week_start=week_start, kind="delayed"))
        return True
    return False


def _publish_due_delay(session: Session, week: Top5Week, now: datetime) -> bool:
    """A failed week whose delay notice was held until Monday 00:12 KST (`next_retry_at`)
    shows it now, once, also while a manual recovery is running (only its success cancels
    the hold). Returns True when the operator must be alerted."""
    if (
        week.status not in ("delayed", "running")
        or week.next_retry_at is None
        or now < week.next_retry_at
    ):
        return False
    week.next_retry_at = None
    week.updated_at = now
    if week.week_start != current_kst_week(now).start:
        week.needs_manual = False  # that week is over: nothing to show or alert
        return False
    return _publish_delay(session, week.week_start) and week.alert_sent_at is None


def _fail(
    session: Session,
    week: Top5Week,
    attempt: Top5Attempt,
    error: str,
    now: datetime,
    *,
    timed_out: bool = False,
) -> bool:
    """Record a failed attempt. Returns True when the operator must be alerted.

    There is no second automatic attempt. Before Monday 00:12 KST a failure is only recorded:
    users keep last week's result with '준비 중' and the delay notice plus the operator
    alert follow at 00:12 (`next_retry_at`, published by `reconcile_attempts`), once. From
    00:12 on the delay notice is shown at once. A failed manual recovery after the delay
    is public keeps it without a new alert."""
    attempt.outcome = "timeout" if timed_out else "failed"
    attempt.error = error[:1000]
    attempt.finished_at = now
    week.last_error = error[:1000]
    week.updated_at = now
    if week.week_start != current_kst_week(now).start:
        # An old attempt may finish after midnight; it must not add a public version.
        week.status = "delayed"
        week.needs_manual = False
        week.next_retry_at = None
        return False
    week.status = "delayed"
    week.needs_manual = True
    # `next_retry_at` now means "show the delay notice at" (the old 00:05 slot is gone).
    # Nothing is held once the delay notice is already public (e.g. a failed recovery).
    latest = session.scalar(
        select(Top5Publication.kind)
        .where(Top5Publication.week_start == week.week_start)
        .order_by(Top5Publication.version.desc())
        .limit(1)
    )
    week.next_retry_at = now if latest == "delayed" else window_end(week.week_start)
    return _publish_due_delay(session, week, now)


def _start(
    session: Session, week_start: date, trigger: Trigger, now: datetime, timeout: float
) -> tuple[Top5Attempt | None, str | None, str | None, bool]:
    """Create the attempt if this trigger may run. Returns (attempt, previous status,
    skip reason, alert needed for an interrupted attempt)."""
    week = session.get(Top5Week, week_start, with_for_update=True)
    alert = False
    if week is not None and week.status == "running":
        # The week lock is free, so the process that ran this attempt is gone.
        stale = session.get(Top5Attempt, week.current_attempt_id)
        if stale is not None and stale.outcome == "running":
            alert = _fail(session, week, stale, "Attempt interrupted", now, timed_out=True)
    status = week.status if week else None
    if status == "published":
        return None, status, "This week's result is already published", alert
    allowed = {
        "scheduled": status is None,
        "manual": status in (None, "delayed"),
    }[trigger]
    if trigger != "manual" and week is not None and week.auto_attempts >= 1:
        allowed = False
    if not allowed:
        return None, status, f"Not allowed for a week in state {status}", alert
    if week is None:
        week = Top5Week(week_start=week_start, status="running", auto_attempts=0)
        session.add(week)
    attempt = Top5Attempt(
        week_start=week_start,
        trigger=trigger,
        started_at=now,
        deadline_at=now + timedelta(seconds=timeout),
        outcome="running",
        model=settings.top5_llm_model,
        prompt_version=PROMPT_VERSION,
    )
    session.add(attempt)
    session.flush()
    week.status = "running"
    week.current_attempt_id = attempt.id
    # A held delay notice (`next_retry_at`) stays: only a published result cancels it.
    week.updated_at = now
    if trigger != "manual":
        week.auto_attempts += 1
    return attempt, status, None, alert


def _publish(
    session: Session, attempt_id: int, selection: Selection, *, clock: Clock | None = None
) -> str:
    """Atomic publication; refused for an attempt that is no longer the week's current one."""
    attempt = session.get(Top5Attempt, attempt_id, with_for_update=True)
    week = session.get(Top5Week, attempt.week_start, with_for_update=True)
    published = session.scalar(
        select(Top5Publication.version).where(
            Top5Publication.week_start == week.week_start,
            Top5Publication.kind.in_(("list", "none")),
        )
    )
    # Read the clock after all lock/query waits, not when evidence finished.
    now = (clock or (lambda: datetime.now(UTC)))()
    if (
        week.current_attempt_id != attempt_id
        or week.status != "running"
        or attempt.outcome != "running"
        or now >= attempt.deadline_at
        or attempt.week_start != current_kst_week(now).start
    ):
        raise SelectionError("Attempt is no longer current; result not published")
    if published is not None:
        raise SelectionError("Week already published")
    kind = "list" if selection.items else "none"
    for rank, fixture_id, reason in selection.items:
        session.add(
            WeeklyTopMatch(
                week_start=week.week_start,
                rank=rank,
                fixture_id=fixture_id,
                reason=reason,
                selected_kickoff_at=selection.kickoffs[fixture_id],
                attempt_id=attempt_id,
            )
        )
    session.add(
        Top5Publication(
            week_start=week.week_start, kind=kind, selected_at=now, attempt_id=attempt_id
        )
    )
    attempt.outcome = "published"
    attempt.finished_at = now
    week.status = "published"
    week.needs_manual = False
    week.last_error = None
    week.next_retry_at = None
    week.updated_at = now
    return kind


def _send_alert(
    session_factory: SessionFactory,
    week_start: date,
    error: str,
    now: datetime,
    alert: Callable[[Top5DelayNotice], bool],
) -> bool:
    with _bounded_session(session_factory, lambda: now) as session:
        week = session.get(Top5Week, week_start)
        attempts = week.auto_attempts if week else 0
    sent = alert(Top5DelayNotice(week_start, attempts, error, now))
    if sent:
        with _bounded_session(session_factory, lambda: now) as session:
            week = session.get(Top5Week, week_start)
            week.alert_sent_at = now
            session.commit()
    else:
        logger.warning("TOP 5 delay alert for %s was not delivered", week_start)
    return sent


def _show_held_delay(
    session_factory: SessionFactory,
    week_start: date,
    clock: Clock,
    alert: Callable[[Top5DelayNotice], bool],
) -> None:
    """Monday 00:12 KST reached while this process (holding the week lock) still runs a
    manual recovery: show the held delay notice and alert once, as the reconciler would."""
    with _bounded_session(session_factory, clock) as session:
        week = session.get(Top5Week, week_start, with_for_update=True)
        now = clock()
        send = week is not None and _publish_due_delay(session, week, now)
        error = (week.last_error if week else None) or "Automatic selection failed"
        session.commit()
    if send:
        _send_alert(session_factory, week_start, error, now, alert)


def _wait_showing_held_delay(
    done: threading.Event,
    timeout: float,
    held: datetime | None,
    clock: Clock,
    show: Callable[[], None],
) -> bool:
    """`done.wait(timeout)`, publishing a held delay notice when its time comes meanwhile."""
    limit = monotonic() + timeout
    while True:
        left = limit - monotonic()
        if left <= 0:
            return done.is_set()
        if held is not None:
            until = (held - clock()).total_seconds()
            if until <= 0:
                try:
                    show()
                except Exception:  # noqa: BLE001 - the reconciler retries after this attempt
                    logger.exception("TOP 5 %s: held delay notice not shown", held)
                held = None
                continue
            left = min(left, until, HELD_POLL_SECONDS)
        if done.wait(left):
            return True


def run_attempt(
    trigger: Trigger,
    *,
    session_factory: SessionFactory,
    client_factory: ClientFactory = LIVE_CLIENT,
    generate: Callable[[str, float], tuple[LlmSelection, dict[str, Any]]] = gemini_generate,
    alert: Callable[[Top5DelayNotice], bool] = notify_top5_delay,
    now: datetime | None = None,
    timeout_seconds: float | None = None,
    clock: Clock | None = None,
) -> AttemptOutcome:
    clock = clock or (lambda: datetime.now(UTC))
    now = now or clock()
    week_start = current_kst_week(now).start
    timeout = float(timeout_seconds or settings.top5_attempt_timeout_seconds)
    if trigger == "scheduled":
        # The automatic attempt must end by Monday 00:12 KST (publish or delay notice).
        timeout = min(timeout, (window_end(week_start) - now).total_seconds() - 10)
        if timeout <= 0:
            return AttemptOutcome("skipped", week_start, message="Automatic window passed")
    with session_factory() as session:
        # A Connection (tests) or an Engine; the week lock needs its own connection.
        engine = session.get_bind().engine

    with week_lock(engine, week_start) as acquired:
        if not acquired:
            return AttemptOutcome("skipped", week_start, message="Another attempt is running")
        with _bounded_session(session_factory, clock) as session:
            attempt, _, skip, reap_alert = _start(session, week_start, trigger, now, timeout)
            attempt_id = attempt.id if attempt else None
            deadline = attempt.deadline_at if attempt else now
            held = session.get(Top5Week, week_start).next_retry_at if attempt else None
            session.commit()
        if attempt_id is None:
            sent = (
                _send_alert(session_factory, week_start, "Attempt interrupted", now, alert)
                if reap_alert
                else None
            )
            return AttemptOutcome("skipped", week_start, message=skip, alert_sent=sent)

        if reap_alert:
            _send_alert(session_factory, week_start, "Attempt interrupted", clock(), alert)

        clients: list[ApiFootballClient] = []

        def counted_client() -> ApiFootballClient:
            client = client_factory()
            # No new provider request once the attempt is over (Codex 검증 2026-12-04 N3):
            # checked before reserving and again after waiting for a send slot.
            client.should_stop = lambda: cancelled.is_set() or clock() >= deadline
            clients.append(client)
            return client

        box: dict[str, Any] = {}
        done, cancelled = threading.Event(), threading.Event()

        def work() -> None:
            try:
                box["selection"] = select_week(
                    week_start, now, session_factory, counted_client, generate, deadline, cancelled,
                    clock=clock,
                )
            except BaseException as exc:  # noqa: BLE001 - reported by the waiting thread
                box["error"] = exc
            finally:
                done.set()

        # A daemon thread: a timed-out attempt is abandoned (it can no longer publish).
        threading.Thread(target=work, name=f"top5-attempt-{attempt_id}", daemon=True).start()
        finished = _wait_showing_held_delay(
            done, timeout, held, clock,
            lambda: _show_held_delay(session_factory, week_start, clock, alert),
        )
        if not finished:
            cancelled.set()
        requests = sum(c.request_count for c in clients)
        finished_at = clock()

        error: str | None = None
        selection: Selection | None = box.get("selection")
        failure = box.get("error")
        if not finished:
            error = f"Timed out after {int(timeout)} s"
        elif failure is not None:
            error = (
                str(failure)
                if isinstance(failure, SelectionError)
                else f"Unexpected error: {type(failure).__name__}"
            )
        with _bounded_session(session_factory, clock) as session:
            row = session.get(Top5Attempt, attempt_id)
            row.api_requests = requests
            if selection is not None:
                row.candidate_count = selection.candidate_count
                row.curation_version = selection.curation_version
                row.evidence = selection.evidence
                row.llm_output = selection.llm_output
                if isinstance(selection.llm_output, dict) and selection.llm_output.get("model"):
                    row.model = selection.llm_output["model"]
            elif failure is not None:
                row.evidence = getattr(failure, "evidence", None)
                row.llm_output = getattr(failure, "llm_output", None)
                if row.evidence:
                    row.candidate_count = len(row.evidence.get("candidates", []))
            session.commit()
        if error is None and selection is not None:
            with _bounded_session(session_factory, clock) as session:
                try:
                    kind = _publish(session, attempt_id, selection, clock=clock)
                    session.commit()
                except SelectionError as exc:
                    session.rollback()
                    error = str(exc)
                else:
                    logger.info("TOP 5 %s published (%s, attempt %s)", week_start, kind, attempt_id)
                    return AttemptOutcome(
                        "published", week_start, attempt_id, kind, api_requests=requests
                    )
        with _bounded_session(session_factory, clock) as session:
            week = session.get(Top5Week, week_start, with_for_update=True)
            row = session.get(Top5Attempt, attempt_id, with_for_update=True)
            needs_alert = _fail(session, week, row, error, clock(), timed_out=not finished)
            session.commit()
        logger.warning("TOP 5 %s attempt %s failed: %s", week_start, attempt_id, error)
        sent = (
            _send_alert(session_factory, week_start, error, finished_at, alert)
            if needs_alert
            else None
        )
        return AttemptOutcome(
            "failed", week_start, attempt_id, message=error, api_requests=requests, alert_sent=sent
        )


def first_attempt_due(session: Session, now: datetime) -> bool:
    return session.get(Top5Week, current_kst_week(now).start) is None


def _recovery_weeks(session: Session, now: datetime) -> list[date]:
    rows = session.execute(
        select(
            Top5Week.week_start, Top5Week.status, Top5Week.next_retry_at, Top5Attempt.deadline_at
        )
        .outerjoin(Top5Attempt, Top5Attempt.id == Top5Week.current_attempt_id)
        .where(Top5Week.status.in_(("running", "delayed")))
    ).all()
    return [
        week for week, status, due, deadline in rows
        if (status == "running" and (deadline is None or deadline <= now))
        or (due is not None and due <= now)  # a held delay notice is due (any owner state)
    ]


def _missed_week(session: Session, now: datetime) -> date | None:
    """The current week when the automatic attempt never started (e.g. the service was down
    from 00:00 KST): once the 00:12 window and its grace have passed it is a delay."""
    current = current_kst_week(now).start
    if now < window_end(current) + WINDOW_GRACE or session.get(Top5Week, current) is not None:
        return None
    return current


def recovery_due(session: Session, now: datetime) -> bool:
    """DB-only precheck. Recovery records failures; it never starts a selection."""
    return bool(_recovery_weeks(session, now)) or _missed_week(session, now) is not None


def reconcile_attempts(
    *, session_factory: SessionFactory,
    alert: Callable[[Top5DelayNotice], bool] = notify_top5_delay,
    clock: Clock | None = None,
) -> int:
    """Repair interrupted attempts under their week lock, without another model call.

    An expired running attempt is recorded as failed; a failed week's held delay notice is
    shown at Monday 00:12 KST with one alert. A current week whose automatic attempt never
    started is delayed from 00:21 KST (window end + one-minute grace).
    An old week is closed internally without publishing or alerting for the new week.
    """
    clock = clock or (lambda: datetime.now(UTC))
    with _bounded_session(session_factory, clock) as session:
        engine = session.get_bind().engine
        targets = _recovery_weeks(session, clock())
        missed = _missed_week(session, clock())
    repaired = 0
    if missed is not None:
        with week_lock(engine, missed) as acquired:
            send = False
            if acquired:
                with _bounded_session(session_factory, clock) as session:
                    now = clock()
                    # Decide again under the lock: the week may have ended (Sunday -> Monday)
                    # or an attempt may have started since the first look.
                    if _missed_week(session, now) == missed:
                        session.add(
                            Top5Week(
                                week_start=missed, status="delayed", auto_attempts=0,
                                needs_manual=True, updated_at=now,
                                last_error="Automatic attempt in 00:00-00:12 KST did not run",
                            )
                        )
                        session.flush()
                        _publish_delay(session, missed)
                        session.commit()
                        repaired += 1
                        send = True
            if send:
                _send_alert(
                    session_factory, missed,
                    "Automatic attempt in 00:00-00:12 KST did not run", clock(), alert,
                )
    for week_start in targets:
        with week_lock(engine, week_start) as acquired:
            if not acquired:
                continue  # a live owner still holds the lock
            with _bounded_session(session_factory, clock) as session:
                week = session.get(Top5Week, week_start, with_for_update=True)
                if week is None or week.status not in ("running", "delayed"):
                    continue
                now = clock()
                if week.status == "running":
                    attempt = session.get(
                        Top5Attempt, week.current_attempt_id, with_for_update=True
                    )
                    if attempt is None:
                        continue
                    if attempt.deadline_at > now:
                        # The owner is gone before its deadline: still show a due held delay.
                        if week.next_retry_at is None or week.next_retry_at > now:
                            continue
                        send = _publish_due_delay(session, week, now)
                        error = week.last_error or "Automatic selection failed"
                        session.commit()
                        repaired += 1
                        if send:
                            _send_alert(session_factory, week_start, error, clock(), alert)
                        continue
                    send = _fail(
                        session, week, attempt, "Attempt interrupted", now, timed_out=True
                    )
                else:
                    # Decided again under the lock: a manual recovery may have published.
                    send = _publish_due_delay(session, week, now)
                    if week.next_retry_at is not None:
                        continue
                error = week.last_error or "Attempt interrupted"
                session.commit()
            repaired += 1
            if send:
                _send_alert(session_factory, week_start, error, clock(), alert)
    return repaired

