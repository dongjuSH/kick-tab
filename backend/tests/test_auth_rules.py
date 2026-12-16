"""Chat 02 rules that need no database: input rules (P-04), tokens, codes, mail, CSRF."""

import re
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api.routes.auth import login_limit
from app.config import settings
from app.main import app
from app.services import auth_security as sec
from app.services import mailer


@pytest.fixture(autouse=True)
def jwt_secret(monkeypatch):
    monkeypatch.setattr(settings, "auth_jwt_secret", SecretStr("test-secret-" + "x" * 64))


@pytest.mark.parametrize(
    ("nickname", "ok"),
    [
        ("축구팬", True),
        ("Kick1", True),
        ("가나다라마바사아자차카타", True),  # 12
        ("가", False),  # 1
        ("가나다라마바사아자차카타파", False),  # 13
        ("ㄱㄴ", False),  # incomplete Hangul
        ("kick tab", False),
        ("kick_tab", False),
        ("킥탭!", False),
        ("Kick1" + chr(10), False),  # Codex N5: `$` alone accepts a trailing line break
    ],
)
def test_nickname_rule(nickname, ok):
    assert (sec.nickname_error(nickname) is None) is ok


@pytest.mark.parametrize(
    ("nickname", "blocked"),
    [
        ("관리자", True),
        ("킥탭운영자", True),
        ("Admin", True),
        ("admin7", True),
        ("KickTab공식", True),
        ("씨발", True),
        ("씨8발", True),  # digits do not hide a word
        ("병신123", True),
        ("개새끼", True),
        ("FuckYou", True),
        # No exceptions (user decision 2026-11-24): the message explains why these fail.
        ("badminton", True),
        ("시발점", True),
        ("축구팬", False),
        ("토트넘팬7", False),
        ("Sonny", False),
    ],
)
def test_blocked_nicknames(nickname, blocked):
    """User decision 2026-11-24: impersonation words and direct profanity, contained."""
    assert (sec.nickname_error(nickname) == sec.NICKNAME_BLOCKED) is blocked


def test_blocked_nickname_message_says_why():
    """The field error names the reason (user decision 2026-11-24)."""
    assert sec.NICKNAME_BLOCKED == (
        "운영자 사칭이나 비속어로 볼 수 있는 단어가 포함되어 사용할 수 없는 닉네임입니다."
    )


def test_signup_screen_blocks_the_same_words():
    """The signup screen checks the same list before sending (frontend rules.ts)."""
    rules = (Path(__file__).resolve().parents[2] / "frontend/src/features/auth/rules.ts").read_text(
        encoding="utf-8"
    )
    listed = re.search(r"BLOCKED_NICKNAME_WORDS = \[(.*?)\]", rules, re.S)
    assert listed is not None
    assert tuple(re.findall(r'"([^"]+)"', listed.group(1))) == sec.BLOCKED_NICKNAME_WORDS


@pytest.mark.parametrize(
    ("password", "ok"),
    [
        ("abcd1234", True),
        ("a1" * 32, True),  # 64
        ("abc123", False),  # 6
        ("a1" * 32 + "x", False),  # 65
        ("abcdefgh", False),  # no digit
        ("12345678", False),  # no letter
        ("비밀번호12345", False),  # no Latin letter
    ],
)
def test_password_rule(password, ok):
    assert (sec.password_error(password) is None) is ok


def test_email_rule_and_normalisation():
    assert sec.email_error(" You@Example.com ") is None
    assert sec.normalize_email(" You@Example.com ") == "you@example.com"
    for bad in ["", "you", "you@", "you@example", "a b@example.com"]:
        assert sec.email_error(bad) is not None


def test_password_hash_is_argon2id_and_verifies():
    hashed = sec.hash_password("abcd1234")
    assert hashed.startswith("$argon2id$")
    assert "abcd1234" not in hashed
    assert sec.verify_password(hashed, "abcd1234")
    assert not sec.verify_password(hashed, "abcd12345")
    assert not sec.verify_password(None, "abcd1234")
    assert not sec.verify_password_or_dummy(None, "abcd1234")


def test_access_token_expires_after_15_minutes():
    user_id = uuid.uuid4()
    issued = datetime.now(UTC)
    claims = sec.decode_access_token(sec.encode_access_token(user_id, 3, issued))
    assert claims.user_id == user_id and claims.version == 3
    old = sec.encode_access_token(user_id, 0, issued - timedelta(minutes=16))
    with pytest.raises(sec.AccessTokenExpired):
        sec.decode_access_token(old)
    with pytest.raises(sec.AccessTokenInvalid):
        sec.decode_access_token(old[:-2] + "xx")


def test_tokens_and_codes_are_stored_as_hashes():
    token = sec.new_token()
    assert len(token) >= 43 and sec.token_hash(token) != token
    code = sec.new_code()
    assert len(code) == 6 and code.isdigit()
    stored = sec.code_hash("a@b.co", "signup", code)
    assert code not in stored
    assert sec.codes_match(stored, "a@b.co", "signup", code)
    # The same code for the other purpose or address does not match.
    assert not sec.codes_match(stored, "a@b.co", "password_reset", code)
    assert not sec.codes_match(stored, "c@b.co", "signup", code)


def test_smtp_sender_uses_settings(monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_username", "resend")
    monkeypatch.setattr(settings, "smtp_password", SecretStr(" re_test_key \n"))
    monkeypatch.setattr(settings, "email_from", "no-reply@example.com")
    sender = mailer.get_email_sender()
    assert isinstance(sender, mailer.SmtpSender)
    assert sender.password == "re_test_key"  # pasted surrounding whitespace only
    assert sender.port == 587 and sender.sender == "no-reply@example.com"
    message = mailer.code_message(sender.sender, "to@example.com", "signup", "123456")
    assert message["From"] == "KickTab <no-reply@example.com>"


def test_mail_quota_stays_under_provider_quota():
    from app.api.routes import auth as auth_routes
    from app.services.mail_quota import admin_mail_quota

    windows = {limit.window_seconds: limit.max_requests for limit in auth_routes.mail_quota._limits}
    reserve = {limit.window_seconds: limit.max_requests for limit in admin_mail_quota._limits}
    # A few mails are set aside for the operator's own code (2026-12-15).
    assert windows[24 * 60 * 60] + reserve[24 * 60 * 60] == settings.email_daily_limit < 100
    assert windows[60 * 60] + reserve[60 * 60] == settings.email_hourly_limit
    # Requests are limited per client only; the service-wide cap counts sent mails.
    assert auth_routes.code_send_limit.global_limiter is None


def test_ipv6_clients_are_limited_per_64_network():
    from app.core.rate_limit import rate_key

    same_line = rate_key("2001:db8:1:2:aaaa::1")
    assert same_line == rate_key("2001:db8:1:2:ffff::9") == "2001:db8:1:2::/64"
    assert rate_key("2001:db8:1:3::1") != rate_key("2001:db8:1:2::1")
    assert rate_key("::ffff:203.0.113.7") == "203.0.113.7"
    assert rate_key("203.0.113.7") == "203.0.113.7"
    assert rate_key("unknown") == "unknown"


def _siteverify(answer, seen=None, status=200):
    import httpx

    def handler(request):
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, json=answer)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_turnstile_token_is_checked_with_siteverify(monkeypatch):
    from urllib.parse import parse_qs

    from app.api.errors import ApiError
    from app.services.turnstile import SITEVERIFY_URL, verify_human

    monkeypatch.setattr(settings, "turnstile_secret_key", SecretStr("secret-x"))
    seen = []
    ok = _siteverify({"success": True, "action": "code_signup"}, seen)
    verify_human("token-a", "203.0.113.7", "code_signup", client=ok)
    assert str(seen[0].url) == SITEVERIFY_URL
    form = parse_qs(seen[0].content.decode())
    assert form == {"secret": ["secret-x"], "response": ["token-a"], "remoteip": ["203.0.113.7"]}

    for token, answer in (
        (None, {"success": True}),  # no token at all
        ("t", {"success": False, "error-codes": ["timeout-or-duplicate"]}),
        ("t", {"success": True, "action": "code_password_reset"}),  # token from another form
    ):
        with pytest.raises(ApiError) as failed:
            verify_human(token, "203.0.113.7", "code_signup", client=_siteverify(answer))
        assert failed.value.status_code == 400 and failed.value.code == "HUMAN_CHECK_FAILED"


def test_turnstile_provider_trouble_is_503_not_the_visitors_fault(monkeypatch):
    """Codex 10 N3: provider errors and odd answers are 503; only token problems are 400."""
    from app.api.errors import ApiError
    from app.services.turnstile import verify_human

    monkeypatch.setattr(settings, "turnstile_secret_key", SecretStr("secret-x"))
    for answer, status in (
        ({"success": False, "error-codes": ["internal-error"]}, 200),
        ({"success": False, "error-codes": ["invalid-input-secret"]}, 200),
        ({"success": False, "error-codes": ["timeout-or-duplicate"]}, 503),
        ([], 200),
        ({}, 200),
        ({"success": "true"}, 200),
        ({"success": False}, 200),
    ):
        with pytest.raises(ApiError) as failed:
            verify = _siteverify(answer, status=status)
            verify_human("t", "203.0.113.7", "code_signup", client=verify)
        assert failed.value.status_code == 503, answer


def test_turnstile_action_is_required_in_production(monkeypatch):
    from app.api.errors import ApiError
    from app.services.turnstile import verify_human

    monkeypatch.setattr(settings, "turnstile_secret_key", SecretStr("secret-x"))
    no_action = {"success": True}  # what Cloudflare's test secrets answer
    verify_human("t", "203.0.113.7", "code_signup", client=_siteverify(no_action))
    monkeypatch.setattr(settings, "app_env", "production")
    with pytest.raises(ApiError) as failed:
        verify_human("t", "203.0.113.7", "code_signup", client=_siteverify(no_action))
    assert failed.value.code == "HUMAN_CHECK_FAILED"
    verify_human(
        "t",
        "203.0.113.7",
        "code_signup",
        client=_siteverify({"success": True, "action": "code_signup"}),
    )


def test_turnstile_without_secret_is_off_locally_and_refuses_elsewhere(monkeypatch):
    from app.api.errors import ApiError
    from app.services.turnstile import verify_human

    monkeypatch.setattr(settings, "turnstile_secret_key", SecretStr(""))
    monkeypatch.setattr(settings, "app_env", "local")
    verify_human(None, "203.0.113.7", "code_signup")  # skipped
    monkeypatch.setattr(settings, "app_env", "production")
    with pytest.raises(ApiError) as refused:
        verify_human("t", "203.0.113.7", "code_signup")
    assert refused.value.status_code == 503


def test_without_smtp_nothing_is_sent_or_logged(monkeypatch, caplog):
    """No console sender in any environment (Codex N6): the request fails instead."""
    monkeypatch.setattr(settings, "smtp_host", "")
    sender = mailer.get_email_sender()
    with pytest.raises(mailer.EmailSendError):
        sender.send_code("to@example.com", "signup", "123456")
    assert "123456" not in caplog.text


def test_code_mail_says_code_and_validity():
    message = mailer.code_message("from@example.com", "to@example.com", "signup", "123456")
    assert message["Subject"] == "[KickTab] 회원가입 인증번호"
    body = message.get_body(("plain",)).get_content()
    assert "123456" in body and "10분" in body
    page = message.get_body(("html",)).get_content()
    assert "123456" in page and "10분" in page and "logo-mail.png" in page
    assert "회원가입 인증번호" in page


def test_cookies_are_secure_outside_local(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "local")
    assert settings.secure_cookies is False
    monkeypatch.setattr(settings, "app_env", "production")
    assert settings.secure_cookies is True


@pytest.fixture
def client():
    login_limit.reset()
    # Not used as a context manager: the lifespan (scheduler) must not start in tests.
    yield TestClient(app)
    login_limit.reset()


def test_auth_changes_require_csrf_header_and_allowed_origin(client):
    body = {"email": "a@b.co", "password": "abcd1234"}
    missing = client.post("/api/v1/auth/login", json=body)
    assert missing.status_code == 403 and missing.json()["error"]["details"]["reason"] == "csrf"
    foreign = client.post(
        "/api/v1/auth/login",
        json=body,
        headers={"X-KickTab-Client": "web", "Origin": "https://evil.example"},
    )
    assert foreign.status_code == 403
    assert foreign.json()["error"]["details"]["reason"] == "origin"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/api/v1/me/favorites"),
        ("post", "/api/v1/me/favorites"),
        ("delete", "/api/v1/me/favorites/50"),
        ("get", "/api/v1/me/reviews"),
        ("patch", "/api/v1/me/password"),
        ("delete", "/api/v1/me"),
        ("post", "/api/v1/fixtures/1/reviews"),
        ("patch", "/api/v1/reviews/1"),
        ("delete", "/api/v1/reviews/1"),
        ("put", "/api/v1/reviews/1/reaction"),
    ],
)
def test_member_routes_refuse_guests(client, method, path):
    kwargs = {"headers": {"X-KickTab-Client": "web"}}
    if method in ("post", "patch", "put"):
        kwargs["json"] = {
            "teamId": 50,
            "body": "좋은 경기",
            "value": 1,
            "currentPassword": "a",
            "newPassword": "b",
            "newPasswordConfirm": "b",
        }
    response = getattr(client, method)(path, **kwargs)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "AUTH_REQUIRED"


def test_session_check_answers_guests_without_an_error(client):
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 200 and response.json()["data"] is None


def test_expired_access_cookie_asks_for_refresh(client):
    old = sec.encode_access_token(uuid.uuid4(), 0, datetime.now(UTC) - timedelta(hours=1))
    client.cookies.set("kt_access", old)
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 401 and response.json()["error"]["code"] == "AUTH_EXPIRED"


def test_refresh_without_cookie_clears_cookies(client):
    response = client.post("/api/v1/auth/refresh", headers={"X-KickTab-Client": "web"})
    assert response.status_code == 401
    cookies = response.headers.get_list("set-cookie")
    assert any(c.startswith("kt_access=") for c in cookies)
    assert any(c.startswith("kt_refresh=") and "Path=/api/v1/auth" in c for c in cookies)


def test_feedback_service_ceiling_is_shared_by_members_and_guests():
    """Codex N3: guests and members count against one 20-per-minute service counter."""
    from starlette.requests import Request

    from app.api.routes import feedback as routes

    routes.feedback_rate_limit.reset()
    routes.feedback_member_limit.reset()

    def request(ip: str, cookie: str = "") -> Request:
        headers = [(b"cookie", cookie.encode())] if cookie else []
        return Request(
            {"type": "http", "method": "POST", "path": "/", "headers": headers, "client": (ip, 1)}
        )

    allowed = 0
    for i in range(10):
        routes.feedback_rate_limit(request(f"10.0.0.{i}"))
        allowed += 1
    for _ in range(10):
        token = sec.encode_access_token(uuid.uuid4(), 0)
        routes.feedback_member_limit(request("10.0.1.1", f"kt_access={token}"))
        allowed += 1
    from app.api.errors import ApiError

    with pytest.raises(ApiError) as refused:
        routes.feedback_member_limit(
            request("10.0.1.2", f"kt_access={sec.encode_access_token(uuid.uuid4(), 0)}")
        )
    assert allowed == 20 and refused.value.status_code == 429
    with pytest.raises(ApiError):
        routes.feedback_rate_limit(request("10.0.2.1"))
    routes.feedback_rate_limit.reset()
    routes.feedback_member_limit.reset()


def test_member_and_guest_feedback_limits_share_one_lock():
    """Codex R2: the shared counter is checked and recorded under one lock for both."""
    from app.api.routes import feedback as routes

    assert routes.feedback_rate_limit._lock is routes.feedback_member_limit._lock
    assert routes.feedback_rate_limit.global_limiter is routes.feedback_member_limit.global_limiter


def test_close_account_command_needs_confirm(capsys):
    from app.moderation import main

    assert main(["close-account", "someone@example.com"]) == 2
    assert "--confirm" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(["restrict", "someone@example.com", "--days", "3"])


def test_concurrent_code_requests_never_pass_the_mail_quota(monkeypatch):
    """Codex 10 N1: the last free slots cannot be taken twice by overlapping requests, and a
    request that ends without a mail gives its slot back."""
    import threading
    import time as real_time
    from datetime import timedelta

    from app.api.routes import auth as auth_routes
    from app.core.rate_limit import Limit, RateLimiter
    from app.db.session import get_db

    quota = RateLimiter([Limit(5, 24 * 60 * 60)])
    for _ in range(3):
        quota.record(auth_routes.MAIL_QUOTA_KEY)  # 2 slots left
    monkeypatch.setattr(auth_routes, "mail_quota", quota)
    auth_routes.code_email_limiter.reset()

    def slow_send(db, email, purpose, sender, now):
        real_time.sleep(0.05)  # every request is inside the send at the same time
        if email.startswith("taken"):
            raise auth_routes.ApiError(409, "EMAIL_TAKEN", "taken")
        return now + timedelta(minutes=10)

    monkeypatch.setattr(auth_routes.accounts, "request_code", slow_send)
    app.dependency_overrides[get_db] = lambda: None
    app.dependency_overrides[auth_routes.code_send_limit] = lambda: None
    statuses: list[int] = []
    try:
        client = TestClient(app)
        headers = {"X-KickTab-Client": "web"}

        def call(address):
            body = {"email": address, "purpose": "signup"}
            response = client.post("/api/v1/auth/email-codes", json=body, headers=headers)
            statuses.append(response.status_code)

        call("taken@example.com")  # ends without a mail: slot returned
        assert statuses == [409]
        threads = [threading.Thread(target=call, args=(f"user{i}@example.com",)) for i in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    finally:
        app.dependency_overrides.clear()
        auth_routes.code_email_limiter.reset()
    assert statuses.count(200) == 2
    assert statuses.count(429) == 18
    assert quota.check(auth_routes.MAIL_QUOTA_KEY) is not None  # exactly full (5 of 5)


def test_mail_accepted_before_a_db_failure_keeps_its_quota_slot(monkeypatch):
    """Codex 10 N8: request_code commits after the mail server accepted the message. If that
    commit fails the mail is already out, so its slot must stay used; a failure before the
    mail server accepted anything still gives the slot back."""
    from app.api.routes import auth as auth_routes
    from app.core.rate_limit import Limit, RateLimiter
    from app.db.session import get_db
    from app.services.mailer import get_email_sender

    quota = RateLimiter([Limit(1, 24 * 60 * 60)])
    monkeypatch.setattr(auth_routes, "mail_quota", quota)
    accepted: list[str] = []

    class Recorder:
        def send_code(self, to, purpose, code):
            accepted.append(to)

    def commit_fails_after_send(db, email, purpose, sender, now):
        if email.startswith("early"):
            raise RuntimeError("DB failed before the mail")
        sender.send_code(email, purpose, "123456")
        raise RuntimeError("DB commit failed after the mail")

    monkeypatch.setattr(auth_routes.accounts, "request_code", commit_fails_after_send)
    app.dependency_overrides[get_db] = lambda: None
    app.dependency_overrides[auth_routes.code_send_limit] = lambda: None
    app.dependency_overrides[get_email_sender] = Recorder
    auth_routes.code_email_limiter.reset()
    try:
        client = TestClient(app, raise_server_exceptions=False)
        headers = {"X-KickTab-Client": "web"}

        def send(address):
            body = {"email": address, "purpose": "signup"}
            return client.post("/api/v1/auth/email-codes", json=body, headers=headers)

        assert send("early@example.com").status_code == 500  # nothing sent: slot returned
        assert quota.check(auth_routes.MAIL_QUOTA_KEY) is None
        assert send("first@example.com").status_code == 500  # mail accepted, then DB failed
        second = send("second@example.com")
    finally:
        app.dependency_overrides.clear()
        auth_routes.code_email_limiter.reset()
    assert accepted == ["first@example.com"]
    assert second.status_code == 429
    assert second.json()["error"]["message"] == auth_routes.MAIL_QUOTA_FULL


@pytest.mark.parametrize(("failure", "status"), [("data", 503), ("quit", 200), ("commit", 500)])
def test_smtp_acceptance_survives_close_and_later_commit_failures(monkeypatch, failure, status):
    """Use the real SMTP sender and request_code: a failed QUIT after DATA cannot refund
    quota, including when the next DB commit also fails. Nothing connects to SMTP or DB."""
    import smtplib

    from app.api.routes import auth as routes
    from app.core.rate_limit import Limit, RateLimiter
    from app.db.session import get_db
    from app.services.mailer import get_email_sender

    accepted = []

    class Smtp:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def starttls(self, **kwargs):
            pass

        def login(self, *args):
            pass

        def send_message(self, message):
            if failure == "data":
                raise smtplib.SMTPDataError(451, b"mock DATA refusal")
            accepted.append(message["To"])
            return {}

        def __exit__(self, kind, value, traceback):
            if kind is None:
                raise smtplib.SMTPResponseException(451, b"mock QUIT failure")

    class Db:
        def scalar(self, *args, **kwargs):
            return None

        def execute(self, *args, **kwargs):
            pass

        def add(self, *args):
            pass

        def flush(self):
            pass

        def commit(self):
            if failure == "commit":
                raise RuntimeError("mock DB commit failure")

        def rollback(self):
            pass

    quota = RateLimiter([Limit(1, 86400)])
    monkeypatch.setattr(routes, "mail_quota", quota)
    monkeypatch.setattr(mailer, "_Smtp", Smtp)
    sender = mailer.SmtpSender("mock.invalid", 587, "mock", "mock", "no-reply@example.invalid")
    app.dependency_overrides[get_db] = Db
    app.dependency_overrides[get_email_sender] = lambda: sender
    app.dependency_overrides[routes.code_send_limit] = lambda: None
    routes.code_email_limiter.reset()
    try:
        client = TestClient(app, raise_server_exceptions=False)

        def send(address):
            return client.post(
                "/api/v1/auth/email-codes",
                json={"email": address, "purpose": "signup"},
                headers={"X-KickTab-Client": "web"},
            )

        assert send("first@example.invalid").status_code == status
        assert (quota.check(routes.MAIL_QUOTA_KEY) is None) == (failure == "data")
        assert send("second@example.invalid").status_code == (503 if failure == "data" else 429)
        assert accepted == ([] if failure == "data" else ["first@example.invalid"])
    finally:
        for dependency in (get_db, get_email_sender, routes.code_send_limit):
            app.dependency_overrides.pop(dependency, None)
        routes.code_email_limiter.reset()


@pytest.mark.parametrize("drips", ["greeting", "answer", "tls"])
def test_a_mail_server_that_drips_is_cut_off(drips):
    """Every byte arrives well inside the timeout of one read; only the whole limit, which
    starts before the connection, ends it."""
    import socket
    import threading
    import time

    stop = threading.Event()
    with socket.create_server(("127.0.0.1", 0)) as server:

        def drip():
            connection, _ = server.accept()
            byte = b"2"
            with connection:
                try:
                    if drips != "greeting":
                        connection.sendall(b"220 slow\r\n")
                        connection.recv(1024)
                    if drips == "tls":
                        connection.sendall(b"250-slow\r\n250 STARTTLS\r\n")
                        connection.recv(1024)
                        connection.sendall(b"220 go\r\n")
                        connection.recv(4096)
                        # A handshake record of which one byte at a time arrives.
                        connection.sendall(b"\x16\x03\x03\x40\x00")
                        byte = b"\x00"
                    while not stop.wait(0.05):
                        connection.sendall(byte)
                except OSError:
                    pass

        worker = threading.Thread(target=drip, daemon=True)
        worker.start()
        sender = mailer.SmtpSender(
            "127.0.0.1", server.getsockname()[1], "mock", "mock", "no-reply@example.invalid",
            timeout=5, total_timeout=0.5,
        )  # fmt: skip
        began = time.monotonic()
        with pytest.raises(mailer.EmailSendError) as failed:
            sender.send_raw("a@example.invalid", b"x")
        assert 0.4 < time.monotonic() - began < 2 and not failed.value.uncertain
        stop.set()
        worker.join(timeout=5)


def test_connecting_is_part_of_the_whole_limit(monkeypatch):
    """Two addresses that never answer share one deadline."""
    import socket
    import time

    waits = []

    def never(address, timeout):
        waits.append(timeout)
        time.sleep(timeout)
        raise TimeoutError

    found = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (f"192.0.2.{n}", 587)) for n in (1, 2, 3)]
    monkeypatch.setattr(mailer.socket, "getaddrinfo", lambda *a: found)
    monkeypatch.setattr(mailer.socket, "create_connection", never)
    sender = mailer.SmtpSender(
        "mock.invalid", 587, "mock", "mock", "no-reply@example.invalid",
        timeout=0.2, total_timeout=0.3,
    )  # fmt: skip
    began = time.monotonic()
    with pytest.raises(mailer.EmailSendError) as failed:
        sender.send_raw("a@example.invalid", b"x")
    assert time.monotonic() - began < 0.6 and not failed.value.uncertain
    assert waits[0] == 0.2 and waits[1] < 0.15 and sum(waits) <= 0.35  # a clock tick


@pytest.mark.parametrize("broken", ["dup", "close"])
def test_a_mail_connection_is_closed_when_its_setup_or_end_fails(monkeypatch, broken):
    closed = []

    class Socket:
        def __init__(self, name):
            self.name = name

        def settimeout(self, _):
            pass

        def dup(self):
            if broken == "dup":
                raise OSError("no handle left")
            return Socket("second")

        def close(self):
            closed.append(self.name)

    monkeypatch.setattr(mailer.socket, "getaddrinfo", lambda *a: [(0, 0, 0, "", ("h", 1))])
    monkeypatch.setattr(mailer.socket, "create_connection", lambda *a: Socket("first"))
    if broken == "dup":
        with pytest.raises(OSError):
            mailer._Smtp("h", 1, 1.0, time.monotonic() + 5)
        assert closed == ["first"]
        return
    monkeypatch.setattr(mailer.smtplib.SMTP, "getreply", lambda self: (220, b"ready"))
    smtp = mailer._Smtp("h", 1, 1.0, time.monotonic() + 5)

    def fails(self):
        raise OSError("broken")

    monkeypatch.setattr(mailer.smtplib.SMTP, "close", fails)
    with pytest.raises(OSError):
        smtp.close()
    assert closed == ["second"]
