"""Official match videos (chat 04, 2026-12-14): matching rules, choice, re-check, YouTube
client limits and the switch-guarded API. No network, no database."""

from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.db.session import get_db
from app.main import app
from app.providers.youtube import (
    VideoState,
    YouTubeClient,
    YouTubeError,
    YouTubeStopped,
    YouTubeTransient,
    plays_in,
)
from app.schemas.match_detail import MatchVideo
from app.services.match_videos import (
    ChannelRef,
    Decision,
    FixtureRef,
    TeamIndex,
    decide,
    rank,
    video_tab_open,
    video_tab_shown,
)
from app.services.youtube_units import DailyUnitsReached
from app.sync.registry import OwnershipLost
from app.sync.videos import apply_check

KICKOFF = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)
AFTER = KICKOFF + timedelta(hours=3)
MAN_UTD, COVENTRY, MAN_CITY, ARSENAL = 33, 1346, 50, 42
WEEK = timedelta(days=7)
COUPANG = ChannelRef("UCcoupang", "domestic", frozenset({39, 45, 140, 78, 61}))
INDEX = TeamIndex(
    [
        ("맨체스터 유나이티드", MAN_UTD),
        ("맨유", MAN_UTD),
        ("Manchester United", MAN_UTD),
        ("코번트리 시티", COVENTRY),
        ("코번트리", COVENTRY),
        ("Coventry", COVENTRY),
        ("맨체스터 시티", MAN_CITY),
        ("맨시티", MAN_CITY),
        ("Manchester City", MAN_CITY),
        ("아스널", ARSENAL),
        ("Arsenal", ARSENAL),
    ]
)


def fixture(
    id=1557503,
    competition=39,
    status="finished",
    finish="normal",
    round_=15,
    kickoff=KICKOFF,
    home=MAN_UTD,
    away=COVENTRY,
    season=2025,
    goals=(None, None),
):
    return FixtureRef(
        id,
        competition,
        season,
        f"Regular Season - {round_}",
        kickoff,
        status,
        finish,
        home,
        away,
        *goals,
    )


def run(title, fixtures=None, published=AFTER, channel=COUPANG):
    return decide(title, published, channel, fixtures or [fixture()], INDEX)


def test_team_names_keep_the_longest_hit():
    assert INDEX.teams("맨체스터 유나이티드 vs 맨체스터 시티") == {MAN_UTD, MAN_CITY}
    assert INDEX.teams("Manchester United v Coventry | Highlights") == {MAN_UTD, COVENTRY}
    assert INDEX.teams("Arsenalfan interview") == set()  # English names keep word boundaries


def test_a_highlight_of_one_finished_match_is_linked():
    decision = run("[25-26 PL] 15R 맨유 vs 코번트리 하이라이트")
    assert (decision.state, decision.fixture_id, decision.kind) == ("linked", 1557503, "highlight")
    assert run("맨유 코번트리 선제골 장면").kind == "key_moments"


@pytest.mark.parametrize(
    ("title", "reason"),
    [
        ("맨유 위민 vs 코번트리 여자 하이라이트", "women"),
        ("Manchester United U-21 v Coventry Highlights", "youth"),
        ("[레전드 매치] 맨유 vs 코번트리 하이라이트", "re_edit"),
        ("15R 모든 골 모음 하이라이트", "compilation"),
        ("맨유 vs 코번트리 경기 후 인터뷰", "not_match"),
        ("맨유 vs 코번트리 풀 매치 다시보기", "not_highlight"),
        ("맨유 하이라이트", "one_team"),
        ("맨유 vs 코번트리, 맨시티 하이라이트", "many_teams"),
    ],
)
def test_held_videos(title, reason):
    decision = run(title)
    assert (decision.state, decision.fixture_id, decision.hold_reason) == ("held", None, reason)


def test_league_and_cup_meeting_in_the_same_window_needs_the_competition_name():
    league = fixture()
    cup = fixture(id=99, competition=45, kickoff=KICKOFF - timedelta(hours=40))
    assert run("맨유 vs 코번트리 하이라이트", [league, cup]).hold_reason == "several_matches"
    linked = run("[FA컵] 맨유 vs 코번트리 하이라이트", [league, cup])
    assert (linked.state, linked.fixture_id) == ("linked", 99)


@pytest.mark.parametrize(
    ("title", "reason"),
    [
        ("[25-26 PL] 14R 맨유 vs 코번트리 하이라이트", "round_mismatch"),
        ("[24-25 PL] 맨유 vs 코번트리 하이라이트", "season_mismatch"),
        ("[분데스리가] 맨유 vs 코번트리 하이라이트", "competition_mismatch"),
    ],
)
def test_clues_that_disagree_with_the_match_hold_it(title, reason):
    assert run(title).hold_reason == reason


def test_match_time_channel_rights_and_finish_rules():
    late = AFTER + timedelta(hours=97)
    assert run("맨유 vs 코번트리 하이라이트", published=late).hold_reason == "no_match_in_window"
    before = KICKOFF - timedelta(minutes=5)
    assert run("맨유 vs 코번트리 하이라이트", published=before).hold_reason == "no_match_in_window"
    spotv = ChannelRef("UCspotv", "domestic", frozenset({2, 3, 848}))
    assert (
        run("맨유 vs 코번트리 하이라이트", channel=spotv).hold_reason
        == "competition_outside_channel"
    )
    live = run("맨유 vs 코번트리 선제골", [fixture(status="live", finish=None)])
    assert (live.state, live.hold_reason) == ("pending", "match_not_finished")
    awarded = run("맨유 vs 코번트리 하이라이트", [fixture(finish="awarded")])
    assert awarded.hold_reason == "not_normal_finish"
    assert run("맨유 vs 코번트리 하이라이트", [fixture(finish="pen")]).state == "linked"


def test_preference_order_and_video_tab():
    order = sorted(
        [
            ("overseas", "highlight"),
            ("domestic", "key_moments"),
            ("domestic", "highlight"),
            ("overseas", "key_moments"),
        ],
        key=lambda pair: rank(*pair),
    )
    assert order[0] == ("domestic", "highlight")
    assert order[1] == ("overseas", "highlight")  # a whole match before one domestic goal
    assert order[2] == ("domestic", "key_moments")
    assert video_tab_open("finished", "aet", True)
    assert not video_tab_open("finished", "normal", False)
    assert not video_tab_open("finished", "walkover", True)
    assert not video_tab_open("abandoned", None, True)
    # 2026-12-22: a dimmed tab wherever the record tabs are, none while the switch is off.
    assert video_tab_shown("live", True) and video_tab_shown("finished", True)
    assert not video_tab_shown("scheduled", True)
    assert not video_tab_shown("abandoned", True)
    assert not video_tab_shown("finished", False)


def state(**overrides):
    values = dict(
        video_id="v1",
        channel_id="UCcoupang",
        title="t",
        description="",
        published_at=AFTER,
        privacy="public",
        embeddable=True,
        plays_in_korea=True,
        duration="PT3M",
    )
    return VideoState(**(values | overrides))


def test_recheck_deletes_gone_videos_and_switches_unplayable_ones():
    now = AFTER + timedelta(days=2)
    row = SimpleNamespace(
        fixture_id=1557503,
        state="linked",
        checked_at=AFTER,
        title="t",
        privacy="public",
        embeddable=True,
        plays_in_korea=True,
    )
    assert apply_check(row, None, now) is True  # deleted or private: drop the row
    assert apply_check(row, state(plays_in_korea=False), now) is False
    assert (row.state, row.checked_at) == ("unavailable", now)
    assert apply_check(row, state(), now) is False
    assert row.state == "linked"
    apply_check(row, state(privacy="unlisted"), now)
    assert row.state == "unavailable"


def test_region_restriction_reading():
    assert plays_in(None)
    assert plays_in({"allowed": ["KR", "JP"]})
    assert not plays_in({"allowed": ["GB"]})
    assert not plays_in({"blocked": ["KR"]})
    assert plays_in({"blocked": ["US"]})


PLAYLIST = {"kind": "youtube#playlistItemListResponse", "items": []}


def videos_answer(*items):
    return {"kind": "youtube#videoListResponse", "items": list(items)}


def _client(handler, key="test-key"):
    return YouTubeClient(SecretStr(key), transport=httpx.MockTransport(handler))


def test_quota_or_refused_key_stops_every_further_call():
    sent = []

    def handler(request):
        sent.append(request)
        body = {"error": {"errors": [{"reason": "quotaExceeded"}]}}
        return httpx.Response(403, json=body)

    client = _client(handler)
    with pytest.raises(YouTubeStopped):
        client.uploads("UUx")
    with pytest.raises(YouTubeStopped):
        client.videos(["a"])
    assert len(sent) == 1 and client.request_count == 1
    assert "test-key" not in str(client.stopped)


def test_transient_failures_are_counted_and_not_retried():
    client = _client(lambda request: httpx.Response(503, json={}))
    with pytest.raises(YouTubeTransient):
        client.videos(["a"])
    assert client.request_count == 1
    with pytest.raises(YouTubeError):
        _client(
            lambda r: httpx.Response(404, json={"error": {"errors": [{"reason": "x"}]}})
        ).videos(["a"])


def test_ownership_and_daily_cap_are_checked_before_sending():
    sent = []
    client = _client(lambda request: sent.append(request) or httpx.Response(200, json=PLAYLIST))

    def lost():
        raise OwnershipLost("closed")

    client.before_request = lost
    with pytest.raises(OwnershipLost):
        client.uploads("UUx")
    client.before_request = lambda: None
    reserved = []

    def budget(units):
        if reserved:
            raise DailyUnitsReached("daily unit limit 2000 reached")
        reserved.append(units)

    client.before_spend = budget
    client.uploads("UUx")  # the 2,000th unit of the day is allowed
    with pytest.raises(DailyUnitsReached):
        client.uploads("UUx")
    assert len(sent) == 1
    empty = _client(lambda request: sent.append(request) or httpx.Response(200, json={}), key="")
    with pytest.raises(YouTubeStopped):
        empty.videos(["a"])
    assert len(sent) == 1


def test_videos_list_reads_state_and_skips_missing_ids():
    def handler(request):
        assert request.url.params["part"] == "snippet,status,contentDetails"
        return httpx.Response(
            200,
            json=videos_answer(
                {
                    "id": "a",
                    "snippet": {
                        "channelId": "UCc",
                        "title": "맨유 vs 코번트리 하이라이트",
                        "publishedAt": "2026-12-06T18:00:00Z",
                        "description": "d",
                    },
                    "status": {"privacyStatus": "public", "embeddable": False},
                    "contentDetails": {
                        "regionRestriction": {"blocked": ["KR"]},
                        "duration": "PT5M",
                    },
                }
            ),
        )

    states = _client(handler).videos(["a", "gone"])
    assert list(states) == ["a"]
    assert states["a"].embeddable is False and states["a"].plays_in_korea is False


@pytest.fixture
def api():
    return TestClient(app, raise_server_exceptions=False)


def _fixture_row(status="finished", finish="normal"):
    return SimpleNamespace(
        id=1557503,
        competition_id=39,
        status=status,
        finish_type=finish,
        season=2025,
        round="Regular Season - 15",
        status_long_raw="Match Finished",
        status_short_raw="FT",
        synced_at=AFTER,
        home_team_id=MAN_UTD,
        away_team_id=COVENTRY,
    )


def test_video_api_is_closed_while_the_switch_is_off(api):
    session = MagicMock()
    session.get.side_effect = lambda model, key: (
        _fixture_row() if model.__name__ == "Fixture" else SimpleNamespace(active=True)
    )
    app.dependency_overrides[get_db] = lambda: session
    try:
        with patch("app.api.routes.matches.settings.video_links_enabled", False):
            closed = api.get("/api/v1/fixtures/1557503/video")
        video = MatchVideo(
            video_id="v1",
            title="t",
            kind="highlight",
            channel_title="쿠팡플레이",
            language="ko",
            url="https://www.youtube.com/watch?v=v1",
            playable=False,
        )
        with (
            patch("app.api.routes.matches.settings.video_links_enabled", True),
            patch("app.api.routes.matches.published_video", return_value=video),
        ):
            opened = api.get("/api/v1/fixtures/1557503/video")
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert closed.status_code == 404
    assert opened.status_code == 200
    assert opened.json()["data"]["video"]["url"] == "https://www.youtube.com/watch?v=v1"


def test_made_for_kids_videos_are_never_embedded():
    def handler(request):
        item = {
            "id": "k",
            "snippet": {"channelId": "UCc", "title": "t", "publishedAt": "2026-12-06T18:00:00Z"},
            "status": {"privacyStatus": "public", "embeddable": True, "madeForKids": True},
            "contentDetails": {},
        }
        return httpx.Response(200, json=videos_answer(item))

    assert _client(handler).videos(["k"])["k"].embeddable is False


def test_foreign_highlight_words_and_score_form():
    from app.services.match_videos import video_kind

    assert video_kind("REAL MADRID 5 - 0 CA OSASUNA | RESUMEN LALIGA EA SPORTS") == "highlight"
    assert video_kind("Résumé : Lens - Lille") == "highlight"
    assert video_kind("MAXI SINTESI JUVENTUS-UDINESE 4-0") == "highlight"
    olympique = (
        "OLYMPIQUE LYONNAIS - OLYMPIQUE DE MARSEILLE (1-2) | Week 14 - Ligue 1 McDonald's 26/27"
    )
    assert video_kind(olympique) == "highlight"
    assert video_kind("[UEL] '승부를 원점으로' 양현준의 헤더 (12.11)") is None
    assert run("TOUS LES BUTS de la 14ème journée | Ligue 1").hold_reason == "compilation"


def test_single_syllable_and_shared_names():
    lille, stuttgart, inter, milan, liverpool = 79, 172, 505, 489, 40
    index = TeamIndex(
        [
            ("릴", lille),
            ("릴레스트룀", 321),
            ("슈투트가르트", stuttgart),
            ("인터 밀란", inter),
            ("Inter Milan", inter),
            ("Inter", inter),
            ("Milan", milan),
            ("리버풀", liverpool),
            ("Liverpool", liverpool),
        ]
    )
    assert index.teams("[26/27 UCL] 슈투트가르트 vs 릴 하이라이트") == {stuttgart, lille}
    assert index.teams("릴레스트룀 vs 리버풀") == {321, liverpool}  # "릴" never inside a word
    assert index.teams("릴리 vs 리버풀") == {liverpool}
    assert index.teams("NAPOLI-MILAN | HIGHLIGHTS") == {milan}
    assert index.teams("Inter Milan v Liverpool | Highlights") == {inter, liverpool}


def test_four_digit_season_marks_an_old_match():
    title = "MÁLAGA CF 2-0 FC BARCELONA 2016/17 | Resumen ampliado"
    index = TeamIndex([("Malaga", 1), ("Barcelona", 2)])
    match = fixture(id=7, competition=140, home=1, away=2, round_=16)
    channel = ChannelRef("UCl", "overseas", frozenset({140}))
    assert decide(title, AFTER, channel, [match], index).hold_reason == "season_mismatch"
    current = "MÁLAGA CF 0-6 FC BARCELONA 2025/26 | Resumen"
    assert decide(current, AFTER, channel, [match], index).state == "linked"


def test_score_before_a_team_initial_is_not_a_round():
    from app.services.match_videos import _named_round

    assert _named_round("REAL BETIS 1 - 1 R. RACING CLUB | RESUMEN") is None
    assert _named_round("[프리미어리그] 15R 맨유 vs 코번트리") == 15
    assert _named_round("[K리그] 38 라운드 하이라이트") == 38


def test_registration_publishes_new_channels_but_never_reopens_a_stopped_one():
    from sqlalchemy.dialects import postgresql

    from app import video_admin
    from app.providers.youtube import Channel
    from app.seed.video_channels import CHANNELS

    assert all(seed.publish for seed in CHANNELS) and len(CHANNELS) == 8
    statements = []
    session = MagicMock()
    session.execute.side_effect = lambda statement: statements.append(statement)
    client = MagicMock()
    client.__enter__.return_value = client
    client.channel.return_value = Channel("UCx", "쿠팡플레이 스포츠", "UUx", "@coupangplaysports")
    client.request_count = 1
    maker = MagicMock(
        return_value=MagicMock(__enter__=lambda self: session, __exit__=lambda *a: None)
    )
    with (
        patch.object(video_admin, "YouTubeClient", return_value=client),
        patch.object(video_admin, "get_sessionmaker", return_value=maker),
    ):
        assert video_admin.register(["coupangplay"]) == 0
    sql = str(statements[0].compile(dialect=postgresql.dialect()))
    insert_part, update_part = sql.split("ON CONFLICT")
    assert "publish" in insert_part
    assert "publish" not in update_part


def test_videos_job_waits_for_a_key_and_a_channel_but_always_purges():
    from app.sync import videos

    session = MagicMock()
    with patch.object(videos.settings, "youtube_api_key", SecretStr("")):
        session.scalar.return_value = None
        assert videos._ready(session, {}) is False  # nothing to collect, nothing expired
        session.scalar.return_value = "v-expired"
        assert videos._ready(session, {}) is True  # the 30-day purge runs without a key
    with patch.object(videos.settings, "youtube_api_key", SecretStr("k")):
        session.scalar.return_value = "UCx"
        assert videos._ready(session, {}) is True


# --- 2026-12-22: videos the first backfill of 2026-27 missed -------------------------------


def test_a_friday_match_uploaded_on_sunday_night_is_linked():
    # Bundesliga and Ligue 1 upload Friday's match 51.3 to 53 hours after kickoff.
    sunday = KICKOFF + timedelta(hours=53)
    assert run("맨유 vs 코번트리 하이라이트", published=sunday).state == "linked"
    last = KICKOFF + timedelta(hours=99)
    assert run("맨유 vs 코번트리 하이라이트", published=last).state == "linked"
    # The two teams met again inside the longer window: the title has to tell which one.
    cup = fixture(id=99, competition=45, kickoff=KICKOFF - timedelta(hours=72))
    held = run("맨유 vs 코번트리 하이라이트", [fixture(), cup])
    assert (held.state, held.hold_reason) == ("held", "several_matches")


@pytest.mark.parametrize(
    "title",
    [
        "[프리미어리그] 15R 맨유 vs 코번트리 맨시티우스 주요장면",  # part of a player's name
        "맨시티전 골이 생각나는 추가골 I 프리미어리그 I 맨유 vs 코번트리",  # a passing mention
        "Man City loanee scores | Manchester United 2-1 Coventry | Highlights",
    ],
)
def test_a_third_name_does_not_hold_the_one_joined_match(title):
    decision = run(title, [fixture(goals=(2, 1))])
    assert (decision.state, decision.fixture_id) == ("linked", 1557503)


@pytest.mark.parametrize(
    "title",
    [
        "맨시티, 맨유 vs 코번트리 하이라이트",
        "맨유 vs 코번트리 & 맨시티 하이라이트",
        "맨유 vs 코번트리 | 맨시티 vs 어딘가 하이라이트",
        "맨유 vs 코번트리 | 어딘가 vs 맨시티 하이라이트",
        "맨유 vs 코번트리 vs 맨시티 하이라이트",
        "맨유 코번트리 맨시티 하이라이트",
    ],
)
def test_a_title_of_several_matches_stays_held(title):
    assert run(title).hold_reason == "many_teams"


def test_a_late_title_that_only_mentions_the_two_teams_is_held():
    late = KICKOFF + timedelta(hours=60)
    mention = "맨유와 코번트리의 명승부, 해트트릭까지"
    assert run(mention).state == "linked"
    assert run(mention, published=late).hold_reason == "late_mention"
    for title in (
        "맨유 vs 코번트리 하이라이트",
        "MANCHESTER UNITED FC - 1. FC COVENTRY | Highlights",
        "Manchester United 2-1 Coventry | Highlights",
    ):
        assert run(title, published=late).state == "linked", title
    review = "Manchester United y Coventry firman un partidazo de hat-tricks | Jornada de 3"
    assert run(review).hold_reason == "compilation"


@pytest.mark.parametrize(
    "headline",
    [
        "First Win Of The Season",
        "First Goals Of The Season",
        "Goal Of The Season?!",
        "Rashford Strikes First of the Season",
        "This Is Premier League HISTORY!",
    ],
)
def test_a_headline_about_the_season_is_no_compilation(headline):
    match = "MANCHESTER UNITED - COVENTRY | Highlights | Matchday 15"
    assert run(f"{headline} | {match}").state == "linked"
    assert run(f"{headline} | MANCHESTER UNITED-COVENTRY | HIGHLIGHTS").state == "linked"
    # Without the highlight form, or of another match, it stays held.
    assert run(f"{headline} | Manchester United v Coventry goals").state == "held"
    assert run(f"{headline} | {match}".replace("15", "14")).hold_reason == "round_mismatch"


@pytest.mark.parametrize(
    "title",
    [
        "ALL THE BEST GOALS OF THE SEASON | MANCHESTER UNITED - COVENTRY | Highlights",
        "Every Goal Of The Month | MANCHESTER UNITED - COVENTRY | Highlights",
        "Best of Rashford | Goal Of The Month: November 2025 | Highlights",
        "On This Day In History | MANCHESTER UNITED - COVENTRY | Highlights",
    ],
)
def test_real_compilations_and_old_matches_stay_held(title):
    assert run(title).hold_reason in {"compilation", "re_edit"}


def test_a_city_name_links_only_the_match_its_club_played():
    """아테네 is AEK here: a Panathinaikos match called by the city stays held."""
    aek, panathinaikos = 575, 617
    names = [("코모", 895), ("AEK 아테네", aek), ("아테네", aek), ("파나티나이코스", panathinaikos)]
    spotv = ChannelRef("UCspotv", "domestic", frozenset({2, 3, 848}))

    def at(away):
        match = fixture(competition=2, round_=5, home=895, away=away)
        title = "[25-26 UCL] 코모 vs 아테네 하이라이트"
        return decide(title, AFTER, spotv, [match], TeamIndex(names))

    assert at(aek).state == "linked"
    assert at(panathinaikos).hold_reason == "no_match_in_window"


def test_the_score_of_the_joined_match_still_has_to_agree():
    title = "Man City loanee scores | Manchester United 1-2 Coventry | Highlights"
    assert run(title, [fixture(goals=(2, 1))]).hold_reason == "score_mismatch"


# --- Codex 교차 검증 2026-12-14 (N2): wrong links found with made-up titles ---------------

REAL_MADRID, BARCELONA, INTER, AC_MILAN = 541, 529, 505, 489
CUP_INDEX = TeamIndex(
    [
        ("Real Madrid", REAL_MADRID),
        ("Barcelona", BARCELONA),
        ("Manchester United", MAN_UTD),
        ("Coventry", COVENTRY),
        ("Milan", AC_MILAN),
        ("Milan", INTER),  # the same short name for two teams
    ]
)
UEFA = ChannelRef("UCuefa", "overseas", frozenset({2}))


def knockout(**kwargs):
    from dataclasses import replace

    return replace(fixture(**kwargs), round="Round of 16")


def test_a_named_leg_must_be_the_matchs_leg():
    first = knockout(id=1, competition=2, home=REAL_MADRID, away=BARCELONA, kickoff=KICKOFF)
    second = knockout(
        id=2,
        competition=2,
        home=BARCELONA,
        away=REAL_MADRID,
        kickoff=KICKOFF + timedelta(days=7),
    )
    published = second.kickoff_at + timedelta(hours=3)
    title = "Real Madrid vs Barcelona | First Leg Highlights"
    decision = decide(title, published, UEFA, [first, second], CUP_INDEX)
    assert (decision.state, decision.hold_reason) == ("held", "leg_mismatch")
    title = "Barcelona vs Real Madrid | 2nd leg Highlights"
    assert decide(title, published, UEFA, [first, second], CUP_INDEX).fixture_id == 2


def test_b_teams_and_shared_names_are_held():
    match = fixture(id=1, competition=2, home=REAL_MADRID, away=BARCELONA, kickoff=KICKOFF)
    title = "Real Madrid B vs Barcelona B Highlights"
    assert decide(title, AFTER, UEFA, [match], CUP_INDEX).hold_reason == "youth"
    milan = fixture(id=3, competition=2, home=AC_MILAN, away=MAN_UTD, kickoff=KICKOFF)
    title = "Milan vs Manchester United Highlights"
    assert decide(title, AFTER, UEFA, [milan], CUP_INDEX).hold_reason == "ambiguous_team"


def test_a_meeting_in_another_competition_or_shortly_before_needs_a_clue():
    league = fixture(id=1, competition=39, home=MAN_UTD, away=COVENTRY, kickoff=KICKOFF)
    cup = fixture(
        id=2, competition=45, home=COVENTRY, away=MAN_UTD, kickoff=KICKOFF + timedelta(hours=30)
    )
    cup_only = ChannelRef("UCcup", "domestic", frozenset({45}))
    published = cup.kickoff_at + timedelta(hours=3)
    plain = "맨유 vs 코번트리 하이라이트"
    assert decide(plain, published, cup_only, [league, cup], INDEX).hold_reason == "needs_clue"
    named = "[FA컵] 코번트리 vs 맨유 하이라이트"
    assert decide(named, published, cup_only, [league, cup], INDEX).fixture_id == 2
    # A replay three weeks after the first meeting: an old upload has no clue -> held.
    old = fixture(id=4, competition=45, home=MAN_UTD, away=COVENTRY, kickoff=KICKOFF)
    replay = fixture(
        id=5, competition=45, home=COVENTRY, away=MAN_UTD, kickoff=KICKOFF + timedelta(days=21)
    )
    late = replay.kickoff_at + timedelta(hours=5)
    assert decide(plain, late, cup_only, [old, replay], INDEX).hold_reason == "needs_clue"


def test_a_named_score_must_be_the_result():
    match = fixture(
        id=1, competition=39, home=MAN_UTD, away=COVENTRY, kickoff=KICKOFF, goals=(2, 1)
    )
    wrong = "MANCHESTER UNITED 0-3 COVENTRY | Highlights"
    assert decide(wrong, AFTER, COUPANG, [match], INDEX).hold_reason == "score_mismatch"
    right = "MANCHESTER UNITED 2-1 COVENTRY | Highlights | 25/26"
    match26 = fixture(
        id=2, competition=39, home=MAN_UTD, away=COVENTRY, kickoff=KICKOFF, goals=(2, 1)
    )
    assert decide(right, AFTER, COUPANG, [match26], INDEX).fixture_id == 2


# --- N3 / N5: re-check and answers ---------------------------------------------------------


def test_recheck_moves_a_renamed_video_and_drops_private_ones():
    now = AFTER + timedelta(days=2)
    row = SimpleNamespace(
        fixture_id=1,
        state="linked",
        checked_at=AFTER,
        title="맨유 vs 코번트리 하이라이트",
        privacy="public",
        embeddable=True,
        plays_in_korea=True,
        kind="highlight",
        hold_reason=None,
    )
    held = Decision("held", None, None, "not_match")
    assert apply_check(row, state(title="맨유 vs 아스날 프리뷰"), now, lambda t: held) is False
    assert (row.state, row.fixture_id, row.hold_reason) == ("held", None, "not_match")
    assert apply_check(row, state(privacy="private"), now) is True


def test_broken_or_refused_answers_never_read_as_gone_videos():
    for body in ({}, {"items": []}, {"kind": "youtube#videoListResponse", "items": "x"}):
        with pytest.raises(YouTubeError) as caught:
            _client(lambda r, b=body: httpx.Response(200, json=b)).videos(["a"])
        assert not isinstance(caught.value, YouTubeStopped)
    for status in (429, 403):
        client = _client(lambda r, s=status: httpx.Response(s, text="<html>no</html>"))
        with pytest.raises(YouTubeStopped):
            client.videos(["a"])
    unknown_kids = {
        "id": "a",
        "snippet": {"channelId": "UCc", "title": "t"},
        "status": {"privacyStatus": "public", "embeddable": True},
        "contentDetails": {},
    }
    answer = _client(lambda r: httpx.Response(200, json=videos_answer(unknown_kids)))
    assert answer.videos(["a"])["a"].embeddable is False  # link only until the flag is known


# --- Codex 재검증 2026-12-14 (R2~R6) ---------------------------------------------------------


def test_a_replay_needs_a_clue_the_first_meeting_does_not_share():
    cup_only = ChannelRef("UCcup", "domestic", frozenset({45}))
    old = fixture(id=4, competition=45, kickoff=KICKOFF, goals=(2, 1))
    replay = fixture(id=5, competition=45, kickoff=KICKOFF + timedelta(days=5), goals=(1, 2))
    late = replay.kickoff_at + timedelta(hours=5)
    both = [old, replay]
    # "FA Cup" names both matches: it tells nothing apart.
    named = "[FA컵] 맨유 vs 코번트리 하이라이트"
    assert decide(named, late, cup_only, both, INDEX).hold_reason == "needs_clue"
    # The first match's result in the title's order: the replay (home 1-2) does not fit it.
    assert decide(
        "[FA컵] 맨유 2-1 코번트리 하이라이트", late, cup_only, both, INDEX
    ).hold_reason == "score_mismatch"
    # The replay's own result in the title's order rules the first match out.
    own = "[FA컵] 맨유 1-2 코번트리 하이라이트"
    assert decide(own, late, cup_only, both, INDEX).fixture_id == 5
    # Names in two scripts: the order is unknown and a reversed result proves nothing.
    mixed = "맨유 vs Coventry 2-1 하이라이트"
    assert decide(mixed, late, cup_only, both, INDEX).state == "held"


def test_a_named_leg_needs_both_legs_stored():
    second = knockout(
        id=2, competition=2, home=BARCELONA, away=REAL_MADRID, kickoff=KICKOFF + timedelta(days=7)
    )
    published = second.kickoff_at + timedelta(hours=3)
    title = "Barcelona vs Real Madrid | First Leg Highlights"
    assert decide(title, published, UEFA, [second], CUP_INDEX).hold_reason == "leg_unknown"
    plain = "Barcelona vs Real Madrid | Highlights"
    assert decide(plain, published, UEFA, [second], CUP_INDEX).fixture_id == 2


def test_times_aggregates_and_shootouts_are_not_scores():
    from app.services.match_videos import _named_score

    assert _named_score("Real Madrid vs Barcelona 20:45 Highlights") is None
    assert _named_score("Real Madrid 1-1 Barcelona (agg 3-2)") == (1, 1)
    assert _named_score("agg 3-2 | Real Madrid vs Barcelona") is None
    assert _named_score("Real Madrid vs Barcelona (4-3 PK)") is None
    assert _named_score("Real Madrid 2-2 Barcelona (4-3 pens)") == (2, 2)
    assert _named_score("Group B | Real Madrid 4:0 Barcelona") == (4, 0)
    match = fixture(id=1, competition=2, home=REAL_MADRID, away=BARCELONA, goals=(1, 1))
    title = "Real Madrid 1-1 Barcelona | agg 3-2 | Highlights"
    assert decide(title, AFTER, UEFA, [match], CUP_INDEX).fixture_id == 1


def test_a_korean_name_then_a_latin_name_is_not_a_b_team():
    index = TeamIndex([("레알 마드리드", REAL_MADRID), ("Barcelona", BARCELONA)])
    assert not index.scan("레알 마드리드 - Barcelona 하이라이트").reserve
    assert index.scan("레알 마드리드B vs Barcelona 하이라이트").reserve


def _units_engine():
    import sqlite3

    from sqlalchemy import create_engine, text
    from sqlalchemy.pool import StaticPool

    def connect():
        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.create_function("now", 0, lambda: "now")
        return conn

    engine = create_engine("sqlite://", creator=connect, poolclass=StaticPool)
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE youtube_units (day TEXT PRIMARY KEY, used INT NOT NULL DEFAULT 0,"
                " refused INT NOT NULL DEFAULT 0, updated_at TEXT)"
            )
        )
    return engine


def test_budget_refusal_is_kept_and_a_day_change_reserves_again():
    from sqlalchemy import text

    from app.services import youtube_units
    from app.services.youtube_units import UnitBudget

    engine = _units_engine()

    def rows():
        with engine.connect() as conn:
            query = text("SELECT day, used, refused FROM youtube_units ORDER BY day")
            return conn.execute(query).all()

    before_midnight = datetime(2026, 12, 15, 7, 59, 59, tzinfo=UTC)  # 23:59:59 Pacific
    with patch.object(youtube_units, "pacific_day", lambda now: now.date().isoformat()):
        budget = UnitBudget(engine, limit=1, clock=lambda: before_midnight)
        budget.reserve(1)
        with pytest.raises(DailyUnitsReached):
            budget.reserve(1)
        assert rows() == [("2026-12-15", 1, 1)]  # the refusal survived the exception
        # A reservation that waited past midnight is made again on the new day.
        times = iter([before_midnight - timedelta(days=1), before_midnight, before_midnight])
        UnitBudget(engine, limit=5, clock=lambda: next(times)).reserve(1)
    assert rows() == [("2026-12-14", 1, 0), ("2026-12-15", 2, 1)]


def test_answers_with_unasked_duplicate_or_incomplete_items_fail_whole():
    good = {
        "id": "a",
        "snippet": {"channelId": "UCc", "title": "t"},
        "status": {"privacyStatus": "public", "embeddable": True, "madeForKids": False},
        "contentDetails": {},
    }
    broken = [
        [good | {"id": "other"}],  # not asked for: never read as "a is gone"
        [good, good],
        [good | {"status": {}}],
        [good | {"snippet": {"channelId": "UCc"}}],
        [good | {"contentDetails": None}],
    ]
    for items in broken:
        with pytest.raises(YouTubeError):
            _client(lambda r, i=items: httpx.Response(200, json=videos_answer(*i))).videos(["a"])
    assert (
        _client(lambda r: httpx.Response(200, json=videos_answer(good)))
        .videos(["a", "b"])["a"]
        .embeddable
    )
    channels = {"kind": "youtube#channelListResponse", "items": [{"id": "UCx", "snippet": {}}]}
    with pytest.raises(YouTubeError):
        _client(lambda r: httpx.Response(200, json=channels)).channels(["UCx"])


class _Pages:
    """playlistItems pages of (video id, hours before now); `fail_at` raises on that page."""

    def __init__(self, pages, now, fail_at=None):
        self.pages, self.now, self.fail_at, self.calls = pages, now, fail_at, 0

    def uploads(self, playlist_id, token=None):
        from app.providers.youtube import Upload, YouTubePageTokenInvalid

        if token == "expired":
            raise YouTubePageTokenInvalid("HTTP 400 invalidPageToken")
        page = int(token or 0)
        self.calls += 1
        if page == self.fail_at:
            raise YouTubeTransient("HTTP 503")
        items = [
            Upload(v, None if h is None else self.now - timedelta(hours=h))
            for v, h in self.pages[page]
        ]
        return items, str(page + 1) if page + 1 < len(self.pages) else None


def _channel_ns(point=None, token=None, head=None):
    return SimpleNamespace(
        channel_id="UCc",
        uploads_playlist_id="UUc",
        scanned_through=point,
        scan_token=token,
        scan_head=head,
        unresolved={},
    )


def _point(scan):
    return (scan.point, scan.token)


def test_uploads_are_read_back_to_the_last_scan_point():
    from app.sync.videos import _new_uploads

    now = AFTER + timedelta(days=1)
    pages = [[(f"n{i}", 0.2) for i in range(50)], [("n50", 0.3), ("old", 3)]]
    channel = _channel_ns(point=now - timedelta(hours=2))
    found, failed, points = _new_uploads(_Pages(pages, now), [channel], set(), now)
    assert len(found) == 51 and "old" not in found and not failed  # 51 in one hour: none lost
    assert _point(points["UCc"]) == (now - timedelta(hours=0.2), None)
    # A failed second page: nothing moves.
    found, failed, points = _new_uploads(_Pages(pages, now, fail_at=1), [channel], set(), now)
    assert failed == ["UCc"] and points == {}
    # Without a point (first run) the 99-hour window bounds the scan.
    first = _channel_ns()
    client = _Pages([[("a", 1), ("b", 100)], [("never", 110)]], now)
    found, _, points = _new_uploads(client, [first], {"a"}, now)
    assert found == {} and client.calls == 2 and points["UCc"].point == now - timedelta(hours=1)


def test_one_old_item_or_a_same_time_upload_never_hides_newer_ones():
    """Codex S4: point 10:00; page 1 holds 11:00 and 09:00, page 2 holds 11:30 and an upload
    listed at exactly the point that was not stored yet."""
    from app.sync.videos import _new_uploads

    now = KICKOFF + timedelta(hours=12)
    point = now - timedelta(hours=5)
    pages = [[("p1", 4), ("older", 6)], [("p2", 3.5), ("same", 5)], [("x", 9), ("y", 10)]]
    client = _Pages(pages, now)
    found, _, points = _new_uploads(client, [_channel_ns(point)], {"older"}, now)
    assert {"p1", "p2", "same"} <= set(found) and client.calls == 3
    assert _point(points["UCc"]) == (now - timedelta(hours=3.5), None)


def test_a_scan_stopped_by_the_page_cap_carries_on_next_run():
    from app.sync import videos

    now = KICKOFF + timedelta(hours=12)
    point = now - timedelta(hours=10)
    pages = [[(f"v{p}_{i}", 1) for i in range(2)] for p in range(7)] + [[("old", 11)]]
    channel = _channel_ns(point)
    with patch.object(videos, "MAX_PAGES", 5):
        found, _, points = videos._new_uploads(_Pages(pages, now), [channel], set(), now)
        assert len(found) == 10 and _point(points["UCc"]) == (None, "5")  # point kept
        channel.scan_token, channel.scan_head = "5", points["UCc"].head
        client = _Pages(pages, now)
        found, _, points = videos._new_uploads(client, [channel], set(found), now)
        assert {"v5_0", "v6_1"} <= set(found)  # newest page down to the head, then page 6
        assert client.calls == 4
        assert _point(points["UCc"]) == (now - timedelta(hours=1), None)


def test_a_channel_gone_from_a_valid_answer_goes_with_its_videos():
    from app.providers.youtube import Channel
    from app.sync.videos import _refresh_channels

    now = AFTER + timedelta(days=10)
    gone = SimpleNamespace(channel_id="UCgone", title="t")
    kept = SimpleNamespace(channel_id="UCkept", title="old", confirmed_at=AFTER)
    session = MagicMock()
    session.scalars.return_value = [gone, kept]
    client = MagicMock()
    client.channels.return_value = {"UCkept": Channel("UCkept", "new", "UUkept", None)}
    _refresh_channels(session, client, now)
    sql = [str(c[0][0]) for c in session.execute.call_args_list]
    assert any("DELETE FROM video_candidates" in q for q in sql)
    assert any("DELETE FROM video_channels" in q for q in sql)
    assert (kept.title, kept.confirmed_at) == ("new", now)


def test_channels_are_confirmed_even_when_none_collects():
    from app.sync import videos

    session = MagicMock()
    session.scalar.return_value = "UCstopped"
    with patch.object(videos.settings, "youtube_api_key", SecretStr("k")):
        assert videos._can_call(session) is True
        assert "collect" not in str(session.scalar.call_args[0][0])


def test_region_lists_tokens_and_times_are_checked():
    good = {
        "id": "a",
        "snippet": {"channelId": "UCc", "title": "t", "publishedAt": "2026-12-06T18:00:00Z"},
        "status": {"privacyStatus": "public", "embeddable": True, "madeForKids": False},
        "contentDetails": {},
    }
    bad = [
        good | {"contentDetails": {"regionRestriction": {"blocked": "KR"}}},
        good | {"snippet": good["snippet"] | {"publishedAt": "2026-12-06T18:00:00"}},
        good | {"snippet": good["snippet"] | {"publishedAt": "yesterday"}},
    ]
    for item in bad:
        with pytest.raises(YouTubeError):
            _client(lambda r, i=item: httpx.Response(200, json=videos_answer(i))).videos(["a"])
    state = _client(lambda r: httpx.Response(200, json=videos_answer(good))).videos(["a"])["a"]
    assert state.published_at == datetime(2026, 12, 6, 18, tzinfo=UTC)
    page = PLAYLIST | {"nextPageToken": 5}
    with pytest.raises(YouTubeError):
        _client(lambda r: httpx.Response(200, json=page)).uploads("UUx")
    gone = PLAYLIST | {"items": [{"id": "i", "contentDetails": {"videoId": "v"}}]}
    uploads, _ = _client(lambda r: httpx.Response(200, json=gone)).uploads("UUx")
    assert uploads[0].published_at is None  # left out for private / deleted videos


def test_a_send_past_midnight_is_counted_on_the_new_day():
    from sqlalchemy import text

    from app.services import youtube_units
    from app.services.youtube_units import UnitBudget

    engine = _units_engine()
    late = datetime(2026, 12, 15, 23, 59, 59, tzinfo=UTC)
    after = late + timedelta(seconds=2)
    times = iter([late, late, after, after, after])
    with patch.object(youtube_units, "pacific_day", lambda now: now.date().isoformat()):
        budget = UnitBudget(engine, limit=5, clock=lambda: next(times))
        budget.reserve(1)  # reserved on the 15th
        budget.confirm_day()  # the ownership check took us past midnight: the 16th too
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT day, used FROM youtube_units ORDER BY day")).all()
    assert rows == [("2026-12-15", 1), ("2026-12-16", 1)]


def test_operator_switches_never_extend_a_channel_confirmation():
    from app import video_admin

    session = MagicMock()
    maker = MagicMock(
        return_value=MagicMock(__enter__=lambda self: session, __exit__=lambda *a: None)
    )
    session.scalar.return_value = "UCx"
    with patch.object(video_admin, "get_sessionmaker", return_value=maker):
        assert video_admin.toggle("publish", "UCx", "on") == 0
    assert "confirmed_at" not in str(session.execute.call_args[0][0].compile())


# --- Codex 2차 재검증 2026-12-14 (S2) ----------------------------------------------------------

LIVERPOOL = 40
LEAGUE_INDEX = TeamIndex([("Arsenal", ARSENAL), ("Liverpool", LIVERPOOL), ("아스널", ARSENAL)])


def test_the_score_follows_the_names_right_next_to_it():
    old = fixture(id=1, home=ARSENAL, away=LIVERPOOL, kickoff=KICKOFF, goals=(2, 1))
    new = fixture(
        id=2, home=ARSENAL, away=LIVERPOOL, kickoff=KICKOFF + timedelta(days=30), goals=(1, 2)
    )
    late = new.kickoff_at + timedelta(hours=4)
    both = [old, new]
    # "Liverpool" first in the title, but "Arsenal 2-1 Liverpool" is the old match's result.
    title = "Liverpool TV | Arsenal 2-1 Liverpool Highlights"
    assert LEAGUE_INDEX.scan(title).first == ARSENAL
    assert decide(title, late, COUPANG, both, LEAGUE_INDEX).state == "held"
    assert (
        decide("Arsenal 1-2 Liverpool Highlights", late, COUPANG, both, LEAGUE_INDEX).fixture_id
        == 2
    )
    # No name right before and after the score: either order, never enough to rule out.
    loose = "Arsenal v Liverpool Highlights 1-2"
    assert LEAGUE_INDEX.scan(loose).first is None
    assert decide(loose, late, COUPANG, both, LEAGUE_INDEX).hold_reason == "needs_clue"
    # Two different scores: none is used.
    assert (
        decide("Arsenal 1-2 Liverpool | 2-1 last time", late, COUPANG, both, LEAGUE_INDEX).state
        == "held"
    )


def test_a_league_double_never_counts_as_legs():
    old = fixture(id=1, home=ARSENAL, away=LIVERPOOL, kickoff=KICKOFF)
    new = fixture(id=2, home=LIVERPOOL, away=ARSENAL, kickoff=KICKOFF + timedelta(days=30))
    late = new.kickoff_at + timedelta(hours=4)
    title = "Liverpool vs Arsenal | Second Leg Highlights"
    assert decide(title, late, COUPANG, [old, new], LEAGUE_INDEX).state == "held"


def test_a_video_that_plays_here_comes_first_and_blocked_channels_are_links():
    """2026-12-14: LaLiga / Ligue 1 / UEFA block other sites' players (error 150); their
    videos are links, and a match with a playable video shows that one."""
    from app.services import video_read

    def row(video_id, tier, kind, embed, minutes):
        video = SimpleNamespace(
            video_id=video_id,
            title=video_id,
            kind=kind,
            embeddable=True,
            published_at=AFTER + timedelta(minutes=minutes),
            first_seen_at=AFTER,
        )
        channel = SimpleNamespace(title=video_id, tier=tier, language="en", embed=embed)
        return video, channel

    session = MagicMock()
    blocked = row("laliga", "overseas", "highlight", False, 1)
    playable = row("bundesliga", "overseas", "key_moments", True, 9)
    with patch.object(video_read.settings, "video_player_enabled", True):
        session.execute.return_value.all.return_value = [blocked, playable]
        assert video_read.published_video(session, 1).video_id == "bundesliga"
        session.execute.return_value.all.return_value = [blocked]
        only = video_read.published_video(session, 1)
        assert (only.video_id, only.playable) == ("laliga", False)
        # Schalke 2-1 Gladbach showed one goal although two whole highlights were linked.
        goal = row("coupang", "domestic", "key_moments", True, 1)
        whole = row("bundesliga", "overseas", "highlight", True, 9)
        session.execute.return_value.all.return_value = [goal, whole]
        assert video_read.published_video(session, 1).video_id == "bundesliga"


# --- Codex 4차 재검증 2026-12-14 (A1~A3) ------------------------------------------------------


def test_a_score_without_its_team_order_never_rules_a_rival_out():
    old = fixture(id=1, home=ARSENAL, away=LIVERPOOL, kickoff=KICKOFF, goals=(3, 0))
    new = fixture(
        id=2, home=ARSENAL, away=LIVERPOOL, kickoff=KICKOFF + timedelta(days=30), goals=(1, 2)
    )
    late = new.kickoff_at + timedelta(hours=4)
    title = "Arsenal vs Liverpool 1-2 Highlights"
    assert LEAGUE_INDEX.scan(title).first is None
    assert decide(title, late, COUPANG, [old, new], LEAGUE_INDEX).hold_reason == "needs_clue"


def test_two_meetings_in_different_rounds_are_not_two_legs():
    from dataclasses import replace

    quarter = replace(
        fixture(id=1, competition=2, home=REAL_MADRID, away=BARCELONA, kickoff=KICKOFF),
        round="Quarter-finals",
    )
    final = replace(
        fixture(
            id=2,
            competition=2,
            home=BARCELONA,
            away=REAL_MADRID,
            kickoff=KICKOFF + timedelta(days=40),
        ),
        round="Final",
    )
    late = final.kickoff_at + timedelta(hours=4)
    title = "Barcelona vs Real Madrid | Second Leg Highlights"
    assert decide(title, late, UEFA, [quarter, final], CUP_INDEX).state == "held"


def test_an_expired_saved_page_token_restarts_only_that_scan():
    from app.sync.videos import _new_uploads

    now = KICKOFF + timedelta(hours=12)
    point = now - timedelta(hours=10)
    pages = [[("new1", 1), ("new2", 2)], [("old", 11), ("old2", 12)]]
    expired = _channel_ns(point, token="expired", head=now - timedelta(hours=3))
    other = SimpleNamespace(**{**vars(_channel_ns(point)), "channel_id": "UCo"})
    found, failed, points = _new_uploads(_Pages(pages, now), [expired, other], set(), now)
    assert not failed and {"new1", "new2"} <= set(found)
    scan = points["UCc"]
    assert (scan.point, scan.token, scan.head) == (None, None, None)  # point kept, token gone
    assert points["UCo"].point == now - timedelta(hours=1)  # the next channel is still read


def test_undated_items_never_stop_the_scan_alone():
    from app.sync.videos import _new_uploads

    now = KICKOFF + timedelta(hours=12)
    point = now - timedelta(hours=5)
    pages = [[("old", 8), ("p1", None), ("p2", None)], [("fresh", 2), ("old2", 9)], [("x", 20)]]
    found, _, _ = _new_uploads(_Pages(pages, now), [_channel_ns(point)], set(), now)
    assert "fresh" in found and {"p1", "p2"} <= set(found)


def test_unanswered_uploads_are_asked_for_99_hours_and_never_start_over():
    from app.sync.videos import _kept_unresolved, _new_uploads, _store_unresolved

    now = KICKOFF + timedelta(days=5)
    given_up = (now - timedelta(hours=100)).isoformat()
    channel = _channel_ns(now - timedelta(hours=5))
    channel.unresolved = {
        "private": given_up,
        "saved": (now - timedelta(hours=1)).isoformat(),
        "old": (now - timedelta(days=31)).isoformat(),
        "future": (now + timedelta(hours=1)).isoformat(),
        "naive": "2026-12-08T00:00:00",
        "broken": "yesterday",
    }
    pages = [[("private", None), ("fresh", None), ("new", 1)]]
    found, _, _ = _new_uploads(_Pages(pages, now), [channel], {"saved"}, now)
    assert set(found) == {"fresh", "new"}  # still listed, but asked for 99 hours already
    _store_unresolved(channel, ["fresh", "private"], {"saved", "new"}, now)
    assert channel.unresolved == {"private": given_up, "fresh": now.isoformat()}
    # Published at last: it has a time now and is asked again.
    found, _, _ = _new_uploads(_Pages([[("private", 1)]], now), [channel], set(), now)
    assert "private" in found
    channel.unresolved = ["not", "a", "dict"]
    assert _kept_unresolved(channel, now) == {}


def test_unanswered_ids_are_capped_and_cleaned_on_every_channel():
    from app.sync import videos

    now = KICKOFF + timedelta(days=3)
    channel = _channel_ns()
    channel.unresolved = {"first": (now - timedelta(hours=3)).isoformat()}
    with patch.object(videos, "MAX_UNRESOLVED", 2):
        videos._store_unresolved(channel, ["b", "c", "d"], set(), now)
    assert list(channel.unresolved) == ["first", "b"]
    channel.collect = True
    stopped = SimpleNamespace(collect=False, unresolved={"x": now.isoformat()})
    session = MagicMock()
    session.scalars.return_value = [channel, stopped]
    assert videos._unresolved_to_clean(session, now) == [(stopped, {})]


def test_undated_uploads_need_room_for_their_retry_record():
    from app.sync import videos

    now = KICKOFF + timedelta(days=3)
    channel = _channel_ns()
    channel.unresolved = {"expired": (now - timedelta(hours=52)).isoformat()}
    with patch.object(videos, "MAX_UNRESOLVED", 2):
        pages = [[("dated", 1), ("unknown", None)]]
        found, _, _ = videos._new_uploads(_Pages(pages, now), [channel], set(), now)
        assert set(found) == {"dated"}
        videos._store_unresolved(channel, found, set(), now)
        # The oldest entry is retained to suppress it. A full channel must not keep
        # fetching another undated ID that it will be unable to remember.
        for offset in (1, 2):
            later = now + timedelta(hours=offset)
            found, _, _ = videos._new_uploads(
                _Pages([[("unknown", None)]], later), [channel], set(), later
            )
            assert not found
        found, _, _ = videos._new_uploads(
            _Pages([[("unknown", None)]], now), [channel], {"dated"}, now
        )
        assert set(found) == {"unknown"}


def test_a_failed_recheck_is_reported_and_the_purge_is_committed_first():
    from app.sync import videos

    calls = []
    session = MagicMock()
    session.commit.side_effect = lambda: calls.append("commit")
    session.scalars.return_value = []
    ctx = SimpleNamespace(session=session, guard=lambda: None, recorded={})
    client = MagicMock(request_count=0)
    client.videos_in_batches.return_value = {}
    with (
        patch.object(videos, "purge_expired", lambda s, now: calls.append("purge") or 0),
        patch.object(videos, "_can_call", lambda s: True),
        patch.object(videos, "YouTubeClient", lambda: client),
        patch.object(
            videos,
            "UnitBudget",
            lambda: SimpleNamespace(limit=2000, reserve=None, confirm_day=None),
        ),
        patch.object(videos, "_refresh_channels", lambda *a: calls.append("refresh")),
        patch.object(videos, "_recheck", lambda *a: "recheck (HTTP 503)"),
        patch.object(videos, "_new_uploads", lambda *a: ({}, [], {})),
        patch.object(videos, "_redecide_pending", lambda *a: None),
    ):
        with pytest.raises(videos.JobPartialFailure, match="recheck"):
            videos.sync_videos(ctx)
    assert calls[:3] == ["purge", "commit", "refresh"]


# --- Codex 5차 재검증 2026-12-15 (N1~N4) ------------------------------------------------------


def test_legs_exist_only_in_known_two_leg_rounds():
    from dataclasses import replace

    def held(round_, competition=2):
        first = fixture(id=1, competition=competition, home=REAL_MADRID, away=BARCELONA)
        second = fixture(
            id=2,
            competition=competition,
            home=BARCELONA,
            away=REAL_MADRID,
            kickoff=KICKOFF + timedelta(days=7),
        )
        games = [replace(f, round=round_) for f in (first, second)]
        late = second.kickoff_at + timedelta(hours=4)
        title = "Barcelona vs Real Madrid | Second Leg Highlights"
        return decide(title, late, UEFA, games, CUP_INDEX)

    assert held("Round of 16").fixture_id == 2
    for round_ in (None, "", "League Phase", "League Stage - 3", "Final"):
        assert held(round_).state == "held"


def test_a_video_is_decided_by_its_own_time_whatever_is_decided_with_it():
    """Codex N2: a team that played after the upload shares the name "United"."""
    from app.sync import videos

    other, third = 901, 902
    match = fixture(id=1, home=ARSENAL, away=LIVERPOOL)
    later = fixture(id=2, home=other, away=third, kickoff=KICKOFF + timedelta(hours=10))
    names = [("Arsenal", ARSENAL), ("Liverpool", LIVERPOOL), ("Arsenal", other)]
    upload = KICKOFF + timedelta(hours=4)
    with (
        patch.object(videos, "fixtures_around", lambda *a: [match, later]),
        patch.object(videos, "team_names", lambda s, ids: [n for n in names if n[1] in ids]),
    ):
        alone = videos.Matcher(None, upload, upload)
        together = videos.Matcher(None, upload, upload + timedelta(hours=12))
        title = "Arsenal vs Liverpool Highlights"
        results = [m.decide(title, upload, COUPANG) for m in (alone, together)]
    assert results[0] == results[1] and results[0].fixture_id == 1


def test_a_page_of_old_and_undated_items_is_followed_by_one_more():
    from app.sync.videos import _new_uploads

    now = KICKOFF + timedelta(hours=12)
    point = now - timedelta(hours=5)
    quiet = [("o1", 8), ("o2", 9), ("p", None)]
    pages = [quiet, [("fresh", 2), ("o3", 9)], [("x", 20)], [("y", 21)]]
    found, _, _ = _new_uploads(_Pages(pages, now), [_channel_ns(point)], set(), now)
    assert "fresh" in found
    client = _Pages([quiet, [("p2", None), ("o4", 9)], quiet, quiet], now)
    _new_uploads(client, [_channel_ns(point)], set(), now)
    assert client.calls == 2  # never MAX_PAGES for a channel with private videos


def test_rematch_reads_only_and_applies_only_to_unmoved_rows():
    from app.sync import videos
    from app.sync.videos import Outcome

    row = SimpleNamespace(
        video_id="v",
        channel_id="UCc",
        title="t",
        published_at=AFTER,
        first_seen_at=AFTER,
        state="linked",
        fixture_id=1,
        kind="highlight",
        hold_reason=None,
        privacy="public",
        plays_in_korea=True,
    )
    channel = SimpleNamespace(
        channel_id="UCc", handle="@c", tier="domestic", competition_ids=[39]
    )
    session = MagicMock()
    session.execute.return_value = [(row, "9")]
    session.scalars.return_value = [channel]
    matcher = MagicMock()
    matcher.decide.return_value = videos.Decision("held", None, "highlight", "needs_clue")
    with patch.object(videos, "Matcher", lambda *a: matcher):
        (change,) = videos.rematch_stored(session, AFTER)
    assert (row.state, row.fixture_id) == ("linked", 1)  # the object is untouched
    assert change.after == Outcome("held", None, "highlight", "needs_clue")
    assert change.revision == "9"
    assert session.execute.call_count == 1
    assert session.execute.call_args.args[0].is_select
    session.execute.return_value = MagicMock()
    session.execute.return_value.scalar_one_or_none.return_value = None
    assert videos.apply_rematch(session, [change]) == ([], ["v"])
    where = str(session.execute.call_args[0][0])
    assert "video_candidates.xmin::text =" in where
    assert "RETURNING video_candidates.xmin::text" in where
    session.execute.return_value.scalar_one_or_none.return_value = "10"
    inverse, skipped = videos.apply_rematch(session, [change])
    assert not skipped and inverse == [videos.Rematch("v", change.after, change.before, "10")]


def test_rematch_command_saves_the_old_values_and_puts_them_back(tmp_path):
    from app import video_admin
    from app.sync.videos import Outcome, Rematch

    change = Rematch(
        "v", Outcome("linked", 1, "highlight", None), Outcome("held", None, "highlight", "x"), "9"
    )
    skipped = Rematch("skipped", change.before, change.after, "9")
    inverse = Rematch("v", change.after, change.before, "10")
    file = tmp_path / "rematch.json"
    session = MagicMock()
    with (
        patch.object(video_admin, "waiting_lock", lambda *_: nullcontext(True)),
        patch.object(video_admin, "get_sessionmaker", lambda: lambda: session),
        patch.object(video_admin, "rematch_stored", lambda *a: [change, skipped]),
        patch.object(video_admin, "apply_rematch", return_value=([inverse], ["skipped"])) as apply,
    ):
        session.__enter__.return_value = session
        assert video_admin.main(["rematch"]) == 0
        assert not apply.called and not session.commit.called
        assert video_admin.main(["rematch", "--apply", str(file)]) == 0
        apply.assert_called_once_with(session, [change, skipped])
        with pytest.raises(FileExistsError):  # earlier values are never overwritten
            video_admin.main(["rematch", "--apply", str(file)])
        apply.reset_mock()
        assert video_admin.main(["rematch", "--undo", str(file)]) == 0
        apply.assert_called_once_with(session, [inverse])


def test_a_video_listed_by_two_channels_goes_to_the_one_the_answer_names():
    from app.sync import videos

    now = datetime.now(UTC)
    first, second = _channel_ns(), _channel_ns()
    first.channel_id, second.channel_id = "UCa", "UCb"
    scan = videos.Scan(["v"], [], now, None, None)
    state = SimpleNamespace(channel_id="UCa", title="t", published_at=now)
    session, client = MagicMock(), MagicMock(request_count=0)
    session.scalars.side_effect = [[first, second], []]
    client.videos_in_batches.return_value = {"v": state}
    budget = SimpleNamespace(limit=2000, reserve=None, confirm_day=None)
    used = []
    with (
        patch.object(videos, "purge_expired", lambda *a: 0),
        patch.object(videos, "_can_call", lambda s: True),
        patch.object(videos, "YouTubeClient", lambda: client),
        patch.object(videos, "UnitBudget", lambda: budget),
        patch.object(videos, "_refresh_channels", lambda *a: None),
        patch.object(videos, "_recheck", lambda *a: None),
        patch.object(
            videos,
            "_new_uploads",
            lambda *a: ({"v": [first, second]}, [], {"UCa": scan, "UCb": scan}),
        ),
        patch.object(videos, "channel_ref", lambda c: used.append(c.channel_id)),
        patch.object(videos, "Matcher", MagicMock()),
        patch.object(videos, "candidate_row", MagicMock()),
        patch.object(videos, "_redecide_pending", lambda *a: None),
    ):
        videos.sync_videos(SimpleNamespace(session=session, guard=None, recorded={}))
    assert used == ["UCa"] and session.add.call_count == 1
    assert first.unresolved == second.unresolved == {}


# --- 2026-12-23: first half of 2025-26 -------------------------------------------------------


def test_the_home_team_named_first_rules_the_other_leg_out():
    from dataclasses import replace

    cup = ChannelRef("UCspotv", "domestic", frozenset({2}))
    first = replace(
        fixture(id=1, competition=2, home=LIVERPOOL, away=ARSENAL, kickoff=KICKOFF),
        round="Round of 16",
    )
    second = replace(
        first, id=2, home_team_id=ARSENAL, away_team_id=LIVERPOOL, kickoff_at=KICKOFF + WEEK
    )
    late = second.kickoff_at + timedelta(hours=8)
    both = [first, second]
    title = "[25/26 UCL] 아스널 vs Liverpool 3분 하이라이트｜SPOTV FOOTBALL"
    assert LEAGUE_INDEX.scan(title).home == ARSENAL
    assert decide(title, late, cup, both, LEAGUE_INDEX).fixture_id == 2
    # The other order: maybe the first leg shown again.
    title = "[25/26 UCL] Liverpool vs 아스널 3분 하이라이트｜SPOTV FOOTBALL"
    assert decide(title, late, cup, both, LEAGUE_INDEX).hold_reason == "needs_clue"
    # Not joined, or joined both ways: no order.
    for loose in ("Arsenal beat Liverpool", "Arsenal vs Liverpool | Liverpool vs Arsenal"):
        assert LEAGUE_INDEX.scan(loose).home is None
        assert decide(f"{loose} | Highlights", late, cup, both, LEAGUE_INDEX).state == "held"
    # The same home team in both meetings: the order tells nothing.
    again = replace(second, id=3, kickoff_at=second.kickoff_at - timedelta(days=30))
    title = "Arsenal vs Liverpool Highlights"
    assert decide(title, late, cup, [again, second], LEAGUE_INDEX).hold_reason == "needs_clue"


def test_a_round_written_as_an_ordinal_is_read():
    from app.services.match_videos import _named_round

    assert _named_round("JUVENTUS-NAPOLI 3-0 | HIGHLIGHTS | 22ª GIORNATA | SERIE A") == 22
    assert _named_round("Lens CARTONNE à Lyon | 34ème journée - Ligue 1") == 34
    assert _named_round("Monaco S’ÉCLATE face au Havre | 1ère journée - Ligue 1") == 1
    assert _named_round("Rennes FRAPPE FORT à Lille | 17e journée - Ligue 1") == 17
    assert _named_round("3e VICTOIRE CONSÉCUTIVE pour Rennes") is None


def test_ligue_1_headlines_are_matched_by_round_and_club():
    lens, lyon, psg, paris_fc, monaco = 116, 80, 85, 114, 91
    index = TeamIndex(
        [
            ("Lens", lens),
            ("Lyon", lyon),
            ("PSG", psg),
            ("Paris FC", paris_fc),
            ("Monaco", monaco),
            ("Tottenham", 47),
        ]
    )
    ligue_1 = ChannelRef("UCligue1", "overseas", frozenset({61, 526}), round_headlines=True)
    played = [
        fixture(id=1, competition=61, home=lyon, away=lens),
        fixture(id=2, competition=61, home=psg, away=monaco),
        fixture(id=3, competition=61, home=monaco, away=lens, kickoff=KICKOFF - WEEK, round_=14),
    ]
    end = "| 15ème journée - Ligue 1 McDonald's 25/26"

    def held(title, channel=ligue_1):
        decision = decide(title, AFTER, channel, played, index)
        return decision.fixture_id or decision.hold_reason

    assert held(f"Lens CARTONNE à Lyon {end}") == 1
    assert held(f"Thauvin DÉCISIF, Lens GARDE la place de LEADER {end}") == 1
    assert held(f"Tolisso SAUVE l'OL en TOUTE FIN de match {end}") == 1
    # A comeback is no second leg; a club of another competition is no match of the round.
    assert held(f"Monaco PLONGE malgré le RETOUR de Pogba {end}") == 2
    assert held(f"Lee et Barcola ASSURENT, le PSG ATTEND Tottenham {end}") == 2
    # Clubs of two matches of the round; none; another round or season.
    assert held(f"Lens passe DEVANT le PSG {end}") == "several_matches"
    assert held(f"João Neves fait le SHOW {end}") == "no_team"
    assert held("Lens ENCHAINE | 13ème journée - Ligue 1 McDonald's") == "no_match_in_window"
    assert held("Lens ENCHAINE | 15ème journée - Ligue 1 24/25") == "no_match_in_window"
    # Round reviews and skills keep out, and the form is read on Ligue 1's own channel only.
    for other in (
        "TOUS LES BUTS de la 15ème journée | Ligue 1 McDonald's 25/26",
        "Le FESTIVAL d'Oyedele à Lens | Top Skills - 15e journée - Ligue 1 McDonald's 25/26",
        "Résumé 15ème journée | Ligue 1 McDonald's 25/26",
    ):
        assert decide(other, AFTER, ligue_1, played, index).state == "held"
    assert held(f"Lens CARTONNE à Lyon {end}", COUPANG) == "not_highlight"
    # The title alone (before the upload time is asked for) is not passed over as no highlight.
    title = f"Lens CARTONNE à Lyon {end}"
    assert decide(title, None, ligue_1, (), TeamIndex([])).hold_reason == "no_upload_time"


# --- Cups (Codex 2026-12-24 N1~N3) -----------------------------------------------------------


ROMA, LAZIO = 497, 487
ITALY = TeamIndex([("Inter", INTER), ("Lazio", LAZIO), ("라치오", LAZIO), ("인테르", INTER)])
SERIE_A = ChannelRef("UCseriea", "overseas", frozenset({135, 137, 547}))


def italy(id, competition, kickoff=KICKOFF, round_="Final", finish="normal", home=INTER, **kw):
    from dataclasses import replace

    away = LAZIO if home == INTER else INTER
    match = fixture(id=id, competition=competition, kickoff=kickoff, finish=finish,
                    home=home, away=away, goals=(1, 2))
    return replace(match, round=round_, **kw)


def judged(title, matches, published=AFTER, channel=SERIE_A):
    decision = decide(title, published, channel, matches, ITALY)
    return decision.fixture_id or decision.hold_reason


def test_a_cup_match_takes_only_a_title_that_names_its_cup():
    final = italy(1, 547)
    assert judged("Inter 1-2 Lazio | EA SPORTS FC SUPERCUP | Highlights", [final]) == 1
    assert judged("인테르 vs 라치오 수페르코파 이탈리아나 하이라이트", [final]) == 1
    assert judged("Inter vs Lazio | Highlights", [final]) == "cup_not_named"
    # "Supercoppa Italiana" is not "Coppa Italia", nor the other way round.
    both = [final, italy(2, 137, KICKOFF - timedelta(days=20))]
    assert judged("Inter vs Lazio | Supercoppa Italiana | Highlights", both) == 1
    assert judged("Inter vs Lazio | Coppa Italia | Highlights", [final]) == "competition_mismatch"
    # Beside a cup match an unnamed title does not fall to the league match.
    league = italy(3, 135, KICKOFF - timedelta(hours=40), "Regular Season - 15")
    assert judged("Inter vs Lazio | Highlights", [final, league]) == "several_matches"


def test_a_later_league_match_does_not_make_an_old_cup_mention_timely():
    cup = italy(1, 137, round_="Round of 16")
    league = italy(2, 135, KICKOFF + timedelta(hours=60), "Regular Season - 16")
    title = "Coppa Italia Inter and Lazio Highlights"
    late = KICKOFF + timedelta(hours=70)
    assert judged(title, [cup], late) == "late_mention"
    assert judged(title, [cup, league], late) == "late_mention"
    assert judged(title, [cup]) == 1


def test_a_shootout_video_needs_a_match_decided_by_one():
    title = "FULL Unedited Penalty Shootout | Inter vs Lazio | Coppa Italia"
    assert judged(title, [italy(1, 137, round_="Round of 16")]) == "no_shootout"
    assert judged(title, [italy(1, 137, round_="Round of 16", finish="pen")]) == 1


def test_the_semi_finals_of_three_cups_have_two_legs():
    first = italy(1, 137, KICKOFF - timedelta(days=49), "Semi-finals")
    second = italy(2, 137, round_="Semi-finals", home=LAZIO)
    title = "Lazio vs Inter | Coppa Italia | Semi-final 2nd leg Highlights"
    assert judged(title, [first, second]) == 2
    assert judged(title.replace("2nd", "1st"), [first, second]) == "leg_mismatch"
    # One of the two stored, or another round: the leg stays unknown.
    assert judged(title, [second]) == "leg_unknown"
    assert judged(title, [italy(3, 137, round_="Quarter-finals", home=LAZIO)]) == "leg_unknown"


def test_every_listed_cup_can_be_named():
    from app.seed.video_channels import CHANNELS, SEASON_COMPETITIONS
    from app.services.match_videos import COMPETITION_WORDS

    listed = {c for seed in CHANNELS for c in seed.competition_ids}
    assert listed <= set(COMPETITION_WORDS)
    # A season's list may not miss what the channel's own list holds.
    for seed in CHANNELS:
        for ids in SEASON_COMPETITIONS.get(seed.handle, {}).values():
            assert ids == set(seed.competition_ids)


# --- Codex 2026-12-24, second review (N9~N12) ------------------------------------------------


@pytest.mark.parametrize(
    ("title", "result"),
    [
        ("Inter vs Lazio | Super Coppa Italiana | Highlights", 1),
        ("Inter vs Lazio | EA SPORTSFC Supercup | Highlights", 1),
        ("Inter vs Lazio | Supercoppa di Serie C | Highlights", "lower_league"),
        ("Inter vs Lazio | Friendly | Coppa Italia Highlights", "friendly"),
        # A cup that is not told apart fits neither the cup's match nor the league's.
        ("Inter vs Lazio | Supercoppa | Highlights", "unclear_cup"),
        ("Inter vs Lazio | Super Cup | Highlights", "unclear_cup"),
        ("[리그컵] 인테르 vs 라치오 하이라이트", "unclear_cup"),
        ("Inter vs Lazio | Coppa Italia, Supercoppa Italiana | Highlights", "unclear_cup"),
    ],
)
def test_a_cup_is_known_by_its_own_name_only(title, result):
    cups = [italy(1, 547), italy(2, 137, KICKOFF - timedelta(days=30), "Round of 16")]
    assert judged(title, cups) == result
    if result == "unclear_cup":
        league = italy(3, 135, round_="Regular Season - 15")
        assert judged(title, [league]) == result


def test_the_bundesliga_channel_calls_its_super_cup_supercup():
    channel = ChannelRef("UCbl", "overseas", frozenset({78, 529}), own_super_cup=529)
    cup, title = italy(1, 529), "Inter vs Lazio | Highlights | Supercup 2026"
    assert judged(title, [cup], channel=channel) == 1
    assert judged(title, [cup]) == "unclear_cup"  # another channel's
    other = "Inter vs Lazio | Highlights | UEFA Super Cup"
    assert judged(other, [cup], channel=channel) == "competition_mismatch"
    league = italy(2, 78, round_="Regular Season - 1")
    assert judged(title, [league], channel=channel) == "competition_mismatch"


def test_a_shootout_is_told_from_its_denial_and_by_its_score():
    normal = italy(1, 137, round_="Round of 16")
    pens = italy(2, 137, round_="Round of 16", finish="pen", pens_home=7, pens_away=6)
    end = "| Inter vs Lazio | Coppa Italia Highlights"
    assert judged(f"No shootout needed {end}", [normal]) == 1
    assert judged(f"A goal shootout at San Siro {end}", [normal]) == 1
    assert judged(f"Penalty shootout drama {end}", [normal]) == "no_shootout"
    assert judged(f"FULL Uncut Shootout {end}", [normal]) == "no_shootout"
    assert judged(f"Pens 7-6 {end}", [pens]) == 2
    assert judged(f"Pens 5-4 {end}", [pens]) == "score_mismatch"
    # In the title's team order; a winner named may have the score turned round.
    assert judged(f"Lazio win pens 6-7 {end}", [pens]) == 2
    both = "Inter 1-2 (6-7 pens) Lazio | Coppa Italia Highlights"
    assert judged(both, [pens]) == "score_mismatch"
    assert judged(both.replace("6-7", "7-6"), [pens]) == 2
    assert judged(f"Shootout (7-6) {end}", [pens]) == 2
    assert judged(f"Decided on penalties {end}", [pens]) == 2


def test_one_match_stored_twice_is_not_two_legs():
    title = "Inter vs Lazio | Coppa Italia | 1st leg Highlights"
    same = [italy(1, 137, round_="Semi-finals"), italy(2, 137, round_="Semi-finals", home=LAZIO)]
    assert judged(title, same) == "leg_unknown"
    week = [same[0], italy(3, 137, KICKOFF + WEEK, "Semi-finals")]  # the same team at home
    assert judged(title, week) == "leg_unknown"


# --- Codex 2026-12-24, third review (N19~N21) ------------------------------------------------


@pytest.mark.parametrize(
    ("cup", "result"),
    [
        ("Supercup", 1),
        ("Supercup 2026", 1),
        ("Super Cup Final", 1),
        ("Supercup 25", 1),
        ("Supercup 25/26", 1),
        ("Supercup 25 Austria", "unclear_cup"),
        ("Bayern win the Supercup!", 1),
        ("Swiss Super Cup", "unclear_cup"),
        ("Super Cup Austria", "unclear_cup"),
        ("Supercup | Swiss Super Cup", "unclear_cup"),
    ],
)
def test_the_bundesliga_channel_means_only_a_plain_supercup(cup, result):
    channel = ChannelRef("UCbl", "overseas", frozenset({78, 529}), own_super_cup=529)
    title = f"Inter vs Lazio | {cup} | Highlights"
    assert judged(title, [italy(1, 529)], channel=channel) == result


def test_friendly_is_held_as_a_kind_of_match_only():
    cup = italy(1, 137, round_="Round of 16")
    end = "| Inter vs Lazio | Coppa Italia Highlights"
    assert judged(f"Friendly relations restored {end}", [cup]) == 1
    assert judged(f"Friendly fire {end}", [cup]) == 1
    for kind in ("Friendly", "Club Friendlies 2026", "Pre-season friendly match", "친선경기"):
        assert judged(f"{kind} {end}", [cup]) == "friendly"


def test_a_ligue_1_headline_naming_a_cup_is_held():
    channel = ChannelRef("UCl1", "overseas", frozenset({61}), round_headlines=True)
    league = italy(1, 61, round_="Regular Season - 15")
    end = "| 15ème journée - Ligue 1 McDonald's 25/26"
    assert judged(f"Inter CARTONNE {end}", [league], channel=channel) == 1
    for cup in ("Trophée des Champions", "Coupe de France", "Supercoppa"):
        title = f"Inter CARTONNE {cup} {end}"
        assert judged(title, [league], channel=channel) == "competition_mismatch"


def test_a_shootout_score_is_checked_like_the_match_score():
    normal = italy(1, 137, round_="Round of 16")  # 1-2
    pens = italy(2, 137, round_="Round of 16", finish="pen", pens_home=4, pens_away=3)
    end = "| Inter vs Lazio | Coppa Italia Highlights"
    assert judged(f"Inter win 4-3 on penalties {end}", [normal]) == "no_shootout"
    assert judged(f"PK 4-3 {end}", [normal]) == "no_shootout"
    # The match's own score beside "PK" is no shoot-out, nor are penalties scored in it.
    assert judged(f"PK 1-2 {end}", [normal]) == 1
    assert judged(f"Two penalties {end}", [normal]) == 1
    # "Inter vs Lazio" gives the order, unless the winner's score may come first.
    assert judged(f"PK 4-3 {end}", [pens]) == 2
    assert judged(f"PK 3-4 {end}", [pens]) == "score_mismatch"
    lost = italy(3, 137, round_="Round of 16", finish="pen", pens_home=3, pens_away=4)
    assert judged(f"Lazio win 4-3 on penalties {end}", [lost]) == 3
    assert judged(f"PK 4-3 / PK 7-6 {end}", [pens]) == "score_mismatch"
    # A date is not a score.
    assert judged(f"PK 08-12-2026 {end}", [pens]) == 2
    assert judged(f"PK 08-12-2026 {end}", [normal]) == 1


def test_a_cancelled_match_is_no_leg():
    title = "Inter vs Lazio | Coppa Italia | 2nd leg Highlights"
    second = italy(2, 137, round_="Semi-finals")
    for status, other, result in (
        ("finished", "normal", 2), ("cancelled", None, "leg_unknown"),
        ("postponed", None, "leg_unknown"),
    ):
        first = italy(1, 137, KICKOFF - WEEK, "Semi-finals", other, LAZIO, status=status)
        assert judged(title, [first, second]) == result
    # Beside both legs the cancelled row does not hide them.
    legs = [italy(1, 137, KICKOFF - WEEK, "Semi-finals", home=LAZIO), second]
    void = italy(3, 137, KICKOFF - 2 * WEEK, "Semi-finals", None, LAZIO, status="cancelled")
    assert judged(title, [*legs, void]) == 2


# --- 2026-12-24, held titles of the cups read again ------------------------------------------


def test_serie_a_adds_the_shootout_to_a_score_marked_dcr_or_ap():
    pens = italy(1, 137, round_="Round of 16", finish="pen", pens_home=3, pens_away=1)  # 1-2
    end = "| HIGHLIGHTS | Coppa Italia"
    for mark in ("dcr", "DCR", "AP", "(AP)", "(dcr)", "d.c.r."):
        assert judged(f"INTER-LAZIO 4-3 {mark} {end}", [pens]) == 1
    assert judged(f"INTER-LAZIO 1-2 (AP) {end}", [pens]) == 1  # the score without them
    assert judged(f"INTER-LAZIO 4-3 {end}", [pens]) == "score_mismatch"  # not marked
    assert judged(f"INTER-LAZIO 5-3 dcr {end}", [pens]) == "score_mismatch"
    assert judged(f"INTER-LAZIO 3-4 dcr {end}", [pens]) == "score_mismatch"  # turned round
    assert judged(f"INTER 4-3 LAZIO dcr {end}", [pens]) == "score_mismatch"  # not beside it
    normal = italy(2, 137, round_="Round of 16")
    assert judged(f"INTER-LAZIO 4-3 AP {end}", [normal]) == "score_mismatch"
    assert judged(f"INTER-LAZIO 1-2 dcr {end}", [normal]) == "no_shootout"
    assert judged(f"INTER-LAZIO 1-2 AP {end}", [normal]) == 2


def test_extra_aliases_are_never_shared():
    from app.services.match_videos import EXTRA_ALIASES, fold

    names = [fold(name) for group in EXTRA_ALIASES.values() for name in group]
    assert len(names) == len(set(names))


def test_a_player_name_holding_a_club_name_does_not_hold_the_match():
    # "그리즈만" also reads 리즈 (Leeds).
    index = TeamIndex([("발레아레스", 9381), ("AT.마드리드", 530), ("리즈", 63)])
    cup = italy(1, 143, round_="Round of 32", home=9381, away_team_id=530)
    spain = ChannelRef("UCcoupang", "domestic", frozenset({143}))
    title = "[코파 델 레이] 발레아레스 vs AT.마드리드 앙투안 그리즈만 주요장면"
    assert decide(title, AFTER, spain, [cup], index).fixture_id == 1
