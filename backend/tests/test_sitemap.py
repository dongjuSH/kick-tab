"""The sitemap list without a database (10 SEO C): a store that cannot be read is 503."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.api.routes import sitemap
from app.db.session import get_db
from app.main import app


@pytest.fixture
def http():
    app.dependency_overrides[get_db] = lambda: object()
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_a_store_that_cannot_be_read_is_503_never_an_empty_list(http, monkeypatch):
    def down(db):
        raise OperationalError("select", {}, Exception("connection refused"))

    monkeypatch.setattr(sitemap, "supported_seasons", down)
    response = http.get("/api/v1/sitemap")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"


def test_a_league_without_a_collected_team_list_is_reported_partial(http, monkeypatch):
    monkeypatch.setattr(sitemap, "supported_seasons", lambda db: [])
    monkeypatch.setattr(sitemap, "_offered", lambda db, ids: set())
    monkeypatch.setattr(sitemap, "_collected", lambda db, ids: set())
    monkeypatch.setattr(sitemap, "_with_table", lambda db, ids: set())
    monkeypatch.setattr(sitemap, "_with_top_list", lambda db, ids: set())
    monkeypatch.setattr(sitemap, "_with_saves", lambda db, ids: set())
    monkeypatch.setattr(sitemap, "_with_knockouts", lambda db, ids: set())
    monkeypatch.setattr(sitemap, "current_members", lambda db: {})
    monkeypatch.setattr(sitemap, "_matches", lambda db, ids: [])
    monkeypatch.setattr(sitemap, "_finished", lambda db, ids: {})
    monkeypatch.setattr(sitemap, "unsynced_leagues", lambda db: [61])
    body = http.get("/api/v1/sitemap").json()
    assert body["meta"] == {"partial": ["teams"]}
    assert body["data"]["teams"] == []
    assert body["data"]["matches"] == [] and body["data"]["results"] == []


def test_past_results_are_listed_only_when_their_first_page_shows_matches():
    """`GET /results` answers 503 when no competition in scope was collected, and an empty
    list when none finished: neither first page is listed (SEO D)."""
    from app.services.results import SeasonCoverage

    coverage = {
        2026: SeasonCoverage(available_ids=[39, 140, 61], failed_ids=[61], never_loaded_ids=[61]),
        2025: SeasonCoverage(available_ids=[39], failed_ids=[39], never_loaded_ids=[39]),
        2024: SeasonCoverage(available_ids=[39], failed_ids=[], never_loaded_ids=[]),
    }
    finished = {(2026, 39): 12, (2026, 61): 3, (2025, 39): 5}
    listed = sitemap._results([2026, 2025, 2024], coverage, finished)
    assert [(r.season, r.competition) for r in listed] == [(2026, None), (2026, 39)]
