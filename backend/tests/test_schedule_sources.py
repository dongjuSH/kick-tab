"""Chat 03 provider/job/route behaviour with mocked transports and sessions (no real HTTP)."""

import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.db.session import get_db
from app.main import app
from app.models.sync_run import SyncRun
from app.providers import brave_news
from app.providers.brave_news import (
    BraveNewsClient,
    BraveNewsConfigError,
    BraveNewsError,
    BraveNewsStopped,
    BraveNewsTransient,
)
from app.sync.registry import JOBS, register_job
from app.sync.runner import run_job

KEY = SecretStr("brave-key-123")


def _client(handler):
    return BraveNewsClient(
        KEY, transport=httpx.MockTransport(handler), base_url="https://brave.test",
        sleep=lambda _: None,
    )


def test_brave_search_success_params_and_header():
    seen = {}

    def handler(request):
        seen.update(request.headers)
        seen["params"] = dict(request.url.params)
        seen["path"] = request.url.path
        item = {
            "type": "news_result", "title": "<strong>맨시티</strong> 승리", "url": "https://a.kr/1",
            "description": "d", "page_age": "2026-12-02T03:00:00",
            "thumbnail": {"src": "https://imgs.search.brave.com/x"},
        }
        return httpx.Response(200, json={"type": "news", "results": [item]})

    with _client(handler) as client:
        items = client.search("프리미어리그")
    assert client.request_count == 1 and seen["path"] == "/res/v1/news/search"
    assert seen["x-subscription-token"] == "brave-key-123"
    assert seen["params"] == {
        "q": "프리미어리그", "country": "KR", "search_lang": "ko", "ui_lang": "ko-KR",
        "count": "50", "freshness": "pd", "spellcheck": "false", "extra_snippets": "false",
        "goggles": seen["params"]["goggles"],
    }
    # Sources (2026-12-03): Brave discards everything except the listed sites.
    goggle = seen["params"]["goggles"].split("\n")
    assert goggle[0] == "$discard"
    assert "$boost,site=osen.co.kr" in goggle and "$boost,site=yna.co.kr" in goggle
    assert len(goggle) == 1 + len(brave_news.NEWS_SOURCES)
    item = items[0]
    assert item.url == "https://a.kr/1" and item.description == "d"
    # A zone-less page_age is read as UTC; no thumbnail is kept.
    assert item.published_at == datetime(2026, 12, 2, 3, 0, tzinfo=UTC)
    assert not hasattr(item, "thumbnail")


@pytest.mark.parametrize(
    ("host", "listed"),
    [
        ("www.yna.co.kr", True), ("sports.khan.co.kr", True), ("m.osen.co.kr", True),
        ("khan.co.kr", False), ("notyna.co.kr", False), ("blog.example.com", False), ("", False),
    ],
)
def test_listed_source(host, listed):
    assert brave_news.listed_source(host) is listed


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(
            200,
            json={"error": {"code": "INTERNAL", "detail": "brave-key-123"}},
        ),
        httpx.Response(200, text="<html>oops</html>"),
        httpx.Response(200, json={"type": "news"}),
    ],
)
def test_brave_errors_are_failures_not_empty_results(response):
    with _client(lambda _: response) as client, pytest.raises(BraveNewsError) as caught:
        client.search("q")
    assert "brave-key-123" not in str(caught.value)


@pytest.mark.parametrize(
    "outcome",
    [httpx.Response(500, json={"results": []}), httpx.Response(503, text="busy"),
     httpx.ConnectTimeout("slow"), httpx.ConnectError("down")],
)
def test_brave_timeouts_connection_and_5xx_are_transient(outcome):
    """Worth one retry by the news job (2026-12-03); the client itself never retries."""
    calls = []

    def handler(request):
        calls.append(request)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    with _client(handler) as client, pytest.raises(BraveNewsTransient) as caught:
        client.search("q")
    assert len(calls) == 1 and client.request_count == 1
    assert "brave-key-123" not in str(caught.value)


@pytest.mark.parametrize("status", [400, 401, 403, 404, 422, 429])
def test_brave_key_plan_or_limit_errors_stop_further_calls(status):
    calls = []

    def handler(request):
        calls.append(request)
        error = {"code": "QUOTA_LIMITED"}
        return httpx.Response(status, json={"type": "ErrorResponse", "error": error})

    with _client(handler) as client:
        with pytest.raises(BraveNewsStopped) as caught:
            client.search("a")
        assert not isinstance(caught.value, BraveNewsTransient)
        with pytest.raises(BraveNewsStopped):
            client.search("b")
    assert len(calls) == 1 and "QUOTA_LIMITED" in str(caught.value)


def test_brave_missing_key_makes_no_request():
    client = BraveNewsClient(SecretStr(""), transport=httpx.MockTransport(
        lambda _: pytest.fail("no request expected")))
    assert not client.configured
    with pytest.raises(BraveNewsConfigError):
        client.search("a")


def test_precheck_skips_without_a_sync_runs_row():
    store: dict[int, SyncRun] = {}

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def add(self, obj):
            store[len(store) + 1] = obj

        def commit(self):
            pass

    @contextmanager
    def lock(_):
        yield True

    register_job("test-precheck", precheck=lambda _s, params: bool(params.get("go")))(
        lambda ctx: None
    )
    try:
        idle = run_job("test-precheck", session_factory=Session, lock_factory=lock)
        assert idle.status == "skipped" and idle.run_id is None and store == {}
    finally:
        JOBS.pop("test-precheck")


@pytest.fixture
def client():
    session = MagicMock()
    app.dependency_overrides[get_db] = lambda: session
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.pop(get_db, None)


def test_fixtures_date_outside_collection_window_is_rejected(client):
    response = client.get("/api/v1/fixtures", params={"date": "2030-01-01"})
    body = response.json()
    assert response.status_code == 422 and body["error"]["code"] == "VALIDATION_ERROR"
    assert "date" in body["error"]["details"]["fields"]


@pytest.mark.parametrize(
    "teams", ["", "a,b", ",".join(str(i) for i in range(1, 12)), "0", "-1", "50,0"]
)
def test_favorite_schedule_requires_one_to_ten_ids(client, teams):
    """Members keep up to 10 teams (2026-11-21); an 11th id is refused."""
    response = client.get("/api/v1/fixtures/next", params={"teams": teams})
    assert response.status_code == 422


def test_team_search_requires_a_query(client):
    assert client.get("/api/v1/teams/search", params={"q": ""}).status_code == 422


def test_news_rejects_unknown_badge(client):
    assert client.get("/api/v1/news", params={"badge": "KLeague"}).status_code == 422


def test_openapi_exposes_typed_meta():
    schema = json.loads(TestClient(app).get("/openapi.json").text)["components"]["schemas"]
    assert set(schema["ScheduleMeta"]["properties"]) == {
        "updatedAt", "failedCompetitionIds", "checkedAt", "checkedThrough", "delayed",
    }
    assert set(schema["NewsMeta"]["properties"]) == {
        "nextCursor", "updatedAt", "stale", "total", "noNew",
    }
    assert set(schema["FixtureDateAvailability"]["properties"]) == {
        "date", "competitionIds", "unknownCompetitionIds",
    }
    # Chat 05: past results page meta and the season dropdown.
    assert set(schema["ResultsMeta"]["properties"]) == {
        "page", "size", "total", "updatedAt", "failedCompetitionIds",
    }
    assert set(schema["SeasonItem"]["properties"]) == {"season", "label", "current"}
    assert "seasons" in schema["CompetitionItem"]["properties"]


def _link_transport(head_status, get_status, location=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/moved":
            return httpx.Response(200)
        status = head_status if request.method == "HEAD" else get_status
        headers = {"location": location} if location and status in (301, 302) else {}
        return httpx.Response(status, headers=headers)

    return httpx.MockTransport(handler)


@pytest.mark.parametrize(
    ("head", "get", "expected"),
    [
        (200, 200, "reachable"),
        (404, 200, "reachable"),  # press sites that refuse HEAD with 404
        (404, 404, "gone"),
        (410, 410, "gone"),
        (500, 503, "unknown"),  # one failure never means deleted
        (403, 403, "unknown"),
    ],
)
def test_news_link_check(head, get, expected):
    from app.services.news_link import check_link

    assert check_link("https://press.test/a", transport=_link_transport(head, get)) == expected


def test_news_link_check_follows_redirects():
    from app.services.news_link import check_link

    transport = _link_transport(301, 301, location="https://press.test/moved")
    assert check_link("https://press.test/a", transport=transport) == "reachable"


def test_news_link_rejects_private_hosts():
    from app.services.news_link import is_public_url

    assert not is_public_url("http://127.0.0.1/admin")
    assert not is_public_url("http://localhost:8000/")
    assert not is_public_url("ftp://example.com/")


def test_news_link_unknown_article_is_404(client):
    session = MagicMock()
    session.get.return_value = None
    app.dependency_overrides[get_db] = lambda: session
    response = client.get("/api/v1/news/123/link")
    assert response.status_code == 404 and response.json()["error"]["code"] == "NOT_FOUND"


@pytest.mark.parametrize("team", ["0", "abc", ""])
def test_team_schedule_requires_a_team_id(client, team):
    assert client.get("/api/v1/fixtures/team", params={"team": team}).status_code == 422


@pytest.mark.parametrize("retry", [False, True], ids=["next-query", "retry"])
@pytest.mark.parametrize(
    "boundary",
    [
        datetime(2031, 9, 1, tzinfo=UTC),
        datetime(2031, 8, 31, 15, tzinfo=UTC),  # KST midnight
        datetime(2031, 8, 31, 19, tzinfo=UTC),  # 04:00 KST slot
    ],
    ids=["utc-month", "kst-day", "slot"],
)
def test_news_send_time_survives_a_usage_query_crossing_a_boundary(
    monkeypatch, boundary, retry,
):
    """Observe the real paced client's transport after a slow usage query.
    Recording only the timestamp supplied to the usage query would miss the boundary.
    """
    from app.sync import news as news_jobs
    from app.sync.registry import JobContext

    class Clock(datetime):
        instant = boundary - timedelta(seconds=1.5)
        monotonic = 0.0

        @classmethod
        def now(cls, tz=None):
            return cls.instant

        @classmethod
        def advance(cls, seconds):
            cls.instant += timedelta(seconds=seconds)
            cls.monotonic += seconds

    actual = []

    def respond(request):
        actual.append([request.url.params["q"], Clock.now().isoformat()])
        status = 503 if retry and len(actual) == 1 else 200
        return httpx.Response(status, json={"results": []})

    def usage(_session, at, own=()):
        times = list(own)
        # The DB result describes the period requested before its round-trip completed.
        Clock.advance(0.3)
        return news_jobs.Usage(
            sum(t >= news_jobs.kst_midnight(at) for t in times),
            sum(t >= news_jobs._month_start(at) for t in times),
        )

    db = MagicMock()
    db.scalars.return_value = []
    client = BraveNewsClient(
        KEY, transport=httpx.MockTransport(respond), sleep=Clock.advance,
    )
    monkeypatch.setattr(news_jobs, "datetime", Clock)
    monkeypatch.setattr(brave_news.time, "monotonic", lambda: Clock.monotonic)
    monkeypatch.setattr(news_jobs, "_client", lambda: client)
    monkeypatch.setattr(news_jobs, "_alias_index", lambda _: None)
    monkeypatch.setattr(news_jobs, "_participation", lambda _: {})
    monkeypatch.setattr(news_jobs, "reapply_rules", lambda *_: None)
    monkeypatch.setattr(news_jobs, "recorded_usage", usage)
    monkeypatch.setattr(news_jobs, "QUERIES", ("프리미어리그", "라리가"))
    monkeypatch.setattr(news_jobs.settings, "news_daily_request_limit", 100)
    monkeypatch.setattr(news_jobs.settings, "news_monthly_budget_usd", 100.0)

    ctx = JobContext(session=db, params={"force": "true"})
    news_jobs.sync_news(ctx)

    assert ctx.recorded["requests"] == actual
    assert ctx.api_requests == len(actual) == (3 if retry else 2)
    assert datetime.fromisoformat(actual[0][1]) < boundary
    assert datetime.fromisoformat(actual[1][1]) >= boundary


@pytest.mark.parametrize("kind", ["daily", "monthly"])
def test_news_rechecks_a_reset_limit_and_stops_at_the_new_limit(monkeypatch, kind):
    """An exhausted old period must not stop the first new-period request, and that
    request must count towards the new period's limit before the next query is sent.
    """
    from app.sync import news as news_jobs
    from app.sync.registry import JobContext, JobPartialFailure

    boundary = datetime(2031, 9, 1, 15 if kind == "daily" else 0, tzinfo=UTC)

    class Clock(datetime):
        instant = boundary - timedelta(seconds=0.1)
        monotonic = 0.0

        @classmethod
        def now(cls, tz=None):
            return cls.instant

        @classmethod
        def advance(cls, seconds):
            cls.instant += timedelta(seconds=seconds)
            cls.monotonic += seconds

    actual, checks, alerts = [], [], []

    def respond(request):
        actual.append([request.url.params["q"], Clock.now().isoformat()])
        return httpx.Response(200, json={"results": []})

    def usage(_session, at, own=()):
        checks.append(at)
        count = sum(t >= boundary for t in own) if at >= boundary else 1
        Clock.advance(0.3)
        return news_jobs.Usage(count if kind == "daily" else 0,
                               count if kind == "monthly" else 0)

    db = MagicMock()
    db.scalars.return_value = []
    client = BraveNewsClient(
        KEY, transport=httpx.MockTransport(respond), sleep=Clock.advance,
    )
    monkeypatch.setattr(news_jobs, "datetime", Clock)
    monkeypatch.setattr(brave_news.time, "monotonic", lambda: Clock.monotonic)
    monkeypatch.setattr(news_jobs, "_client", lambda: client)
    monkeypatch.setattr(news_jobs, "_alias_index", lambda _: None)
    monkeypatch.setattr(news_jobs, "_participation", lambda _: {})
    monkeypatch.setattr(news_jobs, "reapply_rules", lambda *_: None)
    monkeypatch.setattr(news_jobs, "recorded_usage", usage)
    monkeypatch.setattr(news_jobs, "_stopped_already", lambda *_: False)
    monkeypatch.setattr(news_jobs, "notify_news", alerts.append)
    monkeypatch.setattr(news_jobs, "QUERIES", ("프리미어리그", "라리가"))
    monkeypatch.setattr(
        news_jobs.settings, "news_daily_request_limit", 1 if kind == "daily" else 100,
    )
    monkeypatch.setattr(
        news_jobs.settings, "news_monthly_budget_usd", 0.01 if kind == "monthly" else 100,
    )
    monkeypatch.setattr(news_jobs.settings, "news_cost_per_1000_usd", 10.0)

    ctx = JobContext(session=db, params={"force": "true"})
    with pytest.raises(JobPartialFailure, match=f"Stopped: {kind}"):
        news_jobs.sync_news(ctx)

    assert checks[0] < boundary <= checks[1]
    assert ctx.recorded["requests"] == actual
    assert ctx.api_requests == len(actual) == 1
    assert datetime.fromisoformat(actual[0][1]) >= boundary
    assert len(alerts) == 1
    assert alerts[0].at == datetime.fromisoformat(ctx.recorded["stopped_at"])
