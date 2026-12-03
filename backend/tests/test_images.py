"""Public image assets (chat 01, image stage 1): Storage client, disk cache, asset index and
the image route. No real Storage or image server is reached (MockTransport only)."""

import hashlib
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api.routes import images as image_route
from app.config import settings
from app.db.session import get_db
from app.main import app
from app.services import images
from app.services.images import AssetIndex, ImageStorage, ImageStorageError, cached_file

PNG = b"\x89PNG\r\n\x1a\n" + b"crest" * 10
PNG_SHA = hashlib.sha256(PNG).hexdigest()


@pytest.fixture
def storage_settings(monkeypatch):
    monkeypatch.setattr(settings, "supabase_url", "https://example.supabase.co/")
    monkeypatch.setattr(settings, "supabase_storage_key", SecretStr("sb_secret_test"))
    monkeypatch.setattr(settings, "image_bucket", "kicktab-images")


def test_storage_client_sends_the_key_only_to_storage_and_names_objects_by_hash(storage_settings):
    seen: list[httpx.Request] = []

    object_path = f"/object/kicktab-images/{PNG_SHA}"

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.method == "POST" and request.url.path.endswith(object_path):
            return httpx.Response(200, json={"Key": "ok"})
        if request.method == "GET" and request.url.path.endswith(object_path):
            return httpx.Response(200, content=PNG)
        if request.url.path.endswith("/bucket/kicktab-images"):
            return httpx.Response(404, json={"error": "not found"})
        if request.method == "POST" and request.url.path.endswith("/bucket"):
            return httpx.Response(200, json={"name": "kicktab-images"})
        return httpx.Response(500)

    storage = ImageStorage(transport=httpx.MockTransport(handler))
    assert storage.ensure_bucket() is True
    storage.upload(PNG_SHA, PNG, "image/png")
    assert storage.download(PNG_SHA) == PNG
    storage.close()

    assert {r.url.host for r in seen} == {"example.supabase.co"}
    assert all(r.url.path.startswith("/storage/v1/") for r in seen)
    # A secret key goes in apikey only; it is not a JWT, so no Authorization header.
    assert all(r.headers["apikey"] == "sb_secret_test" for r in seen)
    assert all("authorization" not in r.headers for r in seen)
    bucket = next(r for r in seen if r.url.path.endswith("/bucket") and r.method == "POST")
    assert b'"public":false' in bucket.content.replace(b" ", b"")
    upload = next(r for r in seen if r.method == "POST" and PNG_SHA in r.url.path)
    assert upload.headers["content-type"] == "image/png"
    assert upload.headers["x-upsert"] == "true"


def test_legacy_service_role_jwt_also_goes_in_authorization(storage_settings, monkeypatch):
    monkeypatch.setattr(settings, "supabase_storage_key", SecretStr("eyJ.test.jwt"))
    seen: list[httpx.Request] = []
    storage = ImageStorage(
        transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200, json={}))
    )
    storage.ensure_bucket()
    assert seen[0].headers["authorization"] == "Bearer eyJ.test.jwt"


def test_storage_needs_both_settings(monkeypatch):
    monkeypatch.setattr(settings, "supabase_url", "")
    monkeypatch.setattr(settings, "supabase_storage_key", SecretStr(""))
    with pytest.raises(ImageStorageError):
        ImageStorage()


def test_storage_errors_are_reported_without_the_key(storage_settings):
    storage = ImageStorage(transport=httpx.MockTransport(lambda r: httpx.Response(403)))
    with pytest.raises(ImageStorageError) as error:
        storage.download(PNG_SHA)
    assert "sb_secret" not in str(error.value)


def test_disk_cache_fills_once_and_refuses_a_file_that_does_not_match_its_hash(tmp_path):
    calls: list[str] = []

    def fetch(sha: str) -> bytes:
        calls.append(sha)
        return PNG

    path = cached_file(PNG_SHA, fetch, tmp_path)
    assert path == tmp_path / PNG_SHA[:2] / PNG_SHA and path.read_bytes() == PNG
    assert cached_file(PNG_SHA, fetch, tmp_path) == path
    assert calls == [PNG_SHA]  # the second request is served from disk

    wrong = "0" * 64
    with pytest.raises(ImageStorageError):
        cached_file(wrong, lambda sha: PNG, tmp_path)
    assert not (tmp_path / wrong[:2] / wrong).exists()


def test_asset_index_reloads_only_after_its_ttl(monkeypatch):
    loads: list[int] = []
    clock = [100.0]
    monkeypatch.setattr(images.time, "monotonic", lambda: clock[0])

    def load():
        loads.append(1)
        return {("crest", "33"): f"/api/v1/images/{PNG_SHA}"}

    index = AssetIndex(load, ttl=60)
    assert index.url("crest", 33) == f"/api/v1/images/{PNG_SHA}"
    assert index.url("crest", "34") is None
    assert index.url("crest", None) is None
    clock[0] += 59
    index.url("crest", 33)
    assert len(loads) == 1
    clock[0] += 2
    index.url("crest", 33)
    assert len(loads) == 2
    index.reset()
    index.url("flag", "England")
    assert len(loads) == 3


@pytest.fixture
def client():
    app.dependency_overrides[get_db] = lambda: None
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.pop(get_db, None)


def test_image_route_serves_an_active_asset_with_a_year_long_cache(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "image_cache_dir", tmp_path)
    asset = SimpleNamespace(sha256=PNG_SHA, content_type="image/png")
    monkeypatch.setattr(
        image_route, "served_asset", lambda db, sha: asset if sha == PNG_SHA else None
    )
    monkeypatch.setattr(image_route, "_from_storage", lambda sha: PNG)

    response = client.get(f"/api/v1/images/{PNG_SHA}")
    assert response.status_code == 200
    assert response.content == PNG
    assert response.headers["content-type"] == "image/png"
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in response.headers["content-security-policy"]
    assert response.headers["etag"] == f'"{PNG_SHA}"'


def test_image_route_refuses_unknown_malformed_or_taken_down_files(client, monkeypatch):
    monkeypatch.setattr(image_route, "served_asset", lambda db, sha: None)
    for path in ["0" * 64, "not-a-hash", PNG_SHA]:
        response = client.get(f"/api/v1/images/{path}")
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "NOT_FOUND"


def test_image_route_reports_storage_trouble_as_503(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "image_cache_dir", tmp_path)
    asset = SimpleNamespace(sha256=PNG_SHA, content_type="image/png")
    monkeypatch.setattr(image_route, "served_asset", lambda db, sha: asset)

    def down(sha: str) -> bytes:
        raise ImageStorageError("download failed (500)")

    monkeypatch.setattr(image_route, "_from_storage", down)
    response = client.get(f"/api/v1/images/{PNG_SHA}")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"


def test_malformed_hashes_never_reach_the_database():
    class NoSession:
        def scalars(self, *_):
            raise AssertionError("queried")

    assert images.served_asset(NoSession(), "../../etc/passwd") is None
    assert images.served_asset(NoSession(), PNG_SHA.upper()) is None


def test_take_down_jobs_need_a_kind_a_subject_and_a_reason(monkeypatch):
    from app.sync import jobs  # noqa: F401  (registers every job)
    from app.sync.registry import JOBS, JobContext

    calls: list[tuple] = []

    class Session:
        def commit(self):
            calls.append(("commit",))

    def fake_set(session, kind, subject, reason, *, now):
        calls.append((kind, subject, reason))
        return subject != "missing"

    monkeypatch.setattr("app.sync.images.set_blocked", fake_set)
    run = lambda name, **params: JOBS[name].func(JobContext(session=Session(), params=params))  # noqa: E731

    assert JOBS["image_block"].schedule is None and JOBS["image_unblock"].schedule is None
    run("image_block", kind="crest", subject="33", reason="구단 요청")
    run("image_unblock", kind="crest", subject="33")
    assert calls == [("crest", "33", "구단 요청"), ("commit",), ("crest", "33", None), ("commit",)]
    for bad in [{"kind": "logo", "subject": "33", "reason": "r"},
                {"kind": "crest", "subject": "", "reason": "r"},
                {"kind": "crest", "subject": "33", "reason": " "},
                {"kind": "crest", "subject": "missing", "reason": "r"}]:
        with pytest.raises(ValueError):
            run("image_block", **bad)


def test_failed_index_reload_keeps_the_last_good_map(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(images.time, "monotonic", lambda: clock[0])
    answers = [{("crest", "33"): "/api/v1/images/a"}]

    def load():
        if not answers:
            raise RuntimeError("db down")
        return answers.pop()

    index = AssetIndex(load, ttl=60)
    assert index.url("crest", 33) == "/api/v1/images/a"
    clock[0] += 61
    assert index.url("crest", 33) == "/api/v1/images/a"


def test_responses_name_only_our_own_image_addresses(monkeypatch):
    from app.models.reference import Team
    from app.services.reference import team_ref
    from app.services.team_detail import flag_country

    kept = {("crest", "33"): f"/api/v1/images/{PNG_SHA}", ("flag", "England"): "/api/v1/images/f"}
    monkeypatch.setattr(images, "assets", AssetIndex(lambda: kept, ttl=60))
    team = Team(id=33, name_en="Manchester United", name_ko="맨유",
                logo_url="https://media.api-sports.io/football/teams/33.png")
    assert team_ref(team, lambda _: True).crest_url == f"/api/v1/images/{PNG_SHA}"
    team.id = 34
    assert team_ref(team, lambda _: True).crest_url is None  # never the provider URL
    assert images.flag_image(flag_country("england")) == "/api/v1/images/f"
    assert flag_country("Atlantis") is None
    assert images.player_image(276) is None


def test_crest_and_flag_job_copies_only_missing_files_from_the_image_server(monkeypatch):
    from app.sync import images as job

    seen: list[str] = []
    taken_down: list = []

    class Rows:
        def __init__(self, rows):
            self.rows = rows

        def __iter__(self):
            return iter(self.rows)

        def tuples(self):
            return self.rows

    class Session:
        commits = 0

        def execute(self, query):
            if str(query).startswith("UPDATE image_assets"):
                taken_down.append(query)
                return SimpleNamespace(rowcount=0)
            if "image_assets" in str(query):
                return Rows([("crest", "34")])
            return Rows([(33, "https://media.api-sports.io/football/teams/33.png"),
                         (34, "https://media.api-sports.io/football/teams/34.png"),
                         (35, "https://evil.example/35.png")])

        def commit(self):
            Session.commits += 1

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        assert request.headers["user-agent"] == "KickTab (https://kicktab.app)"
        assert "x-apisports-key" not in request.headers
        return httpx.Response(200, content=PNG, headers={"content-type": "image/png"})

    saved: list[tuple] = []
    real_client = httpx.Client
    monkeypatch.setattr(job.httpx, "Client",
                        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(job.time, "sleep", lambda _: None)
    monkeypatch.setattr(job, "ImageStorage", lambda: SimpleNamespace(
        ensure_bucket=lambda: False, close=lambda: None))
    monkeypatch.setattr(job, "save_asset", lambda session, storage, **kw: saved.append(
        (kw["kind"], kw["subject"], kw["content_type"])) or images.SavedAsset(PNG_SHA, True))

    from app.sync.registry import JobContext, JobPartialFailure

    with pytest.raises(JobPartialFailure) as failure:
        job.sync_crests_flags(JobContext(session=Session(), params={"kind": "crest"}))
    assert seen == ["https://media.api-sports.io/football/teams/33.png"]
    assert saved == [("crest", "33", "image/png")]
    assert "crest:35" in str(failure.value)  # another host is never fetched
    assert Session.commits >= 1
    assert len(taken_down) == 1  # stand-in pictures are taken down even when a file fails


def test_downloads_stop_at_the_size_limit_and_check_the_type_first():
    read: list[int] = []

    def endless():
        while True:
            read.append(1)
            yield b"x" * 65536

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/huge.png":
            return httpx.Response(200, headers={"content-type": "image/png"},
                                  content=endless())
        if request.url.path == "/page.html":
            return httpx.Response(200, headers={"content-type": "text/html"},
                                  content=endless())
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(ValueError, match="too large"):
        images.fetch_image(client, "https://img.test/huge.png")
    # Cut off just past 2 MB, never the whole (endless) answer.
    assert len(read) * 65536 <= images.MAX_BYTES + 65536
    read.clear()
    with pytest.raises(ValueError, match="unsupported image type"):
        images.fetch_image(client, "https://img.test/page.html")
    assert len(read) <= 1  # the body is not read for a wrong type
    with pytest.raises(images.ImageRefused) as refused:
        images.fetch_image(client, "https://img.test/missing.png")
    assert refused.value.status == 404
    png = httpx.Response(200, headers={"content-type": "image/png; q=1"}, content=PNG)
    ok = httpx.Client(transport=httpx.MockTransport(lambda r: png))
    assert images.fetch_image(ok, "https://img.test/ok.png") == (PNG, "image/png")


def test_storage_network_errors_become_a_safe_storage_error(storage_settings, client, monkeypatch,
                                                            tmp_path):
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    storage = ImageStorage(transport=httpx.MockTransport(timeout))
    with pytest.raises(ImageStorageError) as error:
        storage.download(PNG_SHA)
    assert "ReadTimeout" in str(error.value) and "sb_secret" not in str(error.value)
    # The route answers 503 for it, not 500.
    monkeypatch.setattr(settings, "image_cache_dir", tmp_path)
    asset = SimpleNamespace(sha256=PNG_SHA, content_type="image/png")
    monkeypatch.setattr(image_route, "served_asset", lambda db, sha: asset)
    monkeypatch.setattr(image_route, "ImageStorage",
                        lambda: ImageStorage(transport=httpx.MockTransport(timeout)))
    response = client.get(f"/api/v1/images/{PNG_SHA}")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"
