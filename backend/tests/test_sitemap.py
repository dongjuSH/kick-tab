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
    monkeypatch.setattr(sitemap, "unsynced_leagues", lambda db: [61])
    body = http.get("/api/v1/sitemap").json()
    assert body["meta"] == {"partial": ["teams"]}
    assert body["data"]["teams"] == []
