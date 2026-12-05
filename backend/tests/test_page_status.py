"""Page status answers without a database (10 SEO B)."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.api.routes import page_status, standings, teams
from app.db.session import get_db
from app.main import app


@pytest.fixture
def http():
    app.dependency_overrides[get_db] = lambda: object()
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_a_store_that_cannot_be_read_answers_503_not_404(http, monkeypatch):
    def down(db, team_id):
        raise OperationalError("select", {}, Exception("connection refused"))

    monkeypatch.setattr(teams, "_access", down)
    response = http.get("/api/v1/page-status", params={"kind": "team", "id": 40})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"


def test_unknown_membership_stays_503(http, monkeypatch):
    from app.api.errors import ApiError

    def unknown(db, team_id):
        raise ApiError(503, "MEMBERSHIP_UNKNOWN", "x")

    monkeypatch.setattr(teams, "_access", unknown)
    assert http.get("/api/v1/page-status", params={"kind": "team", "id": 40}).status_code == 503


@pytest.mark.parametrize("query", [
    {"kind": "team"}, {"kind": "match"}, {"kind": "team", "id": 0},
    {"kind": "team", "id": 2_147_483_648}, {"kind": "other", "id": 1},
])
def test_missing_or_malformed_ids_are_never_200(http, query):
    assert http.get("/api/v1/page-status", params=query).status_code in (404, 422)


@pytest.mark.parametrize("query", [
    {"kind": "standings"}, {"kind": "standings", "league": 39},
    {"kind": "standings", "season": 2025},
])
def test_the_plain_standings_address_is_checked_as_the_default_league(http, monkeypatch, query):
    """Codex N1: leaving the league out is the Premier League page, checked the same way."""
    seen = []

    def down(db, league, season):
        seen.append(league)
        raise OperationalError("select", {}, Exception("connection refused"))

    monkeypatch.setattr(standings, "_league", down)
    assert http.get("/api/v1/page-status", params=query).status_code == 503
    assert seen == [page_status.DEFAULT_STANDINGS_LEAGUE] == [39]


def test_the_route_is_a_plain_read(http):
    assert page_status.router.routes[0].methods == {"GET"}
