"""Chat 03 pure rules: status mapping, names, news classification, URL dedupe, cursors."""

from datetime import UTC, date, datetime, timedelta

import pytest

from app.config import settings
from app.models.fixture import Fixture
from app.models.reference import CompetitionSeason
from app.services.fixtures import (
    LIVE_EARLY,
    LIVE_MAX_AGE,
    SEASON_LOAD_MAX_AGE,
    SYNC_DELAY,
    SyncState,
    _score,
    covered,
    overlaps,
    stored_status,
)
from app.services.match_status import map_status
from app.services.news import InvalidCursor, decode_cursor, encode_cursor
from app.services.news_classify import (
    _BADGE_OF,
    AliasIndex,
    Classification,
    _mentioned,
    _parts,
    classify,
    plain_text,
)
from app.services.reference import normalize_name
from app.sync.news import (
    Usage,
    headline,
    latest_slot,
    limit_reached,
    normalize_url,
    url_hash,
)


def competition_badges(title: str, description: str) -> set[str]:
    """Badges whose competition is named in the text (exclusions applied, no subject rule)."""
    return {_BADGE_OF[c] for c in _mentioned(*_parts(title, description))}


@pytest.mark.parametrize(
    ("short", "status", "finish", "confirmed"),
    [
        ("NS", "scheduled", None, True),
        ("TBD", "scheduled", None, False),
        ("1H", "live", None, True),
        ("HT", "live", None, True),
        ("ET", "live", None, True),
        ("BT", "live", None, True),
        ("P", "live", None, True),
        ("LIVE", "live", None, True),
        ("SUSP", "live", None, True),
        ("INT", "live", None, True),
        ("FT", "finished", "normal", True),
        ("AET", "finished", "aet", True),
        ("PEN", "finished", "pen", True),
        ("AWD", "finished", "awarded", True),
        ("WO", "finished", "walkover", True),
        ("PST", "postponed", None, False),
        ("CANC", "cancelled", None, True),
        ("Canc", "cancelled", None, True),
        ("ABD", "abandoned", None, True),
        ("XYZ", "unknown", None, True),
        ("", "unknown", None, True),
    ],
)
def test_status_table(short, status, finish, confirmed):
    mapped = map_status(short)
    assert (mapped.status, mapped.finish_type, mapped.time_confirmed) == (
        status,
        finish,
        confirmed,
    )


def test_a_live_code_is_in_play_only_near_kickoff():
    kickoff = datetime(2026, 10, 10, 12, 0, tzinfo=UTC)
    near = kickoff + LIVE_MAX_AGE
    late = near + timedelta(minutes=1)
    early = kickoff - LIVE_EARLY - timedelta(minutes=1)  # "now" before the kickoff
    for short in ("1H", "HT", "2H", "ET", "P", "SUSP", "INT"):
        assert stored_status(short, kickoff, near).status == "live", short
        assert stored_status(short, kickoff, kickoff - LIVE_EARLY).status == "live", short
        assert stored_status(short, kickoff, late).status == "unknown", short
        assert stored_status(short, kickoff, early).status == "unknown", short
        # The live list makes a played code live whatever the kickoff; a pause stays unclear.
        listed = "unknown" if short in ("SUSP", "INT") else "live"
        assert stored_status(short, kickoff, late, listed_live=True).status == listed, short
    # Other statuses do not depend on the kickoff's age.
    for short, status in (("FT", "finished"), ("NS", "scheduled"), ("PST", "postponed")):
        assert stored_status(short, kickoff, late + timedelta(days=60)).status == status


def _fixture(status, finish=None, goals=(0, 0), penalty=(None, None)):
    return Fixture(
        status=status,
        finish_type=finish,
        goals_home=goals[0],
        goals_away=goals[1],
        score={"penalty": {"home": penalty[0], "away": penalty[1]}},
    )


def test_score_never_invents_results():
    # The provider sends 0-0 for cancelled/not-started matches: that is not a score.
    for status in ("scheduled", "postponed", "cancelled"):
        score = _score(_fixture(status))
        assert (score.home, score.away) == (None, None)
    pen = _score(_fixture("finished", "pen", goals=(1, 1), penalty=(4, 2)))
    assert (pen.home, pen.away, pen.penalty_home, pen.penalty_away) == (1, 1, 4, 2)
    normal = _score(_fixture("finished", "normal", goals=(2, 0), penalty=(None, None)))
    assert (normal.penalty_home, normal.penalty_away) == (None, None)
    abandoned = _score(_fixture("abandoned", goals=(1, 1)))
    assert (abandoned.home, abandoned.away) == (1, 1)  # score at the stoppage
    missing = _score(_fixture("live", goals=(None, None)))
    assert (missing.home, missing.away) == (None, None)


def test_normalize_name():
    assert normalize_name("Man. City") == normalize_name("man city") == "mancity"
    assert normalize_name("맨체스터 시티") == "맨체스터시티"
    assert normalize_name("Atlético Madrid") == "atleticomadrid"
    assert normalize_name("1. FC Köln") == "1fckoln"


INDEX = AliasIndex.build(
    [
        ("맨시티", 50),
        ("맨체스터 시티", 50),
        ("Man City", 50),
        ("레알 마드리드", 541),
        ("Real Madrid", 541),
        ("토트넘", 47),
        ("아스널", 42),
    ]
)


def test_uefa_and_several_teams():
    result = classify("맨시티·레알 마드리드, 챔스 리그 페이즈 맞대결", "", INDEX)
    assert result.badge == "UEFA" and result.team_ids == (50, 541) and result.keep


def test_uefa_wins_over_domestic_league():
    assert classify("토트넘, 프리미어리그 이어 챔피언스리그도 승리", "", INDEX).badge == "UEFA"


def test_league_badge_needs_explicit_competition():
    # Team names alone never imply the league badge.
    only_team = classify("토트넘, 아스널전 앞두고 훈련", "", INDEX)
    assert only_team.badge is None and only_team.team_ids == (42, 47) and only_team.keep
    assert classify("손흥민 프리미어리그 복귀설", "", INDEX).badge == "EPL"


def test_ambiguous_aliases_are_not_evidence():
    result = classify("시티, 레알과 비교되는 이유", "", INDEX)
    assert result.team_ids == () and result.badge is None and not result.keep


def test_two_domestic_leagues_are_ambiguous():
    result = classify("프리미어리그·라리가 구단 동시 이적 관심", "", INDEX)
    assert result.badge is None and result.excluded_reason == "several_leagues"


def test_competition_name_without_football_context_is_excluded():
    sponsor = classify("스포츠 브랜드, 카드사와 제휴…챔피언스리그 자산 활용", "", INDEX)
    assert sponsor.excluded_reason == "no_football_context" and not sponsor.keep


@pytest.mark.parametrize(
    "text",
    [
        "울산, AFC 챔피언스리그 엘리트 16강",
        "ACL 엘리트 조별리그 첫 경기",
        "K리그 팀의 챔피언스리그 도전",
    ],
)
def test_other_confederations_are_not_uefa(text):
    assert "UEFA" not in competition_badges(text, "")


def test_club_names_containing_afc_are_not_the_afc():
    assert competition_badges("LAFC 이적 손흥민, 유로파리그 우승 회상", "") == {"UEFA"}


def test_headline_competition_wins_over_passing_mentions():
    result = classify("라치오, 세리에A 선두 질주", "챔피언스리그 진출 경쟁도 본격화", INDEX)
    assert result.badge == "SerieA"


TOTTENHAM, PALACE = 47, 52
PARTICIPATION = {TOTTENHAM: frozenset({39, 2}), 42: frozenset({39, 2})}


def test_description_mention_needs_a_headline_team_in_that_competition():
    # No competition and no team in the headline: a mention lower down is background.
    assert classify("감독 경질설", "프리미어리그 9라운드 패배 이후 비판", INDEX).badge is None
    # A headline team playing in the named competition makes it the subject.
    match = classify("토트넘, 2-0 완승", "프리미어리그 9라운드에서 승리했다", INDEX, PARTICIPATION)
    assert match.badge == "EPL"


def test_only_a_headline_team_is_the_subject():
    # 2026-12-03 (Brave): a description's team is often a former club, so a headline
    # without a team or competition gets neither a badge nor a team from it.
    report = classify(
        "김민재 풀타임 혹평", "토트넘은 1일 프리미어리그 9라운드에서", INDEX, PARTICIPATION
    )
    assert report.badge is None and report.team_ids == () and not report.keep
    # A headline team decides; another club leading the description does not relabel it.
    other = classify(
        "토트넘, 한국인 골잡이 주목",
        "아스널전 활약 이후 프리미어리그 구단들이",
        INDEX,
        {42: frozenset({39})},
    )
    assert other.badge is None


def test_past_competition_of_a_club_is_not_the_subject():
    # Tottenham plays the Champions League this season; a Europa League memory is history.
    result = classify(
        "토트넘 절친의 속사정", "토트넘은 지난해 유로파리그 정상에 올랐다", INDEX, PARTICIPATION
    )
    assert result.badge is None and result.team_ids == (TOTTENHAM,) and result.keep


def test_story_set_in_another_league_is_not_labelled():
    # A former Premier League player now in MLS: "EPL" in the headline is only contrast.
    result = classify(
        "'EPL도 아닌데' 손흥민 길어지는 침묵",
        "LAFC는 서부 컨퍼런스 6위에 머물렀다",
        INDEX,
        PARTICIPATION,
    )
    assert result.badge is None and not result.keep
    # A Premier League club in the headline still counts despite a Saudi transfer rumour.
    rumour = classify(
        "아스널 공격수, 알힐랄 이적설", "프리미어리그 선두 아스널의 주전", INDEX, PARTICIPATION
    )
    assert rumour.badge == "EPL"


def test_acl_knee_injury_is_not_asian_competition():
    assert competition_badges("ACL 부상 복귀 앞둔 챔피언스리그", "") == {"UEFA"}


@pytest.mark.parametrize(
    ("text", "badge"),
    [
        ("브라질 세리에A 우승 경쟁", None),
        ("러시아 프리미어리그 이적", None),
        ("오스트리아 분데스리가 득점왕", None),
        ("2. 분데스리가 승격 경쟁", None),
        ("K리그1 파이널A 확정", None),
        ("리그앙 선두 PSG", "Ligue1"),
        ("Série A 최고 수비수", "SerieA"),
    ],
)
def test_other_country_leagues(text, badge):
    found = competition_badges(text, "")
    assert (next(iter(found)) if len(found) == 1 else None) == badge


def test_other_sports_and_betting_are_excluded():
    assert classify("PDC 프리미어리그 다트 우승", "", INDEX).excluded_reason == "other_sport"
    assert classify("축구토토 승무패 회차 결과 - 챔피언스리그", "", INDEX).keep is False


@pytest.mark.parametrize(
    "title, description",
    [
        ("아스널 위민 여자축구 승리", "아스널 여자축구팀이 승리했다"),
        ("맨시티, 여자 프리미어리그 선두", "맨시티 여자팀이 이겼다"),
        ("바르셀로나 라리가F 우승", ""),
        ("여자 챔피언스리그 결승", "바르셀로나 승리"),
        ("WSL 득점왕, 프리미어리그 시상식", ""),
    ],
)
def test_womens_football_is_dropped_before_team_links(title, description):
    result = classify(title, description, INDEX)
    assert result == Classification(None, (), "women") and not result.keep


def test_fc_after_a_league_name_is_not_liga_f():
    description = "스페인 프리메라리가(라리가) FC바르셀로나가 승리했다"
    result = classify("라리가 바르셀로나 승리", description, INDEX)
    assert result.excluded_reason is None and result.badge == "LaLiga"


def test_plain_text_strips_markup():
    assert plain_text("<b>맨시티</b> &quot;승리&quot;") == '맨시티 "승리"'


def test_english_aliases_match_whole_words():
    index = AliasIndex.build([("Inter", 505)])
    assert index.teams("Inter beat Milan", "") == {505}
    assert index.teams("International break", "") == set()


def test_url_normalization_merges_duplicates():
    a = normalize_url("https://www.example.com/news/1/?utm_source=newsletter#top")
    b = normalize_url("http://m.example.com/news/1")
    assert a == b == "https://example.com/news/1"
    assert url_hash(a) == url_hash(b) and len(url_hash(a)) == 64
    assert normalize_url("javascript:alert(1)") is None
    assert normalize_url("ftp://example.com/a") is None


def test_news_cursor_round_trip():
    stamp = datetime(2026, 11, 2, 6, 26, tzinfo=UTC)
    assert decode_cursor(encode_cursor(stamp, 42)) == (stamp, 42)
    with pytest.raises(InvalidCursor):
        decode_cursor("not-a-cursor")


def test_schedule_is_delayed_after_two_missed_collections():
    now = datetime.now(UTC)
    fresh = SyncState([], False, checked_at=now - SYNC_DELAY + timedelta(minutes=1))
    late = SyncState([], False, checked_at=now - SYNC_DELAY - timedelta(minutes=1))
    assert (fresh.delayed, late.delayed, SyncState([], True).delayed) == (False, True, False)


def test_covered_splits_a_range_at_the_job_window_edge():
    """A range crossing the hourly job's window keeps that job's failure: the part inside
    needs the job, the part outside the season load (Codex N2, 2026-11-19)."""
    now = datetime(2026, 11, 19, tzinfo=UTC)
    row = CompetitionSeason(
        competition_id=39, season=2026, availability="available",
        fixtures_synced_at=now, fixtures_failed_at=now + timedelta(minutes=30),
        fixtures_window_start=date(2026, 11, 13), fixtures_window_end=date(2026, 12, 7),
        season_fixtures_synced_at=now, season_fixtures_failed_at=None,
    )
    assert not covered(row, date(2026, 11, 13), date(2026, 12, 7))
    assert not covered(row, date(2026, 11, 13), date(2026, 12, 8))  # crosses the edge
    assert covered(row, date(2026, 12, 8), date(2026, 12, 9))  # outside: season load
    row.fixtures_failed_at = None
    row.season_fixtures_failed_at = now + timedelta(minutes=1)
    assert covered(row, date(2026, 11, 13), date(2026, 12, 7))
    assert not covered(row, date(2026, 11, 13), date(2026, 12, 8))  # outside part failed


def test_far_days_need_a_recent_season_load():
    """Days past the hourly job's window are confirmed by the daily whole-season load only
    while it is recent: a late load leaves the current season's far days unconfirmed, the job
    window keeps its own rule, and a past season (loaded once, by hand) is not aged (⑤)."""
    loaded = datetime(2026, 12, 6, 4, tzinfo=UTC)
    row = CompetitionSeason(
        competition_id=2, season=settings.current_season, availability="available",
        fixtures_synced_at=loaded, fixtures_failed_at=None,
        fixtures_window_start=date(2026, 12, 3), fixtures_window_end=date(2027, 1, 8),
        season_fixtures_synced_at=loaded, season_fixtures_failed_at=None,
    )
    far = date(2027, 2, 17)
    in_time = loaded + SEASON_LOAD_MAX_AGE
    late = in_time + timedelta(minutes=1)
    assert covered(row, far, far, in_time)
    assert not covered(row, far, far, late)
    assert not covered(row, date(2026, 12, 10), far, late)  # a range reaching the far part
    assert covered(row, date(2026, 12, 10), date(2026, 12, 10), late)  # inside the window
    assert covered(row, far, far)  # without `now` (no age check)
    row.season = settings.current_season - 1
    assert covered(row, far, far, late)


def test_all_failed_is_judged_against_the_window_competitions():
    """"No match and every competition failed" compares the competitions that can play in
    the window, not the season's whole list (Codex 2차 N8, 2026-11-19)."""
    state = SyncState(
        failed_competition_ids=[39, 140], never_synced=False, relevant_competition_ids=(39, 140)
    )
    assert state.all_failed
    assert not SyncState(
        failed_competition_ids=[39], never_synced=False, relevant_competition_ids=(39, 140)
    ).all_failed
    assert not SyncState(failed_competition_ids=[], never_synced=False).all_failed


def test_past_season_without_dates_counts_when_its_matches_are_stored_in_range():
    """A past season with no date metadata is not dropped when it has stored matches in the
    range (Codex 1차 D, 2026-11-19); without them it stays out."""
    day = date(2026, 1, 8)
    row = CompetitionSeason(
        competition_id=556, season=settings.current_season - 1, availability="available"
    )
    assert not overlaps(row, day, day)
    assert not overlaps(row, day, day, set())
    assert overlaps(row, day, day, {(556, settings.current_season - 1)})
    assert overlaps(
        CompetitionSeason(competition_id=556, season=settings.current_season), day, day
    )


@pytest.mark.parametrize(
    ("kst", "hours", "slot"),
    [
        ((0, 0), 24, (0, 0)), ((23, 59), 24, (0, 0)),
        ((7, 59), 8, (0, 0)), ((8, 0), 8, (8, 0)), ((23, 10), 8, (16, 0)),
        ((3, 59), 4, (0, 0)), ((5, 10), 4, (4, 0)), ((20, 0), 4, (20, 0)),
    ],
)
def test_news_slots_count_from_kst_midnight(kst, hours, slot):
    """Local once a day (00:00 KST); production 8 → 00·08·16, 4 → 00·04·…·20 (KST)."""
    from app.core.kst import KST

    now = datetime(2026, 12, 3, *kst, tzinfo=KST)
    assert latest_slot(now, hours) == datetime(2026, 12, 3, *slot, tzinfo=KST)


@pytest.mark.parametrize("name", ["NEWS_MATCHDAY_INTERVAL_HOURS", "NEWS_OFFDAY_INTERVAL_HOURS"])
def test_news_intervals_must_divide_a_day(monkeypatch, name):
    from pydantic import ValidationError

    from app.config import Settings

    monkeypatch.setenv(name, "5")
    with pytest.raises(ValidationError):
        Settings()


def test_news_limits_stop_before_going_over(monkeypatch):
    monkeypatch.setattr(settings, "news_daily_request_limit", 48)
    monkeypatch.setattr(settings, "news_monthly_budget_usd", 11.0)
    monkeypatch.setattr(settings, "news_cost_per_1000_usd", 10.0)
    assert limit_reached(Usage(today=47, month=100)) is None
    assert limit_reached(Usage(today=48, month=100)) == "daily"
    # $11 at $10 per 1,000 = 1,100 requests a month; the 1,101st is not sent.
    assert limit_reached(Usage(today=0, month=1_099)) is None
    assert limit_reached(Usage(today=0, month=1_100)) == "monthly"


def test_empty_news_settings_use_the_defaults(monkeypatch):
    """`.env.example` lists the news settings with empty values (2026-12-02)."""
    from app.config import Settings

    for name in (
        "NEWS_MATCHDAY_INTERVAL_HOURS",
        "NEWS_OFFDAY_INTERVAL_HOURS",
        "NEWS_DAILY_REQUEST_LIMIT",
        "NEWS_MONTHLY_BUDGET_USD",
        "NEWS_COST_PER_1000_USD",
    ):
        monkeypatch.setenv(name, "")
    loaded = Settings()
    assert (loaded.news_matchday_interval_hours, loaded.news_offday_interval_hours) == (24, 24)
    assert loaded.news_daily_request_limit == 8
    assert (loaded.news_monthly_budget_usd, loaded.news_cost_per_1000_usd) == (11.0, 10.0)


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("<strong>맨시티</strong> 무승부…선두 경쟁 - 마이데일리", "맨시티 무승부…선두 경쟁"),
        ("자비리, 바르셀로나행 열망 < 해외축구 < 기사본문 - 포포투", "자비리, 바르셀로나행 열망"),
        ("헤르타 6-1 대파…포칼 8강 | 위키트리", "헤르타 6-1 대파…포칼 8강"),
        ("하피냐 18골 앞세워 격돌 : 라리가 : 재경일보", "하피냐 18골 앞세워 격돌"),
        ("PSG 심사 마무리… 별도 조치 없어 - Sortiraparis.com", "PSG 심사 마무리… 별도 조치 없어"),
        # A real headline's own dash, score or colon stays.
        ("손흥민 - 토트넘 레전드의 귀환", "손흥민 - 토트넘 레전드의 귀환"),
        ("레알 마드리드 3-1 승리", "레알 마드리드 3-1 승리"),
        ("맨시티 2:1 아스널, 선두 탈환", "맨시티 2:1 아스널, 선두 탈환"),
        # Never left as a stub.
        ("맨유 - 스포츠 조선", "맨유 - 스포츠 조선"),
    ],
)
def test_headline_drops_the_site_tail_of_page_titles(title, expected):
    """Brave titles are page <title>s (user decision 2026-12-03)."""
    assert headline(title) == expected


def test_search_summary_pages_and_american_football_are_not_news():
    """2026-12-03 (Brave quality test)."""
    spam = classify("맨유 영입설 핵심 요약·FAQ 및 키워드 분석", "프리미어리그 맨유", INDEX)
    assert spam.excluded_reason == "low_quality"
    ncaa = classify("NCAA풋볼 컨퍼런스 챔피언십 경기 프리뷰", "프리미어리그", INDEX)
    assert ncaa.excluded_reason == "other_sport"
    for title in ("필드 위 승률 높이는 2026 골프 아이템 9선", "MIK 레이싱 오한솔 전임 감독 선임"):
        assert classify(title, "", INDEX).excluded_reason == "other_sport"


def test_a_football_headline_may_name_only_a_player():
    """The headline check blocks pages that are not football at all, not headlines whose
    team or competition is in the description (2026-12-03)."""
    from app.sync.news import football_headline

    assert football_headline("이강인 53분 만에 교체…슈팅 0개", INDEX, PARTICIPATION)
    assert not football_headline("2026년 낚시조끼 추천, 가성비 베스트 5", INDEX, PARTICIPATION)


def test_badge_follows_the_competition_named_first_unless_the_headline_names_one():
    """2026-12-03 (Brave): a league report that mentions the Champions League later in
    passing stays a league story; a headline naming a competition decides."""
    league = classify(
        "토트넘, 원정서 1-2 패배",
        "토트넘은 프리미어리그 14라운드에서 졌다. 주중에는 챔피언스리그 경기가 있다",
        INDEX, PARTICIPATION,
    )
    assert league.badge == "EPL"
    # One club and the Champions League named first: no badge rather than a guess.
    unsure = classify(
        "토트넘, 원정서 1-2 패배",
        "토트넘은 챔피언스리그 리그 페이즈 6차전에서 졌다. 프리미어리그에서도 부진하다",
        INDEX, PARTICIPATION,
    )
    assert unsure.badge is None and unsure.keep
    # Clubs of two leagues that both play it: a UEFA match.
    europe = {**PARTICIPATION, 541: frozenset({140, 2})}
    match = classify(
        "토트넘, 레알 마드리드 원정서 1-2 패배",
        "챔피언스리그 6차전에서 졌다. 프리미어리그에서도 부진하다",
        INDEX, europe,
    )
    assert match.badge == "UEFA"
    # A club story naming the European campaign of a club in another UEFA competition.
    transfer = classify(
        "토트넘 떠난 감독, 레알 마드리드 이사로", "챔피언스리그 우승 경력",
        INDEX, {**PARTICIPATION, 541: frozenset({140, 3})},
    )
    assert transfer.badge is None
    named = classify(
        "[챔피언스리그] 토트넘 원정 패배", "프리미어리그에 이어 또 졌다", INDEX, PARTICIPATION
    )
    assert named.badge == "UEFA"


def test_team_news_links_only_the_headline_teams():
    """2026-12-03 (Brave test): former clubs and other clubs in the description are not
    linked; a headline naming no team links none."""
    both = classify("토트넘, 아스널 꺾고 선두", "토트넘이 아스널을 이겼다", INDEX, PARTICIPATION)
    assert set(both.team_ids) == {42, 47}
    headline = classify(
        "토트넘 승리", "토트넘 출신 공격수가 맨시티에서 뛴다", INDEX, PARTICIPATION
    )
    assert headline.team_ids == (47,)
    player = classify("손흥민 2골 맹활약", "토트넘의 손흥민이 2골을 넣었다", INDEX, PARTICIPATION)
    assert player.team_ids == ()


def test_baseball_is_another_sport():
    assert classify("골든글러브 시상식 개최", "KBO 시상식", INDEX).excluded_reason == "other_sport"


def test_clubs_of_one_league_meeting_get_that_league_unless_a_tournament_is_named():
    """2026-12-03 (Brave): match reports often name no competition."""
    match = classify("토트넘, 아스널에 1-0 승리", "북런던 더비에서 이겼다", INDEX, PARTICIPATION)
    assert match.badge == "EPL"
    # One club alone does not tell which of its competitions the story is about.
    assert classify("토트넘 1-0 승리", "홈에서 이겼다", INDEX, PARTICIPATION).badge is None
    venue = classify("토트넘·아스널 홈구장, 월드컵 유치전", "경기장 후보", INDEX, PARTICIPATION)
    assert venue.badge is None
    # A tournament named in the description before the league: not a league story.
    qualifier = classify(
        "토트넘 공격수 결승골", "월드컵 예선에서 넣었다. 토트넘은 프리미어리그 5위",
        INDEX, PARTICIPATION,
    )
    assert qualifier.badge is None and qualifier.team_ids == (47,)


def test_friendlies_and_transfer_stories_get_no_guessed_badge():
    """Codex 2026-12-03: the clubs' competitions alone do not make a league or UEFA story."""
    friendly = classify(
        "토트넘, 아스널과 프리시즌 친선 경기에서 1-1 무승부", "", INDEX, PARTICIPATION
    )
    assert friendly.badge is None and set(friendly.team_ids) == {42, 47} and friendly.keep
    both_in_ucl = {**PARTICIPATION, 541: frozenset({140, 2})}
    transfer = classify(
        "토트넘, 레알 마드리드 수비수 영입 추진", "챔피언스리그에서 뛰는 수비수를 원한다",
        INDEX, both_in_ucl,
    )
    assert transfer.badge is None and set(transfer.team_ids) == {47, 541}
    # A game between them still is a UEFA story.
    game = classify(
        "토트넘, 레알 마드리드에 2-1 승리", "챔피언스리그 리그 페이즈 5차전", INDEX, both_in_ucl
    )
    assert game.badge == "UEFA"
    # A business "win" is not a game (Codex 2026-12-03), here or for stored articles.
    business = "토트넘, 레알 마드리드와 유니폼 판매 경쟁서 승리"
    sales = classify(business, "챔피언스리그 참가 구단들의 유니폼 판매 실적이 발표됐다",
                     INDEX, both_in_ucl)
    assert sales.badge is None
    from app.services.news_classify import uefa_in_headline

    assert not uefa_in_headline(business, INDEX, both_in_ucl)
    # "승리" alone no longer proves a game; a score or a result verb does.
    beaten = classify("토트넘, 레알 마드리드 꺾었다", "챔피언스리그", INDEX, both_in_ucl)
    assert beaten.badge == "UEFA"


def test_domestic_cups_and_national_teams_go_to_team_news_only():
    """User decision 2026-12-03: a league badge is that league's news only (the menu says
    "프리미어리그", not "잉글랜드"). Cups, FIFA tournaments and national-team stories keep
    their headline teams for team news and get no badge, so the main page does not show them."""
    cup = classify("토트넘, 아스널 꺾고 카라바오컵 8강", "", INDEX, PARTICIPATION)
    assert cup.badge is None and set(cup.team_ids) == {42, 47} and cup.keep
    described = classify(
        "토트넘 8강 진출", "FA컵 5라운드에서 이겼다. 프리미어리그 선두와는 승점 3점차",
        INDEX, PARTICIPATION,
    )
    assert described.badge is None and described.team_ids == (47,)
    league = classify(
        "토트넘 3연승", "프리미어리그 14라운드에서 이겼다. 주중에는 FA컵 경기", INDEX,
        PARTICIPATION,
    )
    assert league.badge == "EPL"
    shield = classify("아스널, 커뮤니티 실드 우승", "", INDEX, PARTICIPATION)
    assert shield.badge is None and shield.team_ids == (42,)
    national = classify("토트넘 공격수, 대표팀 소집", "프리미어리그 득점 2위", INDEX, PARTICIPATION)
    assert national.badge is None and national.team_ids == (47,)
    cwc = classify(
        "레알 마드리드, 클럽 월드컵 결승행", "라리가 선두", INDEX, {541: frozenset({140})}
    )
    assert cwc.badge is None and cwc.team_ids == (541,)
    # No headline team: nothing to show anywhere.
    assert not classify("김민수 리그컵 결승골", "레인저스 공격수", INDEX, PARTICIPATION).keep


def test_uefa_covers_the_super_cup():
    """User decision 2026-12-03: UEFA is the Champions League, Europa League, Conference
    League and the Super Cup. A bare "슈퍼컵" is UEFA's only for a club playing it."""
    supercup = {**PARTICIPATION, 47: frozenset({39, 2, 531}), 541: frozenset({140, 2, 531})}
    named = classify("[UEFA 슈퍼컵] 토트넘 우승", "", INDEX, PARTICIPATION)
    assert named.badge == "UEFA"
    bare = classify("토트넘, 레알 마드리드 꺾고 슈퍼컵 우승", "", INDEX, supercup)
    assert bare.badge == "UEFA"
    # A club not in the UEFA Super Cup: a country's super cup, team news only.
    domestic = classify("아스널, 슈퍼컵 우승", "프리미어리그 개막 전", INDEX, PARTICIPATION)
    assert domestic.badge is None and domestic.team_ids == (42,)


def test_a_league_named_before_a_cup_in_the_headline_still_decides():
    """2026-12-03 self-review (stored headline): "U-20 월드컵 스타" describes a player in a
    La Liga story; a cup named first still means team news only."""
    star = classify(
        "라리가 승격팀 돌풍 이끄는 'U-20 월드컵 스타', 레알 마드리드행 열망", "",
        INDEX, {541: frozenset({140})},
    )
    assert star.badge == "LaLiga"
    cup = classify("독일컵 8강행… 토트넘 프리미어리그 선두와 승점차", "", INDEX, PARTICIPATION)
    assert cup.badge is None and cup.team_ids == (47,)
