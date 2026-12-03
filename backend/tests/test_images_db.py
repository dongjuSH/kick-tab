"""Image assets against the real DB (KICKTAB_DB_TESTS=1, rolled back): a chosen asset is not
overwritten, take-down hides it from responses and the route, and putting it back works."""

import hashlib
import os
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy.orm import Session

pytestmark = pytest.mark.skipif(
    os.environ.get("KICKTAB_DB_TESTS") != "1",
    reason="opt-in: KICKTAB_DB_TESTS=1 (changes rolled back)",
)

NOW = datetime(2026, 12, 1, tzinfo=UTC)


class FakeStorage:
    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}

    def upload(self, sha256: str, data: bytes, content_type: str) -> None:
        self.objects[sha256] = (data, content_type)


@pytest.fixture
def session():
    from app.db.session import get_engine

    with get_engine().connect() as connection:
        transaction = connection.begin()
        try:
            yield Session(bind=connection, join_transaction_mode="create_savepoint")
        finally:
            transaction.rollback()


def test_a_chosen_asset_is_kept_and_take_down_is_per_subject(session):
    from app.services.images import (
        image_url,
        load_active_urls,
        save_asset,
        served_asset,
        set_blocked,
    )

    storage = FakeStorage()
    subject = f"test-{uuid.uuid4().hex[:8]}"
    first, second = b"<svg>first</svg>", b"<svg>second</svg>"
    sha_first = hashlib.sha256(first).hexdigest()
    sha_second = hashlib.sha256(second).hexdigest()

    saved = save_asset(session, storage, kind="crest", subject=subject, source_url="https://x/1",
                       data=first, content_type="image/svg+xml; charset=utf-8", now=NOW)
    assert saved.stored and saved.sha256 == sha_first and sha_first in storage.objects
    # A later run does not overwrite the chosen asset unless asked to.
    kept = save_asset(session, storage, kind="crest", subject=subject, source_url="https://x/2",
                      data=second, content_type="image/svg+xml", now=NOW)
    assert not kept.stored and kept.sha256 == sha_first and sha_second not in storage.objects
    assert load_active_urls(session)[("crest", subject)] == image_url(sha_first)
    assert served_asset(session, sha_first).content_type == "image/svg+xml"

    # Take-down: no URL in responses, the route refuses the file, and nothing replaces it.
    assert set_blocked(session, "crest", subject, "구단 요청", now=NOW)
    assert ("crest", subject) not in load_active_urls(session)
    assert served_asset(session, sha_first) is None
    blocked = save_asset(session, storage, kind="crest", subject=subject, source_url="https://x/3",
                         data=second, content_type="image/svg+xml", replace=True, now=NOW)
    assert not blocked.stored and sha_second not in storage.objects

    # Put back.
    assert set_blocked(session, "crest", subject, None, now=NOW)
    assert served_asset(session, sha_first) is not None
    replaced = save_asset(session, storage, kind="crest", subject=subject,
                          source_url="https://x/4", data=second, content_type="image/svg+xml",
                          replace=True, now=NOW)
    assert replaced.stored
    assert load_active_urls(session)[("crest", subject)] == image_url(sha_second)
    assert not set_blocked(session, "crest", f"{subject}-missing", "없음")


def test_only_the_jobs_own_take_down_is_replaced(session):
    """The player photo audit withdraws a wrong photo with its own reason; a later correct
    photo may replace that take-down, never one a person made (2026-12-04)."""
    from app.services.images import load_active_urls, save_asset, set_blocked

    storage = FakeStorage()
    own, person = f"test-{uuid.uuid4().hex[:8]}", f"test-{uuid.uuid4().hex[:8]}"
    for subject in (own, person):
        save_asset(session, storage, kind="player_photo", subject=subject,
                   source_url="https://x/1", data=b"wrong", content_type="image/jpeg", now=NOW)
    set_blocked(session, "player_photo", own, "자동 점검", now=NOW)
    set_blocked(session, "player_photo", person, "본인 요청", now=NOW)
    for subject in (own, person):
        save_asset(session, storage, kind="player_photo", subject=subject,
                   source_url="https://x/2", data=b"right", content_type="image/jpeg",
                   replace=True, replace_blocked="자동 점검", now=NOW)
    urls = load_active_urls(session)
    assert urls[("player_photo", own)].endswith(hashlib.sha256(b"right").hexdigest())
    assert ("player_photo", person) not in urls


def test_a_job_withdraws_only_the_active_file_it_checked(session):
    """The audit's take-down (Codex 검토): only while the asset is still the active file it
    checked; a person's take-down keeps its reason and a replaced file is left alone."""
    from app.models.image_asset import ImageAsset
    from app.services.images import save_asset, set_blocked, withdraw_asset

    storage = FakeStorage()
    checked = hashlib.sha256(b"checked").hexdigest()
    active, person, replaced = (f"test-{uuid.uuid4().hex[:8]}" for _ in range(3))
    for subject in (active, person, replaced):
        save_asset(session, storage, kind="player_photo", subject=subject,
                   source_url="https://x/1", data=b"checked", content_type="image/jpeg", now=NOW)
    set_blocked(session, "player_photo", person, "본인 요청", now=NOW)
    save_asset(session, storage, kind="player_photo", subject=replaced, source_url="https://x/2",
               data=b"newer", content_type="image/jpeg", replace=True, now=NOW)

    assert withdraw_asset(session, "player_photo", active, checked, "자동 점검", now=NOW)
    assert not withdraw_asset(session, "player_photo", person, checked, "자동 점검", now=NOW)
    assert not withdraw_asset(session, "player_photo", replaced, checked, "자동 점검", now=NOW)
    reasons = {a.subject: (a.status, a.blocked_reason) for a in session.query(ImageAsset).filter(
        ImageAsset.subject.in_([active, person, replaced]))}
    assert reasons == {active: ("blocked", "자동 점검"), person: ("blocked", "본인 요청"),
                       replaced: ("active", None)}


def test_unsupported_or_oversized_files_are_refused(session):
    from app.services.images import MAX_BYTES, save_asset

    storage = FakeStorage()
    with pytest.raises(ValueError):
        save_asset(session, storage, kind="crest", subject="x", source_url="u",
                   data=b"<html>", content_type="text/html")
    with pytest.raises(ValueError):
        save_asset(session, storage, kind="crest", subject="x", source_url="u",
                   data=b"x" * (MAX_BYTES + 1), content_type="image/png")
    with pytest.raises(ValueError):
        save_asset(session, storage, kind="logo", subject="x", source_url="u",
                   data=b"x", content_type="image/png")
    assert storage.objects == {}


def test_provider_stand_in_crests_are_taken_down(session):
    from app.models.image_asset import ImageAsset
    from app.services.images import load_active_urls, save_asset
    from app.sync.images import (
        PLACEHOLDER_REASON,
        PROVIDER_PLACEHOLDERS,
        take_down_provider_placeholders,
    )

    subject = f"test-{uuid.uuid4().hex[:8]}"
    save_asset(session, FakeStorage(), kind="crest", subject=subject, source_url="u",
               data=b"real crest", content_type="image/png", now=NOW)
    # Point the row at a stand-in picture's hash (the bytes are not needed here).
    row = session.query(ImageAsset).filter_by(kind="crest", subject=subject).one()
    row.sha256 = min(PROVIDER_PLACEHOLDERS)
    session.flush()

    assert take_down_provider_placeholders(session, NOW) >= 1
    assert ("crest", subject) not in load_active_urls(session)
    session.refresh(row)
    assert row.status == "blocked" and row.blocked_reason == PLACEHOLDER_REASON


def test_image_credits_list_only_photos_on_screen(session):
    from fastapi.testclient import TestClient
    from sqlalchemy import text

    from app.db.session import get_db
    from app.main import app
    from app.services.images import set_blocked

    player_id = session.execute(text(
        "SELECT player_id FROM player_photos WHERE status = 'matched' ORDER BY player_id LIMIT 1"
    )).scalar()
    if player_id is None:
        pytest.skip("no matched photo collected yet")
    app.dependency_overrides[get_db] = lambda: session
    try:
        client = TestClient(app)
        before = client.get("/api/v1/image-credits").json()["meta"]["total"]
        row = client.get("/api/v1/image-credits", params={"page": 1}).json()["data"][0]
        assert {"playerName", "file", "sourcePage", "author", "license", "changes"} <= set(row)
        assert row["license"]["url"].startswith("http")

        assert set_blocked(session, "player_photo", str(player_id), "테스트", now=NOW)
        session.flush()
        assert client.get("/api/v1/image-credits").json()["meta"]["total"] == before - 1
        assert client.get("/api/v1/image-credits", params={"page": 999}).json()["data"] == []
        assert client.get("/api/v1/image-credits", params={"q": ""}).status_code == 422
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_player_search_finds_korean_and_partial_names(session):
    from fastapi.testclient import TestClient
    from sqlalchemy import text

    from app.db.session import get_db
    from app.main import app
    from app.models.player_photo import PlayerNameAlias

    row = session.execute(text(
        "SELECT f.player_id, p.name FROM player_photos f JOIN players p ON p.id = f.player_id "
        "WHERE f.status = 'matched' ORDER BY f.player_id LIMIT 1"
    )).first()
    if row is None:
        pytest.skip("no matched photo collected yet")
    player_id, name = row
    session.execute(text("DELETE FROM player_name_aliases WHERE player_id = :p"), {"p": player_id})
    session.add_all([
        PlayerNameAlias(player_id=player_id, normalized="테스트선수김", alias="테스트 선수김",
                        is_label=True),
        PlayerNameAlias(player_id=player_id, normalized="테스트선숙", alias="테스트 선숙"),
    ])
    session.flush()
    app.dependency_overrides[get_db] = lambda: session
    try:
        client = TestClient(app)
        for words in ["선수김", "테스트 선숙", "테스트선수"]:
            found = client.get("/api/v1/image-credits/players", params={"q": words}).json()["data"]
            assert any(p["playerId"] == player_id for p in found), words
        hit = next(p for p in client.get("/api/v1/image-credits/players",
                                         params={"q": "선수김"}).json()["data"])
        assert hit == {"playerId": player_id, "name": hit["name"], "nameKo": "테스트 선수김"}
        assert client.get("/api/v1/image-credits/players", params={"q": name}).json()["data"]
        listed = client.get("/api/v1/image-credits", params={"q": "선수김"}).json()
        assert [c["playerId"] for c in listed["data"]] == [player_id]
        assert listed["data"][0]["playerNameKo"] == "테스트 선수김"
        only = client.get("/api/v1/image-credits", params={"player": player_id}).json()
        assert only["meta"]["total"] == 1
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_a_take_down_during_a_replacement_keeps_the_taken_down_file(session):
    from app.services.images import save_asset, served_asset, set_blocked

    subject = f"test-{uuid.uuid4().hex[:8]}"
    first, second = b"<svg>kept</svg>", b"<svg>new</svg>"
    storage = FakeStorage()
    save_asset(session, storage, kind="crest", subject=subject, source_url="u",
               data=first, content_type="image/svg+xml", now=NOW)

    class BlockingStorage(FakeStorage):
        """The take-down lands after save_asset's first look, while the file uploads."""

        def upload(self, sha256, data, content_type):
            set_blocked(session, "crest", subject, "구단 요청", now=NOW)
            super().upload(sha256, data, content_type)

    saved = save_asset(session, BlockingStorage(), kind="crest", subject=subject,
                       source_url="u2", data=second, content_type="image/svg+xml",
                       replace=True, now=NOW)
    assert not saved.stored and saved.sha256 == hashlib.sha256(first).hexdigest()
    assert served_asset(session, hashlib.sha256(first).hexdigest()) is None  # still down


def test_a_concurrent_first_save_is_not_overwritten(session):
    from sqlalchemy import text

    from app.services.images import save_asset

    subject = f"test-{uuid.uuid4().hex[:8]}"
    other = "a" * 64

    class RacingStorage(FakeStorage):
        """Another run keeps its asset after this one found none."""

        def upload(self, sha256, data, content_type):
            session.execute(text(
                "INSERT INTO image_assets (kind, subject, source_url, sha256, content_type,"
                " byte_size, fetched_at) VALUES ('crest', :s, 'x', :h, 'image/png', 1, now())"
            ), {"s": subject, "h": other})
            super().upload(sha256, data, content_type)

    saved = save_asset(session, RacingStorage(), kind="crest", subject=subject, source_url="u",
                       data=b"<svg>late</svg>", content_type="image/svg+xml", now=NOW)
    assert not saved.stored and saved.sha256 == other
