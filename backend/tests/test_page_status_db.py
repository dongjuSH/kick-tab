"""Page status for the frontend proxy (10 SEO B): the same answer the page's own API gives."""

import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import settings
from app.db.session import get_db
from app.main import app
from app.models.fixture import Fixture

pytestmark = pytest.mark.skipif(
    os.environ.get("KICKTAB_DB_TESTS") != "1",
    reason="opt-in: set KICKTAB_DB_TESTS=1 (reads the dev database inside a rolled-back session)",
)

CITY, WOLVES = 50, 39


@pytest.fixture
def client():
    from sqlalchemy.orm import Session

    from app.db.session import get_engine

    with get_engine().connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection)
        app.dependency_overrides[get_db] = lambda: session
        try:
            yield TestClient(app), session
        finally:
            app.dependency_overrides.clear()
            session.close()
            transaction.rollback()


def _status(client, **query):
    return client.get("/api/v1/page-status", params=query).status_code


def test_page_status_matches_each_pages_own_api(client):
    http, session = client
    fixture_id = session.scalars(select(Fixture.id).limit(1)).one()
    cur = settings.current_season
    cases = [
        ({"kind": "team", "id": CITY}, f"/api/v1/teams/{CITY}"),
        ({"kind": "team", "id": WOLVES}, f"/api/v1/teams/{WOLVES}"),
        ({"kind": "team", "id": 999_999_999}, "/api/v1/teams/999999999"),
        ({"kind": "team", "id": CITY, "season": cur - 1},
         f"/api/v1/teams/{CITY}/season-stats?season={cur - 1}"),
        ({"kind": "team", "id": CITY, "season": 1990},
         f"/api/v1/teams/{CITY}/season-stats?season=1990"),
        ({"kind": "match", "id": fixture_id}, f"/api/v1/fixtures/{fixture_id}"),
        ({"kind": "match", "id": 999_999_999}, "/api/v1/fixtures/999999999"),
        ({"kind": "standings", "league": 39}, "/api/v1/standings?league=39"),
        ({"kind": "standings", "league": 99_999}, "/api/v1/standings?league=99999"),
        ({"kind": "standings", "league": 39, "season": 1990},
         "/api/v1/standings?league=39&season=1990"),
    ]
    for query, page_api in cases:
        expected = http.get(page_api).status_code
        expected = 200 if expected == 503 and query["kind"] == "standings" else expected
        assert _status(http, **query) == expected, (query, expected)


def test_the_plain_standings_page_exists(client):
    http, _ = client
    assert _status(http, kind="standings") == 200
    # Left out, empty in the page URL, or named: the same Premier League answer (Codex N1).
    assert _status(http, kind="standings") == _status(http, kind="standings", league=39)
    assert _status(http, kind="standings", season=1990) == 404
