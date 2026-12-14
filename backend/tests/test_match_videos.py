"""Official match videos (chat 04, 2026-12-14): matching rules, choice, re-check, YouTube
client limits and the switch-guarded API. No network, no database."""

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
    FixtureRef,
    TeamIndex,
    decide,
    rank,
    video_tab_open,
)
from app.sync.registry import OwnershipLost
from app.sync.videos import DailyUnitsReached, apply_check, spend_guard

KICKOFF = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)
AFTER = KICKOFF + timedelta(hours=3)
MAN_UTD, COVENTRY, MAN_CITY, ARSENAL = 33, 1346, 50, 42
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
):
    return FixtureRef(
        id, competition, season, f"Regular Season - {round_}", kickoff, status, finish, home, away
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
    late = AFTER + timedelta(hours=49)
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
    assert order[1] == ("domestic", "key_moments")
    assert order[2] == ("overseas", "highlight")
    assert video_tab_open("finished", "aet", True)
    assert not video_tab_open("finished", "normal", False)
    assert not video_tab_open("finished", "walkover", True)
    assert not video_tab_open("abandoned", None, True)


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
    client = _client(lambda request: sent.append(request) or httpx.Response(200, json={}))

    def lost():
        raise OwnershipLost("closed")

    client.before_request = lost
    with pytest.raises(OwnershipLost):
        client.uploads("UUx")
    client.before_request = lambda: None
    client.before_spend = spend_guard(1999, lambda: client.request_count)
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
            json={
                "items": [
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
                ]
            },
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
        return httpx.Response(200, json={"items": [item]})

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


def test_videos_job_waits_for_a_key_and_a_channel():
    from app.sync import videos

    session = MagicMock()
    session.scalar.return_value = "UCx"
    with patch.object(videos.settings, "youtube_api_key", SecretStr("")):
        assert videos._ready(session, {}) is False
    with patch.object(videos.settings, "youtube_api_key", SecretStr("k")):
        assert videos._ready(session, {}) is True
        session.scalar.return_value = None
        assert videos._ready(session, {}) is False
