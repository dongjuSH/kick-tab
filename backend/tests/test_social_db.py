"""Kakao/Google sign-in, sign-up, withdrawal and clean-up against the dev database (opt-in:
KICKTAB_DB_TESTS=1), rolled back like `test_auth_db.py`. The providers are fakes."""

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.social_fakes import ADMIN_KEY, APP_ID, Providers, configure
from tests.test_auth_db import (
    ALL_AGREED,
    PASSWORD,
    WEB,
    Clock,
    RecordingSender,
    code_token,
    email,
    nickname,
    signup,
)

pytestmark = pytest.mark.skipif(
    os.environ.get("KICKTAB_DB_TESTS") != "1",
    reason="opt-in: set KICKTAB_DB_TESTS=1 to run against the dev database (rolled back)",
)

BASE = "/api/v1/auth"
MINUTE, DAY = timedelta(minutes=1), timedelta(days=1)
FAILED = (500, {"code": -1})


@pytest.fixture
def kt(monkeypatch):
    from app.api.routes import auth as auth_routes
    from app.api.routes import me as me_routes
    from app.api.routes import social as routes
    from app.db.session import get_db, get_engine
    from app.main import app
    from app.services import social, withdrawal
    from app.services.mailer import get_email_sender

    configure(monkeypatch)
    for limit in (
        routes.social_move_limit,
        auth_routes.code_send_limit,
        auth_routes.code_verify_limit,
        auth_routes.login_limit,
        auth_routes.login_email_limiter,
        auth_routes.account_limit,
        auth_routes.code_email_limiter,
        auth_routes.mail_quota,
    ):
        limit.reset()
    clock = Clock()
    for module in (auth_routes, me_routes, routes):
        monkeypatch.setattr(module, "utcnow", clock)
    alerts: list[str] = []
    for module in (social, withdrawal):
        monkeypatch.setattr(module, "notify_social", lambda text, at: alerts.append(text))
    sender = RecordingSender()
    connection = get_engine().connect()
    transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    monkeypatch.setattr(
        routes, "process_in_background", lambda i: social.process_notice(session, i, clock())
    )
    app.dependency_overrides[get_db] = lambda: session
    app.dependency_overrides[get_email_sender] = lambda: sender
    try:
        yield SimpleNamespace(
            app=app, db=session, mail=sender, clock=clock, alerts=alerts,
            providers=Providers(monkeypatch),
        )  # fmt: skip
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_email_sender, None)
        session.close()
        transaction.rollback()
        connection.close()


def browser(kt):
    return TestClient(kt.app, follow_redirects=False)


def person(kt, provider, number, address=None, **extra):
    """The next sign-in at the provider is this person."""
    address = address or (
        email().replace("@example.com", "@gmail.com") if provider == "google" else email()
    )
    if provider == "google":
        kt.providers.google = {"sub": str(number), "email": address, "email_verified": True}
        kt.providers.google |= extra
    else:
        kt.providers.kakao_member = number
        kt.providers.kakao_account = {
            "email": address, "is_email_valid": True, "is_email_verified": True,
        } | extra  # fmt: skip
    return address


def go(kt, client, provider, return_to="/"):
    """Start, sign in at the provider, come back. Returns where the browser lands."""
    started = client.get(f"{BASE}/{provider}/start", params={"returnTo": return_to})
    query = parse_qs(urlsplit(started.headers["location"]).query)
    kt.providers.asked_nonce = query.get("nonce", [""])[0]
    back = client.get(
        f"{BASE}/{provider}/callback", params={"code": "c", "state": query["state"][0]}
    )
    assert back.status_code == 302, back.text
    return back.headers["location"]


def signup_id(client):
    """What the page of this browser's open sign-up was given."""
    answer = client.get(f"{BASE}/social/pending")
    return answer.json()["data"]["signupId"] if answer.status_code == 200 else "none"


def complete(client, name=None, code=None, agreements=ALL_AGREED, page=None):
    body = {
        "signupId": page or signup_id(client),
        "nickname": name or nickname(),
        "agreements": agreements,
        "code": code,
    }
    return client.post(f"{BASE}/social/complete", json=body, headers=WEB)


def join(kt, provider, number, address=None):
    address = person(kt, provider, number, address)
    client = browser(kt)
    assert go(kt, client, provider) == "/signup/social"
    done = complete(client)
    assert done.status_code == 201, done.text
    return client, address


def member(kt, address):
    from app.models.user import User

    kt.db.expire_all()
    return kt.db.scalar(select(User).where(User.email == address))


def rows(kt, number):
    from app.models.social import SocialSignup

    kt.db.expire_all()
    query = select(SocialSignup).where(SocialSignup.provider_user_id == str(number))
    return kt.db.scalars(query.order_by(SocialSignup.id)).all()


def error_of(response):
    return response.json()["error"]["code"]


# --- sign-up and sign-in --------------------------------------------------------------------


@pytest.mark.parametrize("provider", ["google", "kakao"])
def test_first_sign_in_signs_up_and_the_next_one_signs_in(kt, provider):
    from app.config import settings
    from app.models.user import AuthIdentity, TermsAgreement

    address = person(kt, provider, 71_001)
    client = browser(kt)
    assert go(kt, client, provider, "/teams/1") == "/signup/social"
    assert member(kt, address) is None and "kt_access" not in client.cookies
    pending = client.get(f"{BASE}/social/pending")
    data = pending.json()["data"]
    assert (data["provider"], data["email"]) == (provider, address)
    assert data["codeRequired"] is False and data["returnTo"] == "/teams/1"
    assert "no-store" in pending.headers["cache-control"]

    done = complete(client)
    assert done.status_code == 201 and done.json()["data"]["loginMethod"] == provider
    assert client.get(f"{BASE}/me").json()["data"]["email"] == address
    user = member(kt, address)
    assert user.password_hash is None
    links = kt.db.scalars(select(AuthIdentity).where(AuthIdentity.user_id == user.id)).all()
    assert [(x.provider, x.provider_user_id) for x in links] == [(provider, "71001")]
    agreed = kt.db.scalars(select(TermsAgreement).where(TermsAgreement.user_id == user.id)).all()
    assert len(agreed) == 3 and {a.item_version for a in agreed} == {settings.terms_version}

    # The provider's address changed meanwhile: same member, our address stays (D-1).
    person(kt, provider, 71_001, email())
    other = browser(kt)
    assert go(kt, other, provider, "/matches/5?tab=reviews") == "/matches/5?tab=reviews"
    assert other.get(f"{BASE}/me").json()["data"]["email"] == address


def test_signup_needs_the_nickname_and_every_confirmation(kt):
    address = person(kt, "google", 71_002)
    client = browser(kt)
    go(kt, client, "google")
    refused = complete(client, "관리자", agreements={"termsOfService": True})
    assert refused.status_code == 422
    assert set(refused.json()["error"]["details"]["fields"]) == {
        "nickname", "agreements.privacyCollection", "agreements.age14OrOlder",
    }  # fmt: skip
    assert member(kt, address) is None
    assert complete(client).status_code == 201


@pytest.mark.parametrize("provider", ["google", "kakao"])
def test_an_address_that_has_an_account_is_refused_alike(kt, provider):
    taken = signup(browser(kt), kt.mail)[1]
    person(kt, provider, 71_003, taken, **({"hd": "x"} if provider == "google" else {}))
    client = browser(kt)
    where = go(kt, client, provider, "/teams/1")
    assert where == "/login?error=refused&returnTo=%2Fteams%2F1"
    assert "kt_access" not in client.cookies and "kt_social_signup" not in client.cookies
    assert rows(kt, 71_003) == []
    assert kt.providers.unlinked() == (["71003"] if provider == "kakao" else [])


def test_kakao_without_a_confirmed_address_is_refused_and_unlinked(kt):
    person(kt, "kakao", 71_004, is_email_verified=False)
    assert go(kt, browser(kt), "kakao") == "/login?error=no_email"
    assert kt.providers.unlinked() == ["71004"] and rows(kt, 71_004) == []


def test_a_refusal_kakao_does_not_unlink_keeps_only_the_number(kt):
    person(kt, "kakao", 71_005, is_email_valid=False)
    kt.providers.unlink_answer = FAILED
    assert go(kt, browser(kt), "kakao") == "/login?error=no_email"
    (left,) = rows(kt, 71_005)
    assert (left.email, left.key_hash, left.return_to) == (None, None, None)


def test_a_refusal_does_not_unlink_a_sign_up_still_open(kt):
    person(kt, "kakao", 71_006)
    first = browser(kt)
    go(kt, first, "kakao")
    person(kt, "kakao", 71_006, is_email_valid=False)
    assert go(kt, browser(kt), "kakao") == "/login?error=no_email"
    assert kt.providers.unlinked() == []
    assert complete(first).status_code == 201


def test_the_operator_account_is_refused(kt):
    _, address = join(kt, "google", 71_007)
    from app.models.user import User

    for admin in kt.db.scalars(select(User).where(User.is_admin)):
        admin.is_admin = False
    kt.db.flush()
    member(kt, address).is_admin = True
    kt.db.commit()
    assert go(kt, browser(kt), "google") == "/login?error=refused"


# --- the sign-up key -------------------------------------------------------------------------


def test_the_key_expires_and_works_once(kt):
    person(kt, "google", 71_010)
    client = browser(kt)
    assert error_of(client.get(f"{BASE}/social/pending")) == "SOCIAL_SIGNUP_EXPIRED"
    go(kt, client, "google")
    kt.clock.now += 15 * MINUTE
    assert client.get(f"{BASE}/social/pending").status_code == 410
    assert complete(client).status_code == 410
    kt.clock.now -= 15 * MINUTE  # a session from the future would not be valid yet
    go(kt, client, "google")
    key = client.cookies["kt_social_signup"]
    assert complete(client).status_code == 201
    again = TestClient(kt.app, cookies={"kt_social_signup": key})
    assert complete(again).status_code == 410
    # Nor after the member has left.
    assert client.delete("/api/v1/me", headers=WEB).status_code == 204
    assert complete(again).status_code == 410 and rows(kt, 71_010) == []


def test_a_form_never_finishes_the_sign_up_another_tab_started(kt):
    first = person(kt, "google", 71_013, email())
    client = browser(kt)
    go(kt, client, "google")
    page = signup_id(client)
    second = person(kt, "google", 71_014)
    go(kt, client, "google")  # the other tab, same cookies
    for late in (send(client, page), complete(client, page=page)):
        assert late.status_code == 410 and error_of(late) == "SOCIAL_SIGNUP_EXPIRED"
    assert kt.mail.sent == [] and member(kt, first) is None and member(kt, second) is None
    assert signup_id(client) != page and client.cookies["kt_social_signup"] not in page
    assert complete(client).status_code == 201 and member(kt, second) is not None


def test_a_request_that_waited_past_the_end_is_too_late(kt, monkeypatch):
    """The 15 minutes and the code's 10 are checked with the time after the locks."""
    from app.services import accounts

    address = person(kt, "google", 71_015, email())
    client = browser(kt)
    go(kt, client, "google")
    page, start = signup_id(client), kt.clock.now
    kt.clock.now = start + 4 * MINUTE
    assert send(client, page).status_code == 200
    code = kt.mail.last(address)
    real, after_the_wait = accounts._lock, {}

    def slow(db, name):
        real(db, name)
        if name.startswith("signup:"):
            kt.clock.now = after_the_wait["now"]

    monkeypatch.setattr(accounts, "_lock", slow)
    for before, moment, error in (
        (13, start + 14 * MINUTE, "VERIFICATION_EXPIRED"),
        (14, start + 15 * MINUTE, "SOCIAL_SIGNUP_EXPIRED"),
    ):
        kt.clock.now, after_the_wait["now"] = start + before * MINUTE, moment
        assert error_of(complete(client, code=code, page=page)) == error
    assert member(kt, address) is None


def test_two_open_sign_ups_of_one_person_make_one_account(kt):
    address = person(kt, "kakao", 71_011)
    first, second = browser(kt), browser(kt)
    go(kt, first, "kakao")
    go(kt, second, "kakao")
    assert complete(first).status_code == 201
    refused = complete(second)
    assert refused.status_code == 409 and error_of(refused) == "SOCIAL_REFUSED"
    assert "kt_access" not in second.cookies
    assert member(kt, address) is not None and kt.providers.unlinked() == []


def test_an_address_taken_meanwhile_ends_the_sign_up(kt):
    address = person(kt, "kakao", 71_012)
    client = browser(kt)
    go(kt, client, "kakao")
    assert signup(browser(kt), kt.mail, address)[0].status_code == 201
    assert error_of(complete(client)) == "SOCIAL_REFUSED"
    assert kt.providers.unlinked() == ["71012"] and rows(kt, 71_012) == []
    assert member(kt, address).login_method == "email"


def test_two_requests_at_once_use_the_key_once():
    """Real connections, so in a throwaway schema like the races of `test_retention_db.py`."""
    from app.api.errors import ApiError
    from app.models.social import SocialSignup
    from app.models.user import User
    from app.services import auth_security as sec
    from app.services import social
    from tests.test_retention_db import TABLES, isolated_schema

    tables = (*TABLES, "auth_identities", "terms_agreements", "social_signups")
    with isolated_schema(tables) as session_factory, pytest.MonkeyPatch.context() as patch:
        configure(patch)
        now = datetime.now(UTC)
        with session_factory() as db:
            db.add(
                SocialSignup(
                    key_hash=sec.token_hash("key"),
                    provider="google",
                    provider_user_id="1",
                    email="race@gmail.com",
                    email_trusted=True,
                    expires_at=now + MINUTE,
                )  # fmt: skip
            )
            db.commit()
        together = threading.Barrier(2)

        def run(name):
            agreements = dict.fromkeys(
                ("terms_of_service", "privacy_collection", "age_14_or_older"), True
            )
            with session_factory() as db:
                together.wait(timeout=10)
                try:
                    social.complete(db, "key", name, agreements, None, lambda: now)
                except ApiError as exc:
                    return exc.code
                return "done"

        with ThreadPoolExecutor(2) as pool:
            results = sorted(pool.map(run, ("하나둘", "셋넷")))
        assert results == ["SOCIAL_SIGNUP_EXPIRED", "done"]
        with session_factory() as db:
            assert db.scalar(select(func.count()).select_from(User)) == 1


# --- KickTab's code for addresses Google does not run ------------------------------------------


def send(client, page=None):
    body = {"signupId": page or signup_id(client)}
    return client.post(f"{BASE}/social/code", json=body, headers=WEB)


def test_another_address_needs_the_code_of_this_sign_up(kt):
    address = person(kt, "google", 71_020, email())
    client = browser(kt)
    go(kt, client, "google")
    assert client.get(f"{BASE}/social/pending").json()["data"]["codeRequired"] is True
    assert "code" in complete(client).json()["error"]["details"]["fields"]
    assert error_of(complete(client, code="123456")) == "VERIFICATION_INVALID"  # none sent

    assert send(browser(kt)).status_code == 410 and kt.mail.sent == []  # no key
    sent = send(client)
    assert sent.status_code == 200 and kt.mail.sent[-1][:2] == (address, "signup")
    code = kt.mail.last(address)
    early = send(client)
    assert early.status_code == 429 and len(kt.mail.sent) == 1

    # The code is worth nothing for an email sign-up, nor for another open sign-up.
    verify = {"email": address, "purpose": "signup", "code": code}
    elsewhere = client.post(f"{BASE}/email-codes/verify", json=verify, headers=WEB)
    assert elsewhere.status_code == 422
    other = browser(kt)
    go(kt, other, "google")
    assert error_of(complete(other, code=code)) == "VERIFICATION_INVALID"

    taken = signup(browser(kt), kt.mail)[0].json()["data"]["nickname"]
    assert error_of(complete(client, taken, code)) == "NICKNAME_TAKEN"
    assert client.get(f"{BASE}/social/pending").json()["data"]["codeRequired"] is False
    assert complete(client).status_code == 201  # the address stays confirmed
    assert member(kt, address).login_method == "google"


def test_wrong_codes_run_out_and_codes_expire(kt):
    address = person(kt, "google", 71_021, email())
    client = browser(kt)
    go(kt, client, "google")
    send(client)
    right = kt.mail.last(address)
    wrong = f"{(int(right) + 1) % 1_000_000:06d}"
    codes = [error_of(complete(client, code=wrong)) for _ in range(5)]
    assert codes == ["VERIFICATION_INVALID"] * 4 + ["VERIFICATION_LOCKED"]
    assert error_of(complete(client, code=right)) == "VERIFICATION_LOCKED"
    kt.clock.now += MINUTE
    assert send(client).status_code == 200
    kt.clock.now += 10 * MINUTE
    late = complete(client, code=kt.mail.last(address))
    assert error_of(late) == "VERIFICATION_EXPIRED"
    assert member(kt, address) is None


def test_a_trusted_address_gets_no_code_and_mails_use_the_shared_quota(kt, monkeypatch):
    from app.api.routes import auth as auth_routes
    from app.core.rate_limit import Limit, RateLimiter

    monkeypatch.setattr(auth_routes, "mail_quota", RateLimiter([Limit(1, 3600)]))
    person(kt, "google", 71_022)
    trusted = browser(kt)
    go(kt, trusted, "google")
    assert send(trusted).status_code == 409 and kt.mail.sent == []
    person(kt, "google", 71_023, email())
    client = browser(kt)
    go(kt, client, "google")
    assert send(client).status_code == 200  # the refused one gave its slot back
    kt.clock.now += MINUTE
    full = send(client)
    assert full.status_code == 429 and full.json()["error"]["message"].startswith("지금은")


# --- withdrawal ---------------------------------------------------------------------------------


def leave(client):
    return client.delete("/api/v1/me", headers=WEB)


def test_email_and_google_members_leave_at_once(kt):
    google, g_address = join(kt, "google", 71_030)
    mail = browser(kt)
    m_address = signup(mail, kt.mail)[1]
    for client, address in ((google, g_address), (mail, m_address)):
        assert leave(client).status_code == 204 and member(kt, address) is None
        assert "kt_access" not in client.cookies
    assert kt.providers.unlinked() == []


@pytest.mark.parametrize("linked", [True, False], ids=["linked", "already ended (-101)"])
def test_a_kakao_member_leaves_after_the_unlink(kt, monkeypatch, linked):
    from app.config import settings

    client, address = join(kt, "kakao", 71_031)
    if not linked:
        kt.providers.linked.clear()
    monkeypatch.setattr(settings, "social_login_enabled", False)  # leaving always works
    assert leave(client).status_code == 204
    assert member(kt, address) is None and kt.providers.unlinked() == ["71031"]
    assert rows(kt, 71_031) == [] and kt.alerts == []


@pytest.mark.parametrize(
    "answer", [(400, {"code": -2}), (401, {"code": -401}), FAILED, TimeoutError], ids=str
)
def test_a_failed_unlink_keeps_the_member_out_until_a_retry_works(kt, answer):
    import httpx

    from app.services import withdrawal

    client, address = join(kt, "kakao", 71_032)
    refresh = client.cookies["kt_refresh"]
    access = client.cookies["kt_access"]
    kt.providers.unlink_answer = httpx.ReadTimeout("slow") if answer is TimeoutError else answer
    left = leave(client)
    assert left.status_code == 202 and left.json()["data"] == {"processing": True}
    assert "kt_access" not in client.cookies
    user = member(kt, address)
    assert user.withdrawal_started_at == kt.clock.now
    assert user.withdrawal_state == {"by": "member", "failures": 1} and len(kt.alerts) == 1

    old = TestClient(kt.app, cookies={"kt_access": access, "kt_refresh": refresh})
    assert old.get(f"{BASE}/me").status_code == 401
    renewed = old.post(f"{BASE}/refresh", headers=WEB)
    assert renewed.status_code == 401 and "탈퇴 처리 중" in renewed.json()["error"]["message"]
    assert go(kt, browser(kt), "kakao") == "/login?error=withdrawing"
    body = {"email": address, "password": PASSWORD}
    assert browser(kt).post(f"{BASE}/login", json=body, headers=WEB).status_code == 401

    assert withdrawal.retry_waiting(kt.db, kt.clock.now + DAY) == (0, 1)
    assert len(kt.alerts) == 1  # the first failure only
    kt.providers.unlink_answer = None
    assert withdrawal.retry_waiting(kt.db, kt.clock.now + 2 * DAY) == (1, 0)
    assert member(kt, address) is None
    _, again = join(kt, "kakao", 71_032, address)
    assert member(kt, again) is not None


def test_a_late_retry_never_ends_the_link_of_who_joined_again(kt, monkeypatch):
    """The retry read the number, waited for the lock, and meanwhile the first account went and
    the same person joined again."""
    from app.services import withdrawal

    client, address = join(kt, "kakao", 71_035)
    old = member(kt, address).id
    kt.providers.unlink_answer = FAILED
    assert leave(client).status_code == 202
    kt.providers.unlink_answer = None
    real, waited = withdrawal.lock_social, []

    def after_the_wait(db, provider, number):
        if not waited:
            waited.append(number)
            assert withdrawal.finish(kt.db, old, kt.clock.now)
            join(kt, "kakao", 71_035, address)
        real(db, provider, number)

    monkeypatch.setattr(withdrawal, "lock_social", after_the_wait)
    assert withdrawal.finish(kt.db, old, kt.clock.now) is True
    assert kt.providers.unlinked() == ["71035", "71035"]  # the failed one and the first retry
    assert "71035" in kt.providers.linked and member(kt, address).id != old


def test_after_seven_days_the_operator_is_told_once_and_can_finish(kt, monkeypatch, capsys):
    from contextlib import nullcontext

    from app import moderation as command
    from app.services import withdrawal

    client, address = join(kt, "kakao", 71_033)
    staying = signup(browser(kt), kt.mail)[1]
    kt.providers.unlink_answer = FAILED
    leave(client)
    for days in (6, 7, 8):
        withdrawal.retry_waiting(kt.db, kt.clock.now + days * DAY)
    assert len(kt.alerts) == 2 and "7일" in kt.alerts[1]

    monkeypatch.setattr(command, "get_sessionmaker", lambda: lambda: nullcontext(kt.db))
    assert command.main(["withdrawals"]) == 0 and address in capsys.readouterr().out
    assert command.main(["finish-withdrawal", address]) == 2
    assert command.main(["finish-withdrawal", staying, "--confirm"]) == 1
    assert command.main(["finish-withdrawal", address, "--confirm"]) == 0
    assert member(kt, address) is None and member(kt, staying) is not None


def test_closing_a_kakao_account_keeps_its_checked_conditions_for_the_retry(kt):
    from app.services import moderation, withdrawal

    _, address = join(kt, "kakao", 71_034)
    now = kt.clock.now
    with pytest.raises(moderation.ModerationError):
        moderation.close_account(kt.db, address, now)
    assert member(kt, address).withdrawal_started_at is None and kt.providers.unlinked() == []
    moderation.record_closing_notice(
        kt.db, address, "illegal", "reply", "<a1b2c3@mail.example.com>", now - 8 * DAY, now,
        announces=None,
    )  # fmt: skip
    kt.providers.unlink_answer = FAILED
    assert moderation.close_account(kt.db, address, now) is False
    assert member(kt, address).withdrawal_state == {"by": "operator", "failures": 1}
    moderation.set_appeal(kt.db, address, True)  # would stop a new closing, not this one
    kt.providers.unlink_answer = None
    assert withdrawal.retry_waiting(kt.db, now + DAY) == (1, 0)
    assert member(kt, address) is None


# --- Kakao's notice ---------------------------------------------------------------------------


def notify(kt, number, reason):
    from app.models.social import KakaoUnlinkNotice

    sent = browser(kt).post(
        f"{BASE}/kakao/unlinked",
        data={"app_id": APP_ID, "user_id": str(number), "referrer_type": reason},
        headers={"Authorization": f"KakaoAK {ADMIN_KEY}"},
    )
    assert sent.status_code == 200
    kt.db.expire_all()
    return kt.db.scalars(select(KakaoUnlinkNotice).order_by(KakaoUnlinkNotice.id.desc())).first()


@pytest.mark.parametrize(
    "reason",
    ["ACCOUNT_DELETE", "FORCED_ACCOUNT_DELETE", "UNLINK_FROM_ADMIN", "UNLINK_FROM_APPS"],
)
def test_ending_the_link_at_kakao_deletes_the_member(kt, monkeypatch, reason):
    from app.config import settings

    client, address = join(kt, "kakao", 71_040)
    kt.providers.linked.clear()
    monkeypatch.setattr(settings, "social_login_enabled", False)
    assert notify(kt, 71_040, reason).result == "member_deleted"
    assert member(kt, address) is None and kt.providers.unlinked() == []
    assert client.get(f"{BASE}/me").json()["data"] is None


def test_an_old_notice_does_not_delete_who_joined_again(kt):
    _, address = join(kt, "kakao", 71_041)
    assert notify(kt, 71_041, "UNLINK_FROM_APPS").result == "still_linked"
    assert member(kt, address) is not None


def test_unknown_members_and_reasons_are_accepted_and_change_nothing(kt):
    assert notify(kt, 79_999, "ACCOUNT_DELETE").result == "nothing_found"
    _, address = join(kt, "kakao", 71_042)
    kt.providers.linked.clear()
    assert notify(kt, 71_042, "SOMETHING_NEW").result == "unknown_reason"
    assert member(kt, address) is not None


def test_an_incomplete_sign_up_notice_removes_only_earlier_sign_ups(kt):
    from app.services import social

    person(kt, "kakao", 71_043)
    go(kt, browser(kt), "kakao")
    kt.clock.now += MINUTE
    received = kt.clock.now
    notice = social.store_notice(kt.db, "71043", "INCOMPLETE_SIGN_UP", APP_ID, received)
    kt.clock.now += MINUTE
    later = browser(kt)
    go(kt, later, "kakao")
    kt.providers.linked.clear()
    assert social.process_notice(kt.db, notice, kt.clock.now)
    (left,) = rows(kt, 71_043)
    assert left.created_at > received and complete(later).status_code == 201


def test_an_incomplete_sign_up_notice_never_deletes_a_member(kt):
    _, address = join(kt, "kakao", 71_044)
    kt.providers.linked.clear()
    assert notify(kt, 71_044, "INCOMPLETE_SIGN_UP").result == "nothing_found"
    assert member(kt, address) is not None


def test_a_notice_waits_for_the_clean_up_when_kakao_cannot_be_asked(kt):
    from app.services import social

    _, address = join(kt, "kakao", 71_045)
    kt.providers.linked.clear()
    kt.providers.lookup_answer = FAILED
    assert notify(kt, 71_045, "UNLINK_FROM_APPS").processed_at is None
    assert member(kt, address) is not None
    kt.providers.lookup_answer = None
    assert social.clean_up(kt.db, kt.clock.now).notices_waiting == 0
    assert member(kt, address) is None


# --- daily clean-up ------------------------------------------------------------------------------


def test_clean_up_removes_what_is_over_and_unlinks_kakao(kt):
    from app.services import social

    for provider, number in (("google", 71_050), ("kakao", 71_051)):
        person(kt, provider, number)
        go(kt, browser(kt), provider)
    join(kt, "google", 71_052)
    social.clean_up(kt.db, kt.clock.now + 14 * MINUTE)
    assert [len(rows(kt, n)) for n in (71_050, 71_051, 71_052)] == [1, 1, 1]
    social.clean_up(kt.db, kt.clock.now + 16 * MINUTE)
    assert [len(rows(kt, n)) for n in (71_050, 71_051, 71_052)] == [0, 0, 1]
    assert kt.providers.unlinked() == ["71051"]
    social.clean_up(kt.db, kt.clock.now + DAY + MINUTE)
    assert rows(kt, 71_052) == []


def test_clean_up_never_unlinks_who_signed_up_the_second_time(kt):
    from app.services import social

    address = person(kt, "kakao", 71_053)
    go(kt, browser(kt), "kakao")
    kt.clock.now += 20 * MINUTE
    second = browser(kt)
    go(kt, second, "kakao")
    social.clean_up(kt.db, kt.clock.now)  # the second one is still open
    assert len(rows(kt, 71_053)) == 1 and kt.providers.unlinked() == []
    assert complete(second).status_code == 201
    person(kt, "kakao", 71_053, email(), is_email_valid=False)
    social.clean_up(kt.db, kt.clock.now + 20 * MINUTE)
    assert kt.providers.unlinked() == [] and member(kt, address) is not None


def test_a_failed_unlink_keeps_number_and_time_for_seven_days_at_most(kt):
    from app.services import social

    person(kt, "kakao", 71_054)
    go(kt, browser(kt), "kakao")
    kt.providers.unlink_answer = FAILED
    start = kt.clock.now
    assert social.clean_up(kt.db, start + DAY).links_waiting == 1
    (left,) = rows(kt, 71_054)
    assert (left.email, left.key_hash, left.return_to) == (None, None, None)
    assert left.created_at == start and len(kt.alerts) == 1
    assert social.clean_up(kt.db, start + 6 * DAY).links_waiting == 1 and rows(kt, 71_054)
    social.clean_up(kt.db, start + 7 * DAY + MINUTE)
    assert rows(kt, 71_054) == []


def test_notices_are_kept_for_thirty_days(kt):
    from app.models.social import KakaoUnlinkNotice
    from app.services import social

    notice_id = notify(kt, 79_998, "ACCOUNT_DELETE").id
    for days, kept in ((29, True), (31, False)):
        social.clean_up(kt.db, kt.clock.now + days * DAY)
        kt.db.expire_all()
        assert (kt.db.get(KakaoUnlinkNotice, notice_id) is not None) is kept


# --- the email ways stay as they were ---------------------------------------------------------


def test_password_reset_does_not_reach_a_social_account(kt):
    _, address = join(kt, "google", 71_060)
    body = {"email": address, "purpose": "password_reset"}
    asked = browser(kt).post(f"{BASE}/email-codes", json=body, headers=WEB)
    assert asked.status_code == 404
    taken = browser(kt).post(f"{BASE}/email-codes", json=body | {"purpose": "signup"}, headers=WEB)
    assert error_of(taken) == "EMAIL_TAKEN"


def test_email_sign_up_login_and_reset_work_with_the_switch_on(kt):
    client = browser(kt)
    address = signup(client, kt.mail)[1]
    body = {"email": address, "password": PASSWORD}
    assert browser(kt).post(f"{BASE}/login", json=body, headers=WEB).status_code == 200
    token = code_token(client, kt.mail, address, "password_reset")
    new = {"email": address, "verificationToken": token, "newPassword": "newpass123",
           "newPasswordConfirm": "newpass123"}  # fmt: skip
    assert client.post(f"{BASE}/password-reset", json=new, headers=WEB).status_code == 200
    body["password"] = "newpass123"
    assert browser(kt).post(f"{BASE}/login", json=body, headers=WEB).status_code == 200
