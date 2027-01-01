"""Server render reads never ask the provider (SEO D, Codex design review 3).

The pages the server renders read only these addresses (with `X-KickTab-Stored-Only: 1`):
the match page `GET /fixtures/{id}` and `/fixtures/{id}/context`, past results `GET /seasons`,
`/competitions`, `/results`, and the sitemap list. The attempt itself is counted:
every provider call goes through `ApiFootballClient.get`, which is replaced here by one that
records and refuses — a refusal the
code swallowed would still be counted, unlike the daily budget table.
"""

import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db.session import get_db
from app.main import app
from app.providers import api_football

pytestmark = pytest.mark.skipif(
    os.environ.get("KICKTAB_DB_TESTS") != "1",
    reason="opt-in: set KICKTAB_DB_TESTS=1 (reads the dev database inside a rolled-back session)",
)
STORED_ONLY = {"X-KickTab-Stored-Only": "1"}


@pytest.fixture
def http():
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


@pytest.fixture
def attempts(monkeypatch):
    seen: list[str] = []

    def refuse(self, endpoint, params=None):
        seen.append(endpoint)
        raise AssertionError(f"provider asked during a server render read: {endpoint}")

    monkeypatch.setattr(api_football.ApiFootballClient, "get", refuse)
    return seen


def test_server_render_reads_never_try_the_provider(http, attempts):
    client, session = http
    # One match of each stored status, and matches without stored records or meetings: the
    # ones whose browser areas would fill them from the provider.
    rows = session.execute(
        text(
            """
            select distinct on (f.status) f.id from fixtures f
            join competitions c on c.id = f.competition_id and c.active
            left join fixture_events r on r.fixture_id = f.id
            order by f.status, (r.fixture_id is null) desc, f.id desc
            """
        )
    ).all()
    ids = [row[0] for row in rows]
    assert ids, "stored matches"
    areas = ("", "/context")
    addresses = [f"/api/v1/fixtures/{match_id}{area}" for match_id in ids for area in areas]
    addresses += ["/api/v1/seasons", "/api/v1/competitions", "/api/v1/sitemap"]
    for season in (2025, 2026):
        addresses += [
            f"/api/v1/results?season={season}",
            f"/api/v1/results?season={season}&page=2",
            f"/api/v1/results?season={season}&competitions=39",
            f"/api/v1/results?season={season}&page=9999",
        ]
    addresses.append("/api/v1/results")
    for address in addresses:
        response = client.get(address, headers=STORED_ONLY)
        assert response.status_code in (200, 404, 503), (address, response.status_code)
    assert attempts == []
