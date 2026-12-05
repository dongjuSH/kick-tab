"""The sitemap list (10 SEO C) against the dev database, read inside a rolled-back session.

Every listed address must answer 200 with the data its page shows, and every table, ranking
and stage that has shown data must be listed: the list and the pages use the same rules.
"""

import os
import time

import pytest
from fastapi.testclient import TestClient

from app.api.routes.sitemap import RANKING_TYPES
from app.db.session import get_db
from app.main import app
from app.services.knockouts import STAGES
from app.services.standings import STANDINGS_IDS

pytestmark = pytest.mark.skipif(
    os.environ.get("KICKTAB_DB_TESTS") != "1",
    reason="opt-in: set KICKTAB_DB_TESTS=1 (reads the dev database inside a rolled-back session)",
)
STORED_ONLY = {"X-KickTab-Stored-Only": "1"}
UEFA = (2, 3, 848)


@pytest.fixture
def http():
    from sqlalchemy.orm import Session

    from app.db.session import get_engine

    with get_engine().connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection)
        app.dependency_overrides[get_db] = lambda: session
        try:
            yield TestClient(app)
        finally:
            app.dependency_overrides.clear()
            session.close()
            transaction.rollback()


def _get(http, path, **params):
    return http.get(path, params=params, headers=STORED_ONLY)


def _listed(http):
    started = time.monotonic()
    response = http.get("/api/v1/sitemap")
    elapsed = time.monotonic() - started
    assert response.status_code == 200, response.text
    body = response.json()
    assert elapsed < 10, f"sitemap list took {elapsed:.1f}s"
    return body["data"], body["meta"]


def test_every_listed_page_answers_200_with_shown_data(http):
    data, meta = _listed(http)
    assert meta == {"partial": []}
    assert data["teams"], "public teams"
    for team in data["teams"]:
        assert _get(http, f"/api/v1/teams/{team}").status_code == 200, team
    assert data["tables"], "tables"
    for table in data["tables"]:
        league, season = table["league"], table["season"]
        rows = _get(http, "/api/v1/standings", league=league, season=season)
        assert rows.status_code == 200, table
        assert any(group["rows"] for group in rows.json()["data"]["groups"]), table
        for kind in table["types"]:
            items = _get(http, "/api/v1/player-rankings", league=league, season=season, type=kind)
            assert items.status_code == 200 and items.json()["data"]["items"], (table, kind)
        for stage in table["stages"]:
            ties = _get(http, "/api/v1/knockouts", league=league, season=season, stage=stage)
            assert ties.status_code == 200, (table, stage)
            assert any(tie["legs"] for tie in ties.json()["data"]["ties"]), (table, stage)


def test_every_page_with_shown_data_is_listed(http):
    data, _ = _listed(http)
    listed = {(t["league"], t["season"]): t for t in data["tables"]}
    for season in (item["season"] for item in data["seasons"]):
        for league in STANDINGS_IDS:
            rows = _get(http, "/api/v1/standings", league=league, season=season)
            groups = rows.json()["data"]["groups"] if rows.status_code == 200 else []
            shown = any(group["rows"] for group in groups)
            assert shown == ((league, season) in listed), (league, season)
            if not shown:
                continue
            table = listed[(league, season)]
            for kind in RANKING_TYPES:
                items = _get(
                    http, "/api/v1/player-rankings", league=league, season=season, type=kind
                )
                has = items.status_code == 200 and bool(items.json()["data"]["items"])
                assert has == (kind in table["types"]), (league, season, kind)
            if league not in UEFA:
                assert table["stages"] == []
                continue
            for stage in STAGES:
                ties = _get(http, "/api/v1/knockouts", league=league, season=season, stage=stage)
                found = ties.json()["data"]["ties"] if ties.status_code == 200 else []
                has = any(tie["legs"] for tie in found)
                assert has == (stage in table["stages"]), (league, season, stage)
