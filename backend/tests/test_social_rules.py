"""Kakao/Google sign-in without a database: the cookies, what providers must prove, the
switch, Kakao's notice and what is logged (docs/social-login-plan.md §5)."""

import logging
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import settings
from app.providers import social_login
from app.providers.social_login import SocialProviderError
from tests.social_fakes import ADMIN_KEY, APP_ID, GOOGLE_CLIENT, OTHER_KEY, Providers, configure

WEB = {"X-KickTab-Client": "web"}
BASE = "/api/v1/auth"


@pytest.fixture
def providers(monkeypatch):
    from app.api.routes import social as routes
    from app.db.session import get_db
    from app.main import app

    configure(monkeypatch)
    routes.social_move_limit.reset()
    app.dependency_overrides[get_db] = lambda: None  # no test here may reach the database
    try:
        yield Providers(monkeypatch)
    finally:
        app.dependency_overrides.pop(get_db, None)


def browser():
    from app.main import app

    return TestClient(app, follow_redirects=False)


def begin(client, provider="google", **query):
    response = client.get(f"{BASE}/{provider}/start", params=query)
    assert response.status_code == 302
    return response, parse_qs(urlsplit(response.headers["location"]).query)


def login_error(response):
    assert response.status_code == 302
    parts = urlsplit(response.headers["location"])
    assert parts.path == "/login" and not parts.netloc
    return parse_qs(parts.query)["error"][0]


@pytest.fixture
def entered(monkeypatch):
    """Stands in for the database half: records the profile and refuses it."""
    from app.services import social

    seen = []

    def enter(db, profile, return_to, now):
        seen.append((profile, return_to))
        raise social.SocialRefused("refused")

    monkeypatch.setattr(social, "enter", enter)
    return seen


# --- start -------------------------------------------------------------------------------


def test_start_sends_to_google_with_pkce_state_and_nonce(providers):
    client = browser()
    response, query = begin(client, returnTo="/matches/1?tab=reviews")
    assert response.headers["location"].startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert query["client_id"] == [GOOGLE_CLIENT]
    assert query["redirect_uri"] == ["http://localhost:3000/api/v1/auth/google/callback"]
    assert query["scope"] == ["openid email"]
    assert query["prompt"] == ["select_account"]
    assert query["code_challenge_method"] == ["S256"] and query["nonce"] and query["state"]
    assert "access_type" not in query
    cookie = response.headers["set-cookie"]
    for part in ("kt_social_tx=", "HttpOnly", "Max-Age=600", "Path=/api/v1/auth", "SameSite=lax"):
        assert part in cookie
    assert "Secure" not in cookie
    assert "no-store" in response.headers["cache-control"]


def test_start_ignores_the_host_headers_and_is_secure_outside_local(providers, monkeypatch):
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "social_redirect_base", "https://kicktab.app")
    response = browser().get(
        f"{BASE}/kakao/start", headers={"Host": "evil.test", "X-Forwarded-Host": "evil.test"}
    )
    query = parse_qs(urlsplit(response.headers["location"]).query)
    assert query["redirect_uri"] == ["https://kicktab.app/api/v1/auth/kakao/callback"]
    assert "scope" not in query and "prompt" not in query
    assert "Secure" in response.headers["set-cookie"]


def test_start_without_keys_returns_to_login(providers, monkeypatch):
    monkeypatch.setattr(settings, "kakao_client_secret", SecretStr(""))
    assert login_error(browser().get(f"{BASE}/kakao/start")) == "provider"


@pytest.mark.parametrize(
    ("value", "kept"),
    [
        ("/matches/1?tab=reviews", "/matches/1?tab=reviews"),
        (None, "/"),
        ("https://evil.test", "/"),
        ("//evil.test", "/"),
        ("/\\evil.test", "/"),
        ("/a\nb", "/"),
        ("/login?returnTo=/x", "/"),
        ("/signup/social", "/"),
        ("/.//evil.test", "/"),
        ("/a/..//evil.test", "/"),
        ("/%2E%2e//evil.test", "/"),
        ("/teams/../login", "/"),
        ("/..", "/"),
        ("/%6cogin", "/"),
        ("/%6Cogin/x", "/"),
        ("/log%69n?returnTo=/x", "/"),
        ("/signup%2Fsocial", "/"),
        ("/%2F/evil.example", "/"),
        ("/teams%2F..%2Flogin", "/"),
        ("/teams/%", "/"),
        ("/teams/%ff", "/"),
        ("/teams?q=%EB%A7%A8+%EC%8B%9C%ED%8B%B0&x=%", "/teams?q=%EB%A7%A8+%EC%8B%9C%ED%8B%B0&x=%"),
        ("/matches/1?note=/../x", "/matches/1?note=/../x"),
        ("/" + "a" * 600, "/"),
    ],
)
def test_return_to_is_an_internal_page(value, kept):
    from app.api.routes.social import safe_return_to

    assert safe_return_to(value) == kept


# --- transaction cookie --------------------------------------------------------------------


def test_callback_uses_the_transaction_once(providers, entered):
    client = browser()
    _, query = begin(client, returnTo="/teams/1")
    providers.asked_nonce = query["nonce"][0]
    params = {"code": "c", "state": query["state"][0]}
    assert login_error(client.get(f"{BASE}/google/callback", params=params)) == "refused"
    assert entered[0][1] == "/teams/1"
    again = client.get(f"{BASE}/google/callback", params=params)
    assert login_error(again) == "expired" and len(entered) == 1


@pytest.mark.parametrize("state", [None, "", "other"])
def test_a_wrong_state_is_refused_and_keeps_the_cookie(providers, entered, state):
    client = browser()
    begin(client)
    params = {"code": "c"} | ({} if state is None else {"state": state})
    response = client.get(f"{BASE}/google/callback", params=params)
    assert login_error(response) == "expired"
    assert "set-cookie" not in response.headers and "kt_social_tx" in client.cookies
    assert not entered and not providers.requests


def test_the_late_callback_of_an_older_tab_leaves_the_newer_one_working(providers, entered):
    client = browser()
    _, old = begin(client)
    _, new = begin(client)
    late = client.get(f"{BASE}/google/callback", params={"code": "c", "state": old["state"][0]})
    assert login_error(late) == "expired"
    providers.asked_nonce = new["nonce"][0]
    client.get(f"{BASE}/google/callback", params={"code": "c", "state": new["state"][0]})
    assert len(entered) == 1


def test_a_transaction_belongs_to_one_provider_and_ten_minutes(providers, entered, monkeypatch):
    from app.api.routes import social as routes

    client = browser()
    _, query = begin(client)
    params = {"code": "c", "state": query["state"][0]}
    assert login_error(client.get(f"{BASE}/kakao/callback", params=params)) == "expired"
    old = datetime.now(UTC) - timedelta(minutes=11)
    monkeypatch.setattr(routes, "utcnow", lambda: old)
    _, query = begin(client)
    params = {"code": "c", "state": query["state"][0]}
    assert login_error(client.get(f"{BASE}/google/callback", params=params)) == "expired"
    assert not entered


def test_a_forged_transaction_is_refused(providers, entered):
    import jwt

    client = browser()
    claims = {"typ": "social_tx", "provider": "google", "state": "s", "exp": 4102444800}
    forged = jwt.encode(claims, "x" * 64, algorithm="HS256")
    response = client.get(
        f"{BASE}/google/callback",
        params={"code": "c", "state": "s"},
        headers={"Cookie": f"kt_social_tx={forged}"},
    )
    assert login_error(response) == "expired" and not entered


@pytest.mark.parametrize(
    ("error", "shown"), [("access_denied", "cancelled"), ("server_error", "provider")]
)
def test_a_provider_error_goes_back_to_login_with_return_to(providers, error, shown):
    client = browser()
    _, query = begin(client, returnTo="/teams/1")
    response = client.get(
        f"{BASE}/google/callback", params={"error": error, "state": query["state"][0]}
    )
    assert login_error(response) == shown
    assert "returnTo=%2Fteams%2F1" in response.headers["location"]
    assert "kt_social_tx" not in client.cookies


# --- what the providers must prove ---------------------------------------------------------


def google(providers):
    providers.asked_nonce = "n"
    return social_login.fetch_profile("google", "code", "verifier", "n")


def test_google_exchange_sends_only_the_sign_in_itself(providers):
    profile = google(providers)
    assert (profile.provider_user_id, profile.email, profile.email_trusted) == (
        "g-1",
        "someone@gmail.com",
        True,
    )
    (token,), (keys,) = providers.sent("/token"), providers.sent("/certs")
    assert set(token[1]) == {
        "grant_type",
        "client_id",
        "client_secret",
        "redirect_uri",
        "code",
        "code_verifier",
    }
    assert keys[1] == {} and "authorization" not in keys[2]
    google(providers)
    assert len(providers.sent("/certs")) == 1  # the keys are kept for an hour


@pytest.mark.parametrize(
    "claims",
    [
        {"iss": "https://evil.test"},
        {"iss": None},
        {"aud": "another-client"},
        {"aud": [GOOGLE_CLIENT, "another-client"]},
        {"exp": 1},
        {"exp": None},
        {"azp": "another-client"},
        {"sub": None},
        {"sub": ""},
    ],
)
def test_google_id_token_claims_are_checked(providers, claims):
    providers.google |= claims
    with pytest.raises(SocialProviderError):
        google(providers)


def test_google_nonce_signature_key_and_algorithm_are_checked(providers):
    providers.nonce = "another"
    with pytest.raises(SocialProviderError):
        google(providers)
    providers.nonce = None
    providers.google_signer = OTHER_KEY
    with pytest.raises(SocialProviderError):
        google(providers)
    providers.google_header = {"kid": "unknown"}
    with pytest.raises(SocialProviderError):
        google(providers)
    providers.token_status = 400
    with pytest.raises(SocialProviderError):
        google(providers)


def test_google_accepts_both_issuers_and_its_own_azp(providers):
    providers.google |= {"iss": "accounts.google.com", "azp": GOOGLE_CLIENT}
    assert google(providers).provider_user_id == "g-1"


@pytest.mark.parametrize(
    ("claims", "trusted"),
    [
        ({"email": "Someone@Gmail.com"}, True),
        ({"email": "a@company.example", "hd": "company.example"}, True),
        ({"email": "a@naver.example"}, False),
        ({"email": "a@gmail.com", "email_verified": False}, False),
        ({"email": "a@company.example", "hd": "company.example", "email_verified": None}, False),
    ],
)
def test_google_is_trusted_only_for_mailboxes_it_runs(providers, claims, trusted):
    providers.google |= claims
    profile = google(providers)
    assert profile.email == claims["email"].lower() and profile.email_trusted is trusted


@pytest.mark.parametrize("missing", ["email", "is_email_valid", "is_email_verified"])
def test_kakao_email_needs_both_checks(providers, missing):
    assert social_login.fetch_profile("kakao", "c", "v", "n").email == "someone@kakao.example"
    providers.kakao_account = providers.kakao_account | {missing: None}
    assert social_login.fetch_profile("kakao", "c", "v", "n").email is None


@pytest.mark.parametrize(
    "answer",
    [
        (400, {"code": -2}),
        (401, {"code": -401}),
        (401, {"code": -101}),
        (500, {}),
        (200, {"id": 999}),
        (200, {}),
        httpx.ReadTimeout("slow"),
    ],
)
def test_only_an_ended_or_missing_link_counts_as_unlinked(providers, answer):
    providers.unlink_answer = providers.lookup_answer = answer
    with pytest.raises(SocialProviderError):
        social_login.kakao_unlink("4001")
    with pytest.raises(SocialProviderError):
        social_login.kakao_linked("4001")


def test_unlink_and_link_state(providers):
    providers.linked = {"4001"}
    assert social_login.kakao_linked("4001") is True
    social_login.kakao_unlink("4001")
    assert social_login.kakao_linked("4001") is False
    social_login.kakao_unlink("4001")  # -101: nothing left to end


# --- switch, CSRF, notice ------------------------------------------------------------------


def test_switched_off_everything_but_the_notice_is_404(providers, monkeypatch):
    monkeypatch.setattr(settings, "social_login_enabled", False)
    client = browser()
    assert client.get(f"{BASE}/social/options").json()["data"] == {"enabled": False}
    for path in ("kakao/start", "google/start", "kakao/callback", "social/pending"):
        assert client.get(f"{BASE}/{path}").status_code == 404, path
    body = {"signupId": "x", "nickname": "이름"}
    for path in ("social/code", "social/complete"):
        sent = client.post(f"{BASE}/{path}", json=body, headers=WEB)
        assert sent.status_code == 404, path
    assert client.post(f"{BASE}/kakao/unlinked").status_code == 401


def test_only_the_notice_path_skips_the_csrf_header(providers):
    client = browser()
    for path in ("social/code", "social/complete", "login", "kakao/unlinked/"):
        assert client.post(f"{BASE}/{path}", json={}).status_code in (307, 403), path


@pytest.fixture
def notices(monkeypatch):
    from app.api.routes import social as routes
    from app.services import social

    stored, processed = [], []
    monkeypatch.setattr(social, "store_notice", lambda db, *args: stored.append(args[:3]) or 7)
    monkeypatch.setattr(routes, "process_in_background", processed.append)
    return stored, processed


def test_notice_needs_the_admin_key_and_our_app(providers, notices):
    client = browser()
    form = {"app_id": APP_ID, "user_id": "4001", "referrer_type": "UNLINK_FROM_APPS"}
    good = {"Authorization": f"KakaoAK {ADMIN_KEY}"}
    for headers in ({}, {"Authorization": "KakaoAK wrong"}, {"Authorization": ADMIN_KEY}):
        assert client.post(f"{BASE}/kakao/unlinked", data=form, headers=headers).status_code == 401
    other = client.post(f"{BASE}/kakao/unlinked", data=form | {"app_id": "9"}, headers=good)
    assert other.status_code == 403
    assert notices == ([], [])
    accepted = client.post(f"{BASE}/kakao/unlinked", data=form, headers=good)
    assert accepted.status_code == 200
    assert notices == ([("4001", "UNLINK_FROM_APPS", APP_ID)], [7])


def test_notice_without_configuration_is_refused(providers, notices, monkeypatch):
    monkeypatch.setattr(settings, "kakao_admin_key", SecretStr(""))
    sent = browser().post(f"{BASE}/kakao/unlinked", headers={"Authorization": "KakaoAK "})
    assert sent.status_code == 401 and notices == ([], [])


def test_notice_reads_the_body_only_with_the_key_and_up_to_the_limit(providers, notices):
    client = browser()

    def body(chunks):
        for _ in range(chunks):  # sent in chunks: no Content-Length
            yield b"a" * 1024

    good = {"Authorization": f"KakaoAK {ADMIN_KEY}"}
    assert client.post(f"{BASE}/kakao/unlinked", content=body(8)).status_code == 401
    assert client.post(f"{BASE}/kakao/unlinked", content=body(8), headers=good).status_code == 413
    assert notices == ([], [])


# --- logs ----------------------------------------------------------------------------------


def test_the_access_log_keeps_no_callback_query():
    from app.core.access_log import hide_auth_queries

    hide_auth_queries()
    logger = logging.getLogger("uvicorn.access")
    assert len([f for f in logger.filters if type(f).__name__ == "_HideAuthQuery"]) == 1

    def line(path):
        args = ("127.0.0.1:1", "GET", path, "1.1", 302)
        record = logging.LogRecord(
            "uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', args, None
        )
        assert logger.filter(record)
        return record.getMessage()

    shown = line("/api/v1/auth/kakao/callback?code=SECRET&state=S")
    assert "SECRET" not in shown and "/api/v1/auth/kakao/callback HTTP" in shown
    assert "?date=2026" in line("/api/v1/fixtures?date=2026")


def test_provider_requests_put_no_secret_in_a_url(providers, caplog):
    caplog.set_level(logging.DEBUG)
    google(providers)
    social_login.fetch_profile("kakao", "the-code", "the-verifier", "n")
    social_login.kakao_unlink("4001")
    for secret in ("the-code", "the-verifier", "google-secret", "kakao-secret", ADMIN_KEY,
                   "kakao-token", "someone@"):  # fmt: skip
        assert secret not in caplog.text
