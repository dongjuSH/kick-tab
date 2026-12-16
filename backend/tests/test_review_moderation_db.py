"""Review moderation end to end (user decision 2026-12-15): saving, hiding, the operator's
page, counting, notices and closing. Opt-in like the other DB tests; everything runs in one
transaction that is rolled back, with its own matches and members, and no mail is sent."""

import email as email_parser
import os
import uuid
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session

pytestmark = pytest.mark.skipif(
    os.environ.get("KICKTAB_DB_TESTS") != "1",
    reason="opt-in: set KICKTAB_DB_TESTS=1 to run against a database (rolled back)",
)

WEB = {"X-KickTab-Client": "web"}
MINUTE, DAY = timedelta(minutes=1), timedelta(days=1)


class Mailbox:
    def __init__(self):
        self.codes, self.raw, self.errors = [], [], []

    def send_code(self, to, purpose, code):
        self.codes.append((to, purpose, code))

    def send_raw(self, to, message):
        self.raw.append((to, message))
        if self.errors:
            raise self.errors.pop(0)


class World:
    """One rolled-back transaction with members, matches and a movable clock."""

    def __init__(self, session, mailbox, app):
        self.db, self.mail, self.app = session, mailbox, app
        self.now = datetime.now(UTC)
        self.tag = uuid.uuid4().hex[:8]

    def member(self, name, **columns):
        from app.models.user import User

        user = User(
            email=f"kt-{name}-{self.tag}@example.com",
            nickname=f"{name}{self.tag}"[:12],
            password_hash="x",
            login_method="email",
            **columns,
        )
        self.db.add(user)
        self.db.commit()
        return user

    def match(self, number):
        from app.models.fixture import Fixture

        found = self.db.get(Fixture, 990_000_000 + number)
        if found is None:
            kickoff = datetime(2026, 12, 13, 12, tzinfo=UTC)
            found = Fixture(
                id=990_000_000 + number, competition_id=39, season=2026, kickoff_at=kickoff,
                kickoff_date_kst=date(2026, 12, 13), status="finished", finish_type="normal",
                status_short_raw="FT", home_team_id=990_001, away_team_id=990_002,
                goals_home=2, goals_away=1, synced_at=kickoff,
            )  # fmt: skip
            self.db.add(found)
            self.db.commit()
        return found.id

    def review(self, user, number, body="평가", saved=None, **columns):
        from app.models.review import Review

        saved = saved or self.now
        row = Review(
            user_id=user.id, fixture_id=self.match(number), body=body,
            created_at=saved, updated_at=saved, **columns,
        )  # fmt: skip
        self.db.add(row)
        self.db.commit()
        return row.id

    def client(self, user):
        from app.api.auth import ACCESS_COOKIE, REFRESH_COOKIE
        from app.services.accounts import start_session

        tokens = start_session(self.db, user, datetime.now(UTC))
        self.db.commit()
        client = TestClient(self.app, headers=WEB)
        client.cookies.set(ACCESS_COOKIE, tokens.access)
        client.cookies.set(REFRESH_COOKIE, tokens.refresh)
        return client

    def confirmed(self, admin):
        client = self.client(admin)
        assert client.post("/api/v1/admin/session/code").status_code == 200
        code = self.mail.codes[-1][2]
        done = client.post("/api/v1/admin/session/verify", json={"code": code})
        assert done.status_code == 200, done.text
        return client

    def remove(self, review_id, reason="abuse", at=None):
        from app.services.moderation import remove_review

        return remove_review(self.db, review_id, reason, at or self.now)

    def send(self, at=None):
        from app.core.rate_limit import Limit, RateLimiter
        from app.services.review_mail import send_due

        @contextmanager
        def sessions():
            yield self.db

        clock = at if callable(at) else lambda: at or self.now
        quota = RateLimiter([Limit(50, 3600)])
        return send_due(sessions, self.mail, clock=clock, quota=quota)

    def strikes(self, user):
        from app.models.moderation import ReviewStrike

        self.db.expire_all()
        return self.db.scalars(
            select(ReviewStrike).where(ReviewStrike.user_id == user.id).order_by(ReviewStrike.id)
        ).all()

    def violate(self, user, number, at):
        """Write, delete and have the notice accepted: one whole step."""
        done = self.remove(self.review(user, number, saved=at), at=at + MINUTE)
        assert self.send(at + 12 * MINUTE) == 1
        return done


@pytest.fixture
def world(monkeypatch):
    from app.api.routes import admin as admin_routes
    from app.config import settings
    from app.db.session import get_db, get_engine
    from app.main import app
    from app.models.reference import Competition, Team
    from app.services import mail_quota, reviews
    from app.services.mailer import get_email_sender

    monkeypatch.setattr(settings, "auth_jwt_secret", SecretStr("db-test-secret-" + "y" * 64))
    monkeypatch.setattr(settings, "review_checks_enabled", True)
    monkeypatch.setattr(settings, "review_admin_enabled", True)
    monkeypatch.setattr(settings, "review_rules_start", date(2026, 1, 1))
    for limit in (
        admin_routes.code_verify_limit, reviews.review_write_limiter, mail_quota.admin_mail_quota,
    ):  # fmt: skip
        limit.reset()
    mailbox = Mailbox()
    connection = get_engine().connect()
    transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    if session.get(Competition, 39) is None:
        session.add(
            Competition(id=39, group_key="EPL", type="league", name_en="Premier League",
                        short_name="EPL", sort_order=1)
        )  # fmt: skip
    session.add_all(
        [Team(id=990_001, name_en="Test Home", name_ko="시험 홈"),
         Team(id=990_002, name_en="Test Away", name_ko="시험 원정")]
    )  # fmt: skip
    session.commit()
    app.dependency_overrides[get_db] = lambda: session
    app.dependency_overrides[get_email_sender] = lambda: mailbox
    try:
        yield World(session, mailbox, app)
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_email_sender, None)
        session.close()
        transaction.rollback()
        connection.close()


# --- saving ------------------------------------------------------------------------------


def write(client, fixture_id, body):
    return client.post(f"/api/v1/fixtures/{fixture_id}/reviews", json={"body": body})


def public(world, fixture_id, client=None):
    client = client or TestClient(world.app)
    return client.get(f"/api/v1/fixtures/{fixture_id}/reviews").json()["data"]


def test_blocked_review_is_stored_nowhere(world):
    from app.models.moderation import ReviewModerationLog
    from app.models.review import Review

    user = world.member("a")
    client, match = world.client(user), world.match(1)
    blocked = write(client, match, "느금마")
    assert blocked.status_code == 422
    error = blocked.json()["error"]
    assert error["code"] == "REVIEW_BLOCKED" and error["details"] == {}
    assert "느금마" not in blocked.text
    for model in (Review, ReviewModerationLog):
        count = select(func.count()).select_from(model).where(model.user_id == user.id)
        assert world.db.scalar(count) == 0
    # A refused edit leaves the stored text as it was.
    kept = write(client, match, "좋은 경기").json()["data"]
    refused = client.patch(f"/api/v1/reviews/{kept['id']}", json={"body": "010-1234-5678"})
    assert refused.status_code == 422
    assert public(world, match)["items"][0]["body"] == "좋은 경기"


def test_held_review_is_only_for_its_author_until_released_or_fixed(world):
    author, other = world.member("a"), world.member("b")
    client, reader, match = world.client(author), world.client(other), world.match(1)
    created = write(client, match, "심판 병신 아니냐")
    assert created.status_code == 201
    review = created.json()["data"]
    assert review["holdReason"] and review["mine"]
    seen = public(world, match, reader)
    assert seen["items"] == [] and seen["summary"]["count"] == 0 and seen["held"] is None
    assert public(world, match)["held"] is None
    assert public(world, match, client)["held"]["id"] == review["id"]
    reaction = reader.put(f"/api/v1/reviews/{review['id']}/reaction", json={"value": 1})
    assert reaction.status_code == 404
    assert client.get("/api/v1/me/reviews").json()["data"][0]["holdReason"]
    assert write(client, match, "다시").json()["error"]["code"] == "REVIEW_EXISTS"
    # The author fixes it: public at once, no operator needed.
    fixed = client.patch(f"/api/v1/reviews/{review['id']}", json={"body": "심판 판정이 아쉽다"})
    assert fixed.json()["data"]["holdReason"] is None
    assert public(world, match)["summary"]["count"] == 1


def test_review_hidden_for_a_rights_request_stays_hidden_until_the_operator_decides(world):
    from app.services import moderation

    user = world.member("a")
    client, match = world.client(user), world.match(1)
    rid = write(client, match, "평범한 평가").json()["data"]["id"]
    assert public(world, match)["summary"] == {"count": 1, "byRequest": 0}
    moderation.hide_review(world.db, rid, world.now)
    # Everyone reads that something was done, and no more.
    hidden = public(world, match)
    assert hidden == {"summary": {"count": 0, "byRequest": 1}, "items": [], "held": None}
    changed = client.patch(f"/api/v1/reviews/{rid}", json={"body": "다른 평범한 평가"})
    assert "권리 침해" in changed.json()["data"]["holdReason"]
    assert changed.json()["data"]["holdByRequest"] is True
    assert client.get("/api/v1/me/reviews").json()["data"][0]["holdByRequest"] is True
    assert public(world, match)["summary"]["count"] == 0
    moderation.release_review(world.db, rid)
    assert public(world, match)["summary"] == {"count": 1, "byRequest": 0}
    moderation.hide_review(world.db, rid, world.now)
    world.remove(rid, "personal_data")
    assert public(world, match)["summary"] == {"count": 0, "byRequest": 1}
    moderation.overturn_removal(world.db, removal_ids(world, user)[0], world.now)
    assert public(world, match)["summary"]["byRequest"] == 0


def test_a_rights_hold_ends_by_itself_after_thirty_days(world, monkeypatch):
    from app.config import settings
    from app.models.review import Review
    from app.services import moderation
    from app.sync import review_notices

    sent = []
    monkeypatch.setattr(review_notices, "notify_moderation", lambda detail, at: sent.append(detail))
    start, kept = world.now - 30 * DAY, {"visibility": "hidden", "hold_reason": "person_insult"}
    plain, insult = world.member("a"), world.member("b")
    edited, outside = world.member("c"), world.member("d", review_terms="old")
    ids = [
        world.review(user, 1, body, saved=start - DAY)
        for user, body in (
            (plain, "평범한 평가"), (insult, "심판 병신 아니냐"),
            (edited, "평범한 평가"), (outside, "심판 병신 아니냐"),
        )
    ]  # fmt: skip
    held = world.db.get(Review, ids[1])
    held.visibility, held.hold_reason, held.held_since = *kept.values(), start - DAY
    world.db.commit()
    for rid in ids:
        moderation.hide_review(world.db, rid, start + 2 * MINUTE)
    # Edited twice while the request is looked at: the rules speak of the last text only.
    client = world.client(edited)
    for body, beside in (("심판 병신 아니냐", "person_insult"), ("다른 평범한 평가", None)):
        assert client.patch(f"/api/v1/reviews/{ids[2]}", json={"body": body}).status_code == 200
        assert world.db.get(Review, ids[2]).hold_next == beside
        assert world.db.get(Review, ids[2]).hold_reason == "rights"
    for rid in ids:
        world.db.get(Review, rid).held_since = start
    world.db.commit()
    # Over at that very moment for every reader, before the job has written it down.
    seen = public(world, world.match(1))
    assert seen["summary"] == {"count": 3, "byRequest": 0}
    other = world.client(insult)
    assert other.get("/api/v1/me/reviews").json()["data"][0]["holdByRequest"] is False
    liked = other.put(f"/api/v1/reviews/{ids[0]}/reaction", json={"value": 1})
    assert liked.status_code == 200, liked.text
    assert review_notices.end_rights(world.db, world.now - MINUTE) == 0 and not sent
    assert review_notices.end_rights(world.db, world.now) == 4
    assert "다시 공개 3건, 일반 검수로 남김 1건" in sent[0]
    world.db.expire_all()
    rows = [world.db.get(Review, rid) for rid in ids]
    assert [r.hold_reason for r in rows] == [None, "person_insult", None, None]
    assert public(world, world.match(1))["summary"] == {"count": 3, "byRequest": 0}
    assert review_notices.end_rights(world.db, world.now) == 0 and len(sent) == 1
    # With the switches off it ends too, and then nothing stays hidden.
    late = world.review(world.member("e"), 2, "평범한 평가", saved=start)
    moderation.hide_review(world.db, late, start)
    monkeypatch.setattr(settings, "review_checks_enabled", False)
    monkeypatch.setattr(settings, "review_admin_enabled", False)
    assert review_notices.end_rights(world.db, world.now) == 1
    assert public(world, world.match(2))["summary"]["count"] == 1


def test_a_new_rights_hold_is_not_ended_with_the_old_one(world, monkeypatch):
    """The job had read the id of an old hold; before its turn the operator released the review
    and hid it for another request."""
    from app.models.review import Review
    from app.services import moderation

    rid = world.review(world.member("a"), 1, "평범한 평가")
    moderation.hide_review(world.db, rid, world.now - 31 * DAY)
    lock, busy = moderation._lock_with_author, []

    def after_a_new_request(*args):
        if not busy:
            busy.append(True)
            moderation.release_review(world.db, rid)
            moderation.hide_review(world.db, rid, world.now - MINUTE)
        return lock(*args)

    monkeypatch.setattr(moderation, "_lock_with_author", after_a_new_request)
    assert moderation.end_rights_holds(world.db, world.now) == (0, 0)
    world.db.expire_all()
    assert world.db.get(Review, rid).hold_reason == "rights"
    assert public(world, world.match(1))["summary"] == {"count": 0, "byRequest": 1}


def test_both_sides_of_a_rights_request_have_to_be_told_of_each_measure(world):
    from app.services import moderation

    before = {m.id for m in moderation.rights_to_tell(world.db)}
    rid = world.review(world.member("a"), 1, "평범한 평가")

    def waiting():
        return [
            (m.id, m.action, m.untold)
            for m in moderation.rights_to_tell(world.db)
            if m.id not in before
        ]

    with pytest.raises(moderation.ModerationError, match="Nothing"):
        moderation.mark_told(world.db, rid, "author", world.now)
    both = ("requester", "author")
    moderation.hide_review(world.db, rid, world.now - 30 * DAY)
    ((hiding, action, untold),) = waiting()
    assert (action, untold) == ("hidden", both)
    moderation.mark_told(world.db, hiding, "requester", world.now)
    # The hold ends before the operator writes down that the author heard of the hiding: that
    # says nothing about the end.
    assert moderation.end_rights_holds(world.db, world.now) == (1, 0)
    moderation.mark_told(world.db, hiding, "author", world.now)
    ((end, action, untold),) = waiting()
    assert (action, untold) == ("shown again", both) and end != hiding
    with pytest.raises(moderation.ModerationError, match="Nothing"):
        moderation.mark_told(world.db, hiding, "author", world.now)
    for who in both:
        moderation.mark_told(world.db, end, who, world.now)
    assert waiting() == []
    moderation.hide_review(world.db, rid, world.now)
    world.remove(rid, "personal_data")
    assert [action for _, action, _ in waiting()] == ["hidden", "deleted"]


def test_a_reaction_never_answers_with_a_text_saved_after_it(world, monkeypatch):
    from app.models.review import Review

    author, other = world.member("a"), world.member("b")
    reader, match = world.client(other), world.match(1)
    rid = write(world.client(author), match, "좋은 경기").json()["data"]["id"]
    commit, changed = world.db.commit, []

    def and_the_author_edits():
        """Right after the reaction is stored, the author saves a text that is hidden."""
        commit()
        if not changed:
            changed.append(True)
            row = world.db.get(Review, rid)
            row.body, row.visibility = "숨긴 새 본문", "hidden"
            row.hold_reason, row.held_since = "link", world.now
            commit()

    monkeypatch.setattr(world.db, "commit", and_the_author_edits)
    answer = reader.put(f"/api/v1/reviews/{rid}/reaction", json={"value": 1})
    assert changed and answer.status_code == 200
    assert answer.json()["data"]["body"] == "좋은 경기" and answer.json()["data"]["likes"] == 1


def test_answers_to_a_signed_in_browser_are_kept_by_no_cache(world):
    client, match = world.client(world.member("a")), world.match(1)
    for path in (f"/api/v1/fixtures/{match}/reviews", "/api/v1/me/reviews", "/api/v1/auth/me"):
        assert client.get(path).headers["Cache-Control"] == "private, no-store"
    guest = TestClient(world.app).get(f"/api/v1/fixtures/{match}/reviews")
    assert "Cache-Control" not in guest.headers


def test_hold_keeps_its_first_day_and_unchanged_text_is_not_checked_again(world):
    from app.models.review import Review

    user = world.member("a")
    first = world.now - 5 * DAY
    rid = world.review(user, 1, "https://a.example.com", visibility="hidden", hold_reason="link",
                       held_since=first)  # fmt: skip
    client = world.client(user)
    still = client.patch(f"/api/v1/reviews/{rid}", json={"body": "https://b.example.com"})
    assert still.json()["data"]["holdReason"]
    world.db.expire_all()
    assert world.db.get(Review, rid).held_since == first
    # Text saved before the rules: saving it unchanged is fine.
    old = world.review(user, 2, "느금마")
    assert client.patch(f"/api/v1/reviews/{old}", json={"body": "느금마"}).status_code == 200


def test_same_long_text_on_five_matches_is_held(world):
    client = world.client(world.member("a"))
    body = "오늘 경기는 전반부터 압박이 좋았고 후반 교체도 전부 맞아떨어진 경기였다"
    holds = [write(client, world.match(n), body).json()["data"]["holdReason"] for n in range(5)]
    assert holds[:4] == [None] * 4 and holds[4]


def test_saving_is_limited_per_member_and_refused_ones_count(world):
    client, match = world.client(world.member("a")), world.match(1)
    for _ in range(10):
        assert write(client, match, "느금마").status_code == 422
    limited = write(client, match, "좋은 경기")
    assert limited.status_code == 429 and "Retry-After" in limited.headers
    assert write(world.client(world.member("b")), match, "좋은 경기").status_code == 201


@pytest.mark.parametrize("start", [None, date(2100, 1, 1)])
def test_nothing_applies_before_the_start_date(world, monkeypatch, start):
    from app.config import settings

    monkeypatch.setattr(settings, "review_rules_start", start)
    admin = world.member("adm", is_admin=True)
    client = world.client(admin)
    assert write(client, world.match(1), "느금마").status_code == 201
    assert client.get("/api/v1/admin/session").status_code == 404
    assert client.get("/api/v1/auth/me").json()["data"]["isAdmin"] is False
    removed = world.remove(world.review(world.member("a"), 1))
    assert removed.outcome.uncounted == "not_started"


# --- the operator's page -----------------------------------------------------------------


def test_admin_page_is_a_404_for_others_and_needs_the_code(world):
    admin, user = world.member("adm", is_admin=True), world.member("a")
    for client in (TestClient(world.app, headers=WEB), world.client(user)):
        assert client.get("/api/v1/admin/session").status_code == 404
        assert client.get("/api/v1/admin/reviews").status_code == 404
        assert client.post("/api/v1/admin/session/code").status_code == 404
    client = world.client(admin)
    assert client.get("/api/v1/auth/me").json()["data"]["isAdmin"] is True
    assert client.get("/api/v1/admin/session").json()["data"]["confirmedUntil"] is None
    denied = client.get("/api/v1/admin/reviews")
    assert denied.json()["error"]["code"] == "ADMIN_CONFIRMATION_REQUIRED"
    assert client.post("/api/v1/admin/session/code").status_code == 200
    to, purpose, code = world.mail.codes[-1]
    assert (to, purpose) == (admin.email, "admin")
    wrong = "000000" if code != "000000" else "111111"
    bad = client.post("/api/v1/admin/session/verify", json={"code": wrong})
    assert bad.status_code == 422
    assert client.post("/api/v1/admin/session/verify", json={"code": code}).status_code == 200
    assert client.get("/api/v1/admin/reviews").status_code == 200
    # Another login session of the same account is not confirmed, and the code is spent.
    second = world.client(admin)
    assert second.get("/api/v1/admin/reviews").status_code == 403
    assert second.post("/api/v1/admin/session/verify", json={"code": code}).status_code == 422
    # The public code route does not know the purpose.
    body = {"email": admin.email, "purpose": "admin"}
    assert client.post("/api/v1/auth/email-codes", json=body).status_code == 422


def test_admin_session_survives_refresh_and_ends_with_logout_expiry_or_revoke(world, monkeypatch):
    from app.api.auth import ACCESS_COOKIE
    from app.api.routes import admin as admin_routes
    from app.services.moderation import set_admin

    admin = world.member("adm", is_admin=True)
    client = world.confirmed(admin)
    old_access = client.cookies.get(ACCESS_COOKIE)
    assert client.post("/api/v1/auth/refresh").status_code == 200
    assert client.get("/api/v1/admin/reviews").status_code == 200
    assert client.post("/api/v1/auth/logout").status_code == 204
    stolen = TestClient(world.app, headers=WEB, cookies={ACCESS_COOKIE: old_access})
    # The access token still lives, the session does not: nothing is answered and no code sent.
    before = len(world.mail.codes)
    for method, path in (("GET", "reviews"), ("GET", "session"), ("POST", "session/code")):
        ended = stolen.request(method, f"/api/v1/admin/{path}")
        assert ended.status_code == 401 and ended.json()["error"]["code"] == "AUTH_EXPIRED"
    assert len(world.mail.codes) == before

    world.mail.codes.clear()
    later = datetime.now(UTC) + 2 * MINUTE  # past the resend wait
    monkeypatch.setattr(admin_routes, "utcnow", lambda: later)
    client = world.confirmed(admin)
    monkeypatch.setattr(admin_routes, "utcnow", lambda: later + timedelta(hours=12, minutes=1))
    assert client.get("/api/v1/admin/reviews").status_code == 403
    monkeypatch.setattr(admin_routes, "utcnow", lambda: later + MINUTE)
    assert client.get("/api/v1/admin/reviews").status_code == 200
    set_admin(world.db, admin.email, False)
    assert client.get("/api/v1/admin/reviews").status_code == 404


def test_only_one_operator_account(world):
    from app.services.moderation import ModerationError, set_admin

    first, second = world.member("one"), world.member("two")
    set_admin(world.db, first.email, True)
    with pytest.raises(ModerationError):
        set_admin(world.db, second.email, True)
    set_admin(world.db, first.email, False)
    set_admin(world.db, second.email, True)


def test_release_and_removal_act_only_on_the_text_on_screen(world):
    client = world.confirmed(world.member("adm", is_admin=True))
    author = world.member("a")
    writer = world.client(author)
    rid = write(writer, world.match(1), "심판 병신 아니냐").json()["data"]["id"]
    newer = write(world.client(world.member("b")), world.match(2), "https://x.example.com")
    listed = client.get("/api/v1/admin/reviews").json()["data"]
    assert [r["id"] for r in listed["reviews"]][-2:] == [rid, newer.json()["data"]["id"]]
    shown = next(r for r in listed["reviews"] if r["id"] == rid)
    assert shown["edited"] is False and shown["violations"] == 0
    writer.patch(f"/api/v1/reviews/{rid}", json={"body": "심판 등신 아니냐"})
    for action, body in (("release", {}), ("removal", {"reason": "abuse"})):
        stale = client.post(
            f"/api/v1/admin/reviews/{rid}/{action}", json={"version": shown["version"], **body}
        )
        assert stale.status_code == 409
    listed = client.get("/api/v1/admin/reviews").json()["data"]
    shown = next(r for r in listed["reviews"] if r["id"] == rid)
    assert shown["edited"] is True
    released = client.post(
        f"/api/v1/admin/reviews/{rid}/release", json={"version": shown["version"]}
    )
    assert released.status_code == 204
    item = public(world, world.match(1), client)["items"][0]
    preview = client.get(f"/api/v1/admin/reviews/{rid}/removal").json()["data"]
    assert preview["step"] == 1 and not preview["joined"]
    removed = client.post(
        f"/api/v1/admin/reviews/{rid}/removal",
        json={"version": item["version"], "reason": "abuse"},
    )
    assert removed.json()["data"]["step"] == 1 and preview["notice"] is None
    # The text shown after deleting is the one the mail will carry.
    text = removed.json()["data"]["notice"]
    assert "1회 · 경고" in text and "시험 홈 2 : 1 시험 원정" in text and "등신" not in text
    world.send(world.now + 11 * MINUTE)
    mailed = email_parser.message_from_bytes(world.mail.raw[-1][1]).get_payload(0)
    assert text in mailed.get_payload(decode=True).decode().replace("\r\n", "\n")
    gone = client.get(f"/api/v1/admin/reviews/{rid}/removal")
    assert gone.status_code == 404 and gone.json()["error"]["code"] == "REVIEW_GONE"
    # The author reads the match, the reason and the moment, never the text.
    notices = writer.get("/api/v1/me/review-removals")
    assert notices.json()["data"][0]["seen"] is False and "등신" not in notices.text
    ids = [notices.json()["data"][0]["id"]]
    other = world.client(world.member("c"))
    assert other.post("/api/v1/me/review-removals/seen", json={"ids": ids}).status_code == 204
    assert writer.get("/api/v1/me/review-removals").json()["data"][0]["seen"] is False
    writer.post("/api/v1/me/review-removals/seen", json={"ids": ids})
    assert writer.get("/api/v1/me/review-removals").json()["data"][0]["seen"] is True
    assert write(writer, world.match(1), "다시 씁니다").status_code == 201  # a warning only


# --- counting ----------------------------------------------------------------------------


def test_four_steps_restrict_mail_and_close(world):
    from app.models.user import User
    from app.services import moderation
    from app.services.review_mail import closing_from

    user, t = world.member("a"), world.now - 60 * DAY
    steps = []
    for number, at in enumerate((t, t + DAY, t + 9 * DAY, t + 40 * DAY)):
        done = world.violate(user, number, at)
        steps.append(done.outcome.step)
        removed_at = at + MINUTE
        world.db.refresh(user)
        until = {1: 7 * DAY, 2: 30 * DAY}.get(number)
        expected = removed_at + until if until else None
        assert done.outcome.restricted_until == expected
    assert steps == [1, 2, 3, 4] and user.review_closing
    subjects = [email_parser.message_from_bytes(raw) for _, raw in world.mail.raw]
    assert len(subjects) == 4 and {to for to, _ in world.mail.raw} == {user.email}
    for message in subjects:
        text = message.get_payload(0).get_payload(decode=True).decode()
        assert "시험 홈 2 : 1 시험 원정" in text and "욕설·비하" in text
        assert message["Resend-Idempotency-Key"] and message["Reply-To"]
    refused = write(world.client(user), world.match(9), "좋은 경기")
    assert refused.status_code == 403 and refused.json()["error"]["details"]["until"] is None
    # A fifth one adds nothing and mails nothing.
    last = t + 41 * DAY
    fifth = world.remove(world.review(user, 10, saved=last), at=last + MINUTE)
    assert fifth.outcome.uncounted == "final" and world.send(last + DAY) == 0

    with pytest.raises(moderation.ModerationError, match="delivery"):
        moderation.close_account(world.db, user.email, world.now)
    delivered = t + 40 * DAY + 13 * MINUTE

    def confirm(event, at, mail_id="4ef9a417-02e9-4d39-ad75-9611e0fcc33c"):
        return moderation.confirm_delivery(world.db, user.email, event, mail_id, at, world.now)

    for at, mail_id, why in (
        (t + 39 * DAY, None, "between"),  # before it was sent
        (world.now + DAY, None, "between"),
        (delivered, "seen it", "mail id"),
    ):
        with pytest.raises(moderation.ModerationError, match=why):
            confirm("delivered", at, *([mail_id] if mail_id else []))
    assert confirm("bounced", delivered - MINUTE) is None
    with pytest.raises(moderation.ModerationError, match="delivery"):
        moderation.close_account(world.db, user.email, world.now)
    # Neither another mail nor something from before undoes the bounce.
    for at, mail_id, why in (
        (delivered, "5ef9a417-02e9-4d39-ad75-9611e0fcc33c", "Another mail"),
        (delivered - MINUTE, None, "later"),
        (delivered - 3 * MINUTE, None, "between|later"),
    ):
        with pytest.raises(moderation.ModerationError, match=why):
            confirm("delivered", at, *([mail_id] if mail_id else []))
    assert confirm("delivered", delivered) == closing_from(delivered)
    assert confirm("delivered", delivered + DAY) == closing_from(delivered)  # the first moment
    with pytest.raises(moderation.ModerationError, match="later"):
        confirm("bounced", delivered - MINUTE)
    with pytest.raises(moderation.ModerationError, match="Seven"):
        moderation.close_account(world.db, user.email, closing_from(delivered) - MINUTE)
    moderation.set_appeal(world.db, user.email, True)
    with pytest.raises(moderation.ModerationError, match="explanation"):
        moderation.close_account(world.db, user.email, closing_from(delivered))
    moderation.set_appeal(world.db, user.email, False)
    user_id = user.id
    moderation.close_account(world.db, user.email, closing_from(delivered))
    assert world.db.get(User, user_id) is None


def test_a_serious_violation_waits_for_the_same_seven_days_and_explanation(world):
    from app.models.user import User
    from app.services import moderation
    from app.services.review_mail import closing_from

    user, arrived = world.member("a"), world.now - 10 * DAY
    email, user_id = user.email, user.id
    with pytest.raises(moderation.ModerationError, match="no closing notice"):
        moderation.close_account(world.db, email, world.now)

    def record(mail_ref="<CAabc123@mail.gmail.com>", at=arrived):
        return moderation.record_closing_notice(
            world.db, email, "illegal", "reply", mail_ref, at, world.now, announces=None
        )

    for bad in ({"mail_ref": "met in person"}, {"at": world.now + DAY}):
        with pytest.raises(moderation.ModerationError):
            record(**bad)
    assert record() == closing_from(arrived)
    world.db.refresh(user)
    assert user.review_closing  # no reviews from the notice on
    moderation.cancel_closing_notice(world.db, email)
    world.db.refresh(user)
    assert not user.review_closing
    # The mail of a cancelled notice does not count again (Codex N36).
    with pytest.raises(moderation.ModerationError, match="already written down"):
        record()
    with pytest.raises(moderation.ModerationError, match="already written down"):
        record(mail_ref="CAABC123@mail.gmail.com")
    record(mail_ref="<CAsecond@mail.test>")
    with pytest.raises(moderation.ModerationError, match="Seven"):
        moderation.close_account(world.db, email, closing_from(arrived) - MINUTE)
    moderation.set_appeal(world.db, email, True)
    with pytest.raises(moderation.ModerationError, match="explanation"):
        moderation.close_account(world.db, email, world.now)
    moderation.set_appeal(world.db, email, False)
    moderation.close_account(world.db, email, world.now)
    assert world.db.get(User, user_id) is None


def test_closing_day_is_seven_whole_days_after_the_day_it_arrived():
    from app.services.review_mail import closing_from

    # 2027-01-20 23:59 and 00:00 KST both close from 2027-01-28 00:00 KST.
    expected = datetime(2027, 1, 27, 15, tzinfo=UTC)
    assert closing_from(datetime(2027, 1, 20, 14, 59, tzinfo=UTC)) == expected
    assert closing_from(datetime(2027, 1, 19, 15, 0, tzinfo=UTC)) == expected


def test_removals_within_ten_minutes_are_one_step_and_one_mail(world):
    user, t = world.member("a"), world.now - DAY
    ids = [world.review(user, n, saved=t - DAY) for n in range(4)]
    assert world.remove(ids[0], at=t).outcome.step == 1
    second = world.remove(ids[1], "spam", at=t + 9 * MINUTE).outcome
    assert second.step == 1 and second.joined
    late = world.remove(ids[2], at=t + 10 * MINUTE).outcome
    assert late.uncounted == "notice_pending"
    assert world.send(t + 9 * MINUTE) == 0 and world.send(t + 10 * MINUTE) == 1
    assert len(world.mail.raw) == 1 and len(world.strikes(user)) == 1
    body = email_parser.message_from_bytes(world.mail.raw[0][1])
    text = body.get_payload(0).get_payload(decode=True).decode()
    assert text.count("경기: ") == 2
    # Written before that notice was accepted: deleted, but not a second step.
    assert world.remove(ids[3], at=t + DAY).outcome.uncounted == "before_notice"


def test_texts_before_the_start_and_the_operators_own_do_not_count(world, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "review_rules_start", (world.now - DAY).date())
    old = world.review(world.member("a"), 1, saved=world.now - 5 * DAY)
    assert world.remove(old).outcome.uncounted == "before_start"
    own = world.review(world.member("adm", is_admin=True), 1)
    assert world.remove(own).outcome.uncounted == "own"
    assert world.send(world.now + DAY) == 0


def test_manual_restriction_is_not_shortened(world):
    from app.services.moderation import restrict_reviews

    user = world.member("a")
    until = restrict_reviews(world.db, user.email, 30, world.now)
    world.remove(world.review(user, 1))
    world.db.refresh(user)
    assert user.review_restricted_until == until


def test_appeal_and_lift_touch_only_their_own_restriction(world):
    from app.services import moderation

    user, t = world.member("a"), world.now - 10 * DAY
    world.violate(user, 1, t)
    world.violate(user, 2, t + 9 * DAY)  # seven days
    counted = t + 9 * DAY + MINUTE + 7 * DAY
    by_hand = moderation.restrict_reviews(world.db, user.email, 30, world.now)
    moderation.overturn_removal(world.db, removal_ids(world, user)[0], world.now)
    world.db.refresh(user)
    assert user.review_restricted_until == by_hand  # one warning left, the other one stays
    with pytest.raises(moderation.ModerationError, match="7, 30"):
        moderation.restrict_reviews(world.db, user.email, 3, world.now)

    other = world.member("b")
    world.violate(other, 1, t)
    world.violate(other, 2, t + 9 * DAY)
    moderation.restrict_reviews(world.db, other.email, 30, world.now)
    assert moderation.lift_restriction(world.db, other.email) == counted
    with pytest.raises(moderation.ModerationError, match="by hand"):
        moderation.lift_restriction(world.db, other.email)


@pytest.mark.parametrize("state", ["old", "refused"])
def test_members_outside_the_changed_terms(world, monkeypatch, state):
    from app.config import settings
    from app.services.moderation import set_review_terms

    user = world.member("a")
    client = world.client(user)
    mine = world.review(user, 1)
    set_review_terms(world.db, user.email, state, world.now)
    written = write(client, world.match(2), "느금마")
    refused = state == "refused"
    assert client.get("/api/v1/auth/me").json()["data"]["reviewTermsRefused"] is refused
    if refused:
        assert written.status_code == 403 and "동의하지 않아" in written.text
        edit = client.patch(f"/api/v1/reviews/{mine}", json={"body": "고침"})
        assert edit.status_code == 403
        # Before the terms are in force nothing is refused yet.
        monkeypatch.setattr(settings, "review_rules_start", date(2100, 1, 1))
        assert client.get("/api/v1/auth/me").json()["data"]["reviewTermsRefused"] is False
        assert write(client, world.match(3), "좋은 경기").status_code == 201
        monkeypatch.setattr(settings, "review_rules_start", date(2026, 1, 1))
    else:
        assert written.status_code == 201  # as before the change: no check
    assert world.remove(world.review(user, 4)).outcome.uncounted == "terms"
    assert client.delete(f"/api/v1/reviews/{mine}").status_code == 204
    assert world.send(world.now + DAY) == 0


def test_terms_that_turn_out_not_to_apply_end_what_was_done_under_them(world):
    """The notice of the change came back, which the operator sees after two violations."""
    from app.models.review import Review
    from app.services import moderation

    user, t = world.member("a"), world.now - 3 * DAY
    world.violate(user, 1, t)
    world.remove(world.review(user, 2, saved=t + DAY), at=world.now)
    hidden = {"visibility": "hidden", "hold_reason": "link", "held_since": world.now}
    by_rule = world.review(user, 3, "example.com 참고", **hidden)
    asked = world.review(user, 4, "example.com 참고", **hidden)
    moderation.hide_review(world.db, asked, world.now)
    assert world.db.get(Review, asked).hold_next == "link"
    world.db.refresh(user)
    assert user.review_restricted_until is not None
    assert moderation.set_review_terms(world.db, user.email, "old", world.now) == (2, 1)
    assert world.send(world.now + DAY) == 0 and len(world.mail.raw) == 1
    sent, waiting = world.strikes(user)
    assert sent.voided_at and waiting.voided_at and waiting.mail_state == "cancelled"
    # The one that went out said something that does not hold.
    assert [s.id for s in moderation.to_correct(world.db, user.id)] == [sent.id]
    assert user.review_restricted_until is None and user.review_mail_count == 1
    assert world.db.get(Review, by_rule).visibility == "public"
    request = world.db.get(Review, asked)
    assert (request.hold_reason, request.hold_next) == ("rights", None)


def test_terms_changed_between_taking_up_and_sending_stop_the_mail(world, monkeypatch):
    from app.services.moderation import set_review_terms

    user, t = world.member("a"), world.now
    world.remove(world.review(user, 1), at=t)
    between_claim_and_sending(
        monkeypatch, lambda: set_review_terms(world.db, user.email, "refused", t)
    )
    assert world.send(t + 10 * MINUTE) == 0 and not world.mail.raw


# --- notices -----------------------------------------------------------------------------


def errors(*uncertain):
    from app.services.mailer import EmailSendError

    return [EmailSendError(uncertain=u) for u in uncertain]


def test_certain_failures_are_retried_with_the_same_mail_then_need_a_hand(world):
    from app.services.moderation import retry_notice

    user, t = world.member("a"), world.now
    world.remove(world.review(user, 1), at=t)
    world.mail.errors = errors(False, False, False)
    for minute in (10, 12, 22):
        assert world.send(t + minute * MINUTE) == 0
    (strike,) = world.strikes(user)
    assert strike.mail_state == "failed" and strike.mail_attempts == 3
    assert len({raw for _, raw in world.mail.raw}) == 1
    assert world.send(t + DAY) == 0  # never by itself again
    late = world.remove(world.review(user, 2, saved=t + MINUTE), at=t + DAY)
    assert late.outcome.uncounted == "notice_pending"
    retry_notice(world.db, strike.id, False, 0, t + DAY)
    assert world.send(t + DAY) == 1
    assert world.strikes(user)[0].mail_message is None


def test_unclear_result_is_not_repeated_after_the_key_expired(world):
    from app.services import moderation

    user, t = world.member("a"), world.now
    world.remove(world.review(user, 1), at=t)
    world.mail.errors = errors(True)
    world.send(t + 10 * MINUTE)
    assert world.send(t + 2 * DAY) == 0  # the server was off for two days
    (strike,) = world.strikes(user)
    assert strike.mail_state == "unknown" and len(world.mail.raw) == 1
    with pytest.raises(moderation.ReviewChanged):
        moderation.retry_notice(world.db, strike.id, False, 0, t + 2 * DAY)
    key = strike.mail_key
    moderation.retry_notice(world.db, strike.id, True, 0, t + 2 * DAY)
    assert world.send(t + 2 * DAY) == 1 and world.strikes(user)[0].mail_key != key


def test_the_age_of_the_key_is_looked_at_again_right_before_sending(world, monkeypatch):
    """Taken up after 22 hours, but the server only gets to send it after 25."""
    user, t = world.member("a"), world.now
    world.remove(world.review(user, 1), at=t)
    world.mail.errors = errors(True)
    world.send(t)
    world.send(t + 10 * MINUTE)
    assert len(world.mail.raw) == 1
    hours = {"now": t + 22 * 60 * MINUTE}
    with monkeypatch.context() as patch:
        between_claim_and_sending(patch, lambda: hours.update(now=t + 25 * 60 * MINUTE))
        assert world.send(lambda: hours["now"]) == 0
    (strike,) = world.strikes(user)
    assert strike.mail_state == "unknown" and len(world.mail.raw) == 1
    world.db.refresh(user)
    assert user.review_mail_count == 1


def test_a_refused_mail_gets_a_new_key_after_a_day(world):
    """It never left, so it is written again and takes a place of the new day."""
    user, t = world.member("a"), world.now
    world.remove(world.review(user, 1), at=t)
    key = world.strikes(user)[0].mail_key
    world.mail.errors = errors(False)
    assert world.send(t + 10 * MINUTE) == 0
    assert world.send(t + 2 * DAY) == 1 and world.strikes(user)[0].mail_key != key


def test_operator_can_record_that_an_unclear_mail_was_taken(world):
    from app.services.moderation import accept_notice

    admin = world.confirmed(world.member("adm", is_admin=True))
    user, t = world.member("a"), world.now
    world.remove(world.review(user, 1), at=t)
    world.mail.errors = errors(True, False, False)
    for minute in (10, 12, 22):
        world.send(t + minute * MINUTE)
    (strike,) = world.strikes(user)
    listed = admin.get("/api/v1/admin/reviews").json()["data"]["notices"]
    listed = next(n for n in listed if n["id"] == strike.id)
    assert listed["state"] == "unknown"
    assert listed["removals"] == [
        {"match": "시험 홈 2 : 1 시험 원정", "reason": "욕설·비하·혐오·차별 표현"}
    ]
    path, facts = f"/api/v1/admin/notices/{strike.id}", {"facts": listed["facts"]}
    assert admin.post(f"{path}/retry", json=facts).status_code == 409
    assert admin.post(f"{path}/accepted").status_code == 422
    assert admin.post(f"{path}/accepted", json={"facts": 9}).status_code == 409
    assert admin.post(f"{path}/accepted", json=facts).status_code == 204
    strike = world.strikes(user)[0]
    assert strike.mail_state == "accepted"
    assert strike.mail_accepted_at == t + 22 * MINUTE
    with pytest.raises(Exception, match="not waiting"):
        accept_notice(world.db, strike.id, 0, t)


def test_a_mail_left_sending_by_a_stopped_server_is_uncertain(world):
    user, t = world.member("a"), world.now
    world.remove(world.review(user, 1), at=t)
    (strike,) = world.strikes(user)
    strike.mail_state, strike.mail_attempts = "sending", 1
    strike.mail_first_attempt_at = strike.mail_last_attempt_at = t
    world.db.commit()
    assert world.send(t + 4 * MINUTE) == 0 and not world.mail.raw
    assert world.send(t + 6 * MINUTE) == 1  # inside 24 hours: same key, so never twice
    assert world.strikes(user)[0].mail_uncertain


def between_claim_and_sending(monkeypatch, happens):
    """Runs `happens` after the mail was taken up and before it is handed over."""
    from app.services import review_mail

    claim = review_mail._claim

    def and_then(*args):
        claimed = claim(*args)
        if claimed is not None:
            happens()
        return claimed

    monkeypatch.setattr(review_mail, "_claim", and_then)


def test_withdrawal_or_appeal_between_taking_up_and_sending_stops_the_mail(world, monkeypatch):
    from app.services.accounts import delete_account
    from app.services.moderation import overturn_removal

    first, second, t = world.member("a"), world.member("b"), world.now
    world.remove(world.review(first, 1), at=t)
    with monkeypatch.context() as patch:
        between_claim_and_sending(patch, lambda: delete_account(world.db, first))
        assert world.send(t + 10 * MINUTE) == 0
    world.remove(world.review(second, 1), at=t)
    with monkeypatch.context() as patch:
        removal = removal_ids(world, second)[0]
        between_claim_and_sending(patch, lambda: overturn_removal(world.db, removal, t))
        assert world.send(t + 10 * MINUTE) == 0
    (strike,) = world.strikes(second)
    assert strike.mail_state == "cancelled" and not strike.mail_outdated and not world.mail.raw


def test_step_changed_before_sending_is_mailed_with_the_new_one(world, monkeypatch):
    from app.services.moderation import overturn_removal

    user, t = world.member("a"), world.now - 20 * DAY
    world.violate(user, 1, t)
    world.remove(world.review(user, 2, saved=t + DAY), at=t + DAY + MINUTE)
    first = removal_ids(world, user)[0]
    with monkeypatch.context() as patch:
        between_claim_and_sending(patch, lambda: overturn_removal(world.db, first, t + DAY))
        assert world.send(t + DAY + 12 * MINUTE) == 0
    assert world.send(t + DAY + 13 * MINUTE) == 1
    last = email_parser.message_from_bytes(world.mail.raw[-1][1]).get_payload(0)
    assert "1회 · 경고" in last.get_payload(decode=True).decode()


def sent_today(world):
    from app.models.moderation import ReviewMailSend

    recent = ReviewMailSend.at > world.now - DAY
    return world.db.scalar(select(func.count()).select_from(ReviewMailSend).where(recent)) or 0


def test_daily_notice_limit_keeps_the_rest_waiting(world, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "review_mail_daily_limit", sent_today(world) + 1)
    for name in ("a", "b"):
        world.remove(world.review(world.member(name), 1), at=world.now)
    assert world.send(world.now + 10 * MINUTE) == 1
    assert world.send(world.now + 20 * MINUTE) == 0
    assert world.send(world.now + 2 * DAY) == 1


def test_a_retry_is_not_held_up_by_new_notices_without_room(world, monkeypatch):
    from app.config import settings
    from app.services import review_mail

    used, t = sent_today(world), world.now
    monkeypatch.setattr(settings, "review_mail_daily_limit", used + 1)
    monkeypatch.setattr(review_mail, "MAILS_PER_RUN", 2)
    first = world.member("first")
    world.remove(world.review(first, 1), at=t)
    world.mail.errors = errors(False)
    assert world.send(t + 10 * MINUTE) == 0
    # Due long before the retry, and more of them than one run takes.
    for name in ("b", "c", "d"):
        world.remove(world.review(world.member(name), 1), at=t - 5 * MINUTE)
    assert world.send(t + 12 * MINUTE) == 1
    assert world.strikes(first)[0].mail_state == "accepted" and sent_today(world) == used + 1


def test_a_new_attempt_of_another_sender_is_not_taken_for_a_stopped_one(world, monkeypatch):
    from app.services import review_mail

    user, t = world.member("a"), world.now
    world.remove(world.review(user, 1), at=t)
    (strike,) = world.strikes(user)
    strike.mail_state, strike.mail_attempts = "sending", 1
    strike.mail_first_attempt_at = strike.mail_last_attempt_at = t
    world.db.commit()
    lock = review_mail.lock_strike

    def after_a_new_attempt(db, strike_id):
        locked = lock(db, strike_id)
        locked[1].mail_last_attempt_at, locked[1].mail_attempts = t + 9 * MINUTE, 2
        return locked

    monkeypatch.setattr(review_mail, "lock_strike", after_a_new_attempt)
    assert world.send(t + 10 * MINUTE) == 0
    (strike,) = world.strikes(user)
    assert strike.mail_state == "sending" and not strike.mail_uncertain


def test_a_used_place_in_the_daily_limit_is_not_given_back(world, monkeypatch):
    from app.config import settings
    from app.services.accounts import delete_account
    from app.services.moderation import retry_notice

    used, t = sent_today(world), world.now
    user = world.member("a")
    world.remove(world.review(user, 1), at=t)
    world.mail.errors = errors(True, False, False)
    for minute in (10, 12, 22):  # one mail, whatever the number of attempts
        world.send(t + minute * MINUTE)
    (strike,) = world.strikes(user)
    assert strike.mail_state == "unknown" and strike.mail_message is None
    assert sent_today(world) == used + 1
    monkeypatch.setattr(settings, "review_mail_daily_limit", used + 1)
    retry_notice(world.db, strike.id, True, 0, t + 23 * MINUTE)
    assert world.send(t + 23 * MINUTE) == 0  # sending again is another mail
    delete_account(world.db, user)
    assert sent_today(world) == used + 1
    world.remove(world.review(world.member("b"), 1), at=t)
    assert world.send(t + 30 * MINUTE) == 0


def test_withdrawal_before_the_mail_sends_nothing(world):
    from app.services.accounts import delete_account

    user = world.member("a")
    world.remove(world.review(user, 1))
    delete_account(world.db, user)
    assert world.send(world.now + DAY) == 0 and not world.mail.raw


# --- appeals -----------------------------------------------------------------------------


def removal_ids(world, user):
    from app.models.moderation import ReviewRemoval

    return world.db.scalars(
        select(ReviewRemoval.id).where(ReviewRemoval.user_id == user.id).order_by(ReviewRemoval.id)
    ).all()


def test_overturned_violation_leaves_the_count_and_the_restriction_follows(world):
    from app.services.moderation import (
        ModerationError,
        mark_corrected,
        overturn_removal,
        to_correct,
    )

    user, t = world.member("a"), world.now - 20 * DAY
    world.violate(user, 1, t)
    world.violate(user, 2, t + DAY)
    world.violate(user, 3, t + 10 * DAY)
    first = removal_ids(world, user)[0]
    left = overturn_removal(world.db, first, world.now)
    world.db.refresh(user)
    assert [s.step for s in left] == [1, 2]
    assert user.review_restricted_until == t + 10 * DAY + MINUTE + 7 * DAY
    with pytest.raises(ModerationError, match="already"):
        overturn_removal(world.db, first, world.now)
    # All three mails are out with facts that no longer hold: the operator is reminded until
    # the member was told.
    told = {s.id: s.mail_facts for s in to_correct(world.db, user.id)}
    assert len(told) == 3
    # Another appeal while the answer is being written: that answer is out of date.
    overturn_removal(world.db, removal_ids(world, user)[2], world.now)
    with pytest.raises(ModerationError, match="read `history` again"):
        mark_corrected(world.db, user.email, told)
    assert len(to_correct(world.db, user.id)) == 3
    told = {s.id: s.mail_facts for s in to_correct(world.db, user.id)}
    one = min(told)
    mark_corrected(world.db, user.email, {one: told.pop(one)})
    assert {s.id for s in to_correct(world.db, user.id)} == set(told)
    mark_corrected(world.db, user.email, told)
    assert not to_correct(world.db, user.id)
    # The step reached again is announced again: the withdrawn one does not count.
    assert world.violate(user, 4, world.now).outcome.step == 2
    assert len(world.mail.raw) == 4


def test_no_fifth_automatic_mail_after_an_accepted_appeal(world):
    from app.services import moderation
    from app.services.review_mail import closing_from

    admin = world.confirmed(world.member("adm", is_admin=True))
    user, t = world.member("a"), world.now - 90 * DAY
    for number, at in enumerate((t, t + DAY, t + 9 * DAY, t + 40 * DAY)):
        world.violate(user, number, at)
    moderation.overturn_removal(world.db, removal_ids(world, user)[0], world.now)
    world.db.refresh(user)
    assert user.review_mail_count == 4 and not user.review_closing
    # Step four again: restricted at once, but the notice is the operator's to write.
    again = world.review(user, 8, saved=t + 75 * DAY)
    foreseen = admin.get(f"/api/v1/admin/reviews/{again}/removal").json()["data"]
    assert foreseen["byHand"] and foreseen["authorNickname"] == user.nickname
    outcome = world.remove(again, at=t + 76 * DAY).outcome
    assert outcome.step == 4 and outcome.by_hand
    assert world.send(t + 77 * DAY) == 0 and len(world.mail.raw) == 4
    strike = world.strikes(user)[-1]
    assert strike.mail_state == "manual" and strike.mail_message is None
    listed = admin.get("/api/v1/admin/reviews").json()["data"]["notices"]
    assert next(n for n in listed if n["id"] == strike.id)["state"] == "manual"
    path, facts = f"/api/v1/admin/notices/{strike.id}/accepted", {"facts": strike.mail_facts}
    assert admin.post(path, json=facts).status_code == 409  # its text was never read
    read = world.now - 10 * DAY
    notice = moderation.notice_to_write(world.db, strike.id, read)
    assert notice.to == user.email and "해지 예고" in notice.subject and "4회" in notice.text
    with pytest.raises(moderation.ReviewChanged):
        moderation.retry_notice(world.db, strike.id, True, strike.mail_facts, world.now)
    assert admin.post(path, json=facts).status_code == 204
    world.db.refresh(user)
    assert user.review_mail_count == 4
    # No mail of the server to confirm: the hand-written one is recorded with its arrival.
    uuid_ = "4ef9a417-02e9-4d39-ad75-9611e0fcc33c"
    with pytest.raises(moderation.ModerationError, match="not been accepted"):
        moderation.confirm_delivery(world.db, user.email, "delivered", uuid_, world.now, world.now)
    arrived = world.now - 9 * DAY
    moderation.record_closing_notice(
        world.db,
        user.email,
        "abuse",
        "reply",
        "<CAabc123@mail.gmail.com>",
        arrived,
        world.now,
        announces=(strike.id, notice.facts),
    )
    # The earlier mails still say a wrong count: corrected first, then closed.
    with pytest.raises(moderation.ModerationError, match="correction"):
        moderation.close_account(world.db, user.email, world.now)
    told = {s.id: s.mail_facts for s in moderation.to_correct(world.db, user.id)}
    moderation.mark_corrected(world.db, user.email, told)
    assert closing_from(arrived) <= world.now
    moderation.close_account(world.db, user.nickname, world.now)


def test_a_text_sent_by_hand_counts_only_for_the_facts_it_was_read_with(world):
    """Read as the fourth step, then an accepted appeal makes it the third: what the operator
    sent is not the notice of the third."""
    from app.services import moderation

    admin = world.confirmed(world.member("adm", is_admin=True))
    user, t = world.member("a"), world.now - 90 * DAY
    for number, at in enumerate((t, t + DAY, t + 9 * DAY)):
        world.violate(user, number, at)
    user.review_mail_count = 4
    world.db.commit()
    world.remove(world.review(user, 4, saved=t + 40 * DAY), at=t + 41 * DAY)
    world.send(t + 42 * DAY)
    strike = world.strikes(user)[-1]
    old = {"facts": strike.mail_facts}
    path = f"/api/v1/admin/notices/{strike.id}/accepted"
    assert "4회" in moderation.notice_to_write(world.db, strike.id, world.now).text
    moderation.overturn_removal(world.db, removal_ids(world, user)[0], world.now)
    assert admin.post(path, json=old).status_code == 409
    # A refreshed list alone does not help: the text of now has to be read.
    listed = admin.get("/api/v1/admin/reviews").json()["data"]["notices"]
    new = {"facts": next(n for n in listed if n["id"] == strike.id)["facts"]}
    assert new != old and admin.post(path, json=new).status_code == 409
    assert world.strikes(user)[-1].mail_accepted_at is None
    notice = moderation.notice_to_write(world.db, strike.id, world.now)
    assert "3회" in notice.text and notice.replaces
    assert admin.post(path, json=old).status_code == 409
    assert admin.post(path, json=new).status_code == 204
    assert world.strikes(user)[-1].mail_state == "accepted"


def test_a_text_read_to_be_sent_by_hand_is_corrected_when_it_no_longer_holds(world):
    from app.services import moderation

    user = world.member("a", review_mail_count=4)
    world.remove(world.review(user, 1), at=world.now)
    world.send(world.now + 10 * MINUTE)
    (strike,) = world.strikes(user)
    moderation.notice_to_write(world.db, strike.id, world.now)
    moderation.overturn_removal(world.db, removal_ids(world, user)[0], world.now)
    (strike,) = moderation.to_correct(world.db, user.id)
    assert strike.mail_state == "cancelled"


def test_the_four_count_mails_that_may_have_arrived(world):
    from app.services.moderation import retry_notice

    user, t = world.member("a"), world.now
    world.remove(world.review(user, 1), at=t)
    world.mail.errors = errors(False, True, True)
    counts = []
    for minute in (10, 12, 22):
        world.send(t + minute * MINUTE)
        world.db.refresh(user)
        counts.append(user.review_mail_count)
    assert counts == [0, 1, 1]
    retry_notice(world.db, world.strikes(user)[0].id, True, 0, t + 23 * MINUTE)
    world.db.refresh(user)
    assert user.review_mail_count == 0
    assert world.send(t + 23 * MINUTE) == 1
    world.db.refresh(user)
    assert user.review_mail_count == 1


def test_a_closing_notice_with_changed_facts_closes_nothing(world):
    from app.services import moderation

    user, t = world.member("a"), world.now - 60 * DAY
    for number, at in enumerate((t, t + DAY, t + 9 * DAY)):
        world.violate(user, number, at)
    last = t + 40 * DAY
    for number in (3, 4):  # one violation, two matches
        world.remove(world.review(user, number, saved=last), at=last + MINUTE)
    assert world.send(last + 12 * MINUTE) == 1
    arrived, mail_id = last + 13 * MINUTE, "4ef9a417-02e9-4d39-ad75-9611e0fcc33c"
    moderation.confirm_delivery(world.db, user.email, "delivered", mail_id, arrived, world.now)
    moderation.overturn_removal(world.db, removal_ids(world, user)[-1], world.now)
    with pytest.raises(moderation.ModerationError, match="correction"):
        moderation.close_account(world.db, user.email, world.now)
    (strike,) = moderation.to_correct(world.db, user.id)
    assert strike.step == 4
    facts = strike.mail_facts
    moderation.mark_corrected(world.db, user.email, {strike.id: facts})

    # The correction settles what the member was told, not the seven days: the notice that
    # arrived announced something else. Nor can it be written down again.
    def closes():
        moderation.close_account(world.db, user.email, world.now)

    with pytest.raises(moderation.ModerationError, match="facts of now"):
        closes()
    with pytest.raises(moderation.ModerationError, match="facts changed"):
        moderation.confirm_delivery(
            world.db, user.email, "delivered", mail_id, arrived + MINUTE, world.now
        )
    with pytest.raises(moderation.ModerationError, match="facts of now"):
        closes()

    def record(at, told):
        moderation.record_closing_notice(
            world.db,
            user.email,
            "abuse",
            "reply",
            "<CAnew1@mail.test>",
            at,
            world.now,
            announces=(strike.id, told),
        )

    with pytest.raises(moderation.ModerationError, match="notice-text"):
        record(arrived, facts)  # its text was never read
    read = world.now - 9 * DAY
    notice = moderation.notice_to_write(world.db, strike.id, read)
    assert notice.replaces and notice.facts == facts
    with pytest.raises(moderation.ModerationError, match="later minute"):
        record(arrived, facts)
    with pytest.raises(moderation.ModerationError, match="notice-text"):
        record(read + MINUTE, facts - 1)
    record(read + MINUTE, facts)
    closes()


def test_delivery_of_an_outdated_closing_notice_is_not_written_down(world):
    """The appeal first, then the delivery of the mail that was out already."""
    from app.services import moderation

    user, t = world.member("a"), world.now - 60 * DAY
    for number, at in enumerate((t, t + DAY, t + 9 * DAY)):
        world.violate(user, number, at)
    last = t + 40 * DAY
    for number in (3, 4):
        world.remove(world.review(user, number, saved=last), at=last + MINUTE)
    assert world.send(last + 12 * MINUTE) == 1
    moderation.overturn_removal(world.db, removal_ids(world, user)[-1], world.now)
    (strike,) = moderation.to_correct(world.db, user.id)
    moderation.mark_corrected(world.db, user.email, {strike.id: strike.mail_facts})
    mail_id = "4ef9a417-02e9-4d39-ad75-9611e0fcc33c"
    with pytest.raises(moderation.ModerationError, match="facts changed"):
        moderation.confirm_delivery(
            world.db, user.email, "delivered", mail_id, last + 13 * MINUTE, world.now
        )
    # A bounce can always be written down.
    moderation.confirm_delivery(
        world.db, user.email, "bounced", mail_id, last + 13 * MINUTE, world.now
    )
    with pytest.raises(moderation.ModerationError, match="facts of now"):
        moderation.close_account(world.db, user.email, world.now)


def test_group_stays_valid_while_one_removal_in_it_does(world):
    from app.services.moderation import overturn_removal

    user, t = world.member("a"), world.now
    world.remove(world.review(user, 1), at=t)
    world.remove(world.review(user, 2), "spam", at=t + MINUTE)
    one, two = removal_ids(world, user)
    assert len(overturn_removal(world.db, one, t + 2 * MINUTE)) == 1
    assert world.send(t + 10 * MINUTE) == 1
    text = email_parser.message_from_bytes(world.mail.raw[0][1]).get_payload(0)
    text = text.get_payload(decode=True).decode()
    assert "광고·홍보" in text and "욕설" not in text
    assert overturn_removal(world.db, two, t + DAY) == []


def test_overturned_before_sending_cancels_the_mail(world):
    from app.services.moderation import overturn_removal

    user = world.member("a")
    world.remove(world.review(user, 1))
    overturn_removal(world.db, removal_ids(world, user)[0], world.now)
    assert world.send(world.now + DAY) == 0
    assert world.strikes(user)[0].mail_state == "cancelled"


# --- clean-up ----------------------------------------------------------------------------


def test_year_old_records_go_but_counted_violations_stay(world):
    from app.models.moderation import ReviewModerationLog, ReviewRemoval
    from app.services.retention import purge_expired

    user, t = world.member("a"), world.now
    world.violate(user, 1, t)
    uncounted = world.remove(world.review(user, 2, saved=t - DAY), at=t + DAY)
    assert uncounted.outcome.step is None
    purge_expired(world.db, t + 364 * DAY)
    assert len(removal_ids(world, user)) == 2
    purge_expired(world.db, t + 367 * DAY)
    assert len(removal_ids(world, user)) == 1 and len(world.strikes(user)) == 1
    logs = select(func.count()).select_from(ReviewModerationLog)
    assert world.db.scalar(logs.where(ReviewModerationLog.user_id == user.id)) == 0
    assert world.db.scalar(select(ReviewRemoval.strike_id).where(ReviewRemoval.user_id == user.id))


def test_operator_alerts_carry_counts_only_and_go_out_once(world, monkeypatch):
    from app.services.moderation import hide_review
    from app.sync import review_notices

    sent = []
    monkeypatch.setattr(review_notices, "notify_moderation", lambda detail, at: sent.append(detail))
    user = world.member("a")
    world.review(user, 1, "https://a.example.com", visibility="hidden", hold_reason="link",
                 held_since=world.now - 24 * DAY)  # fmt: skip
    assert review_notices.alert_new_holds(world.db, world.now) >= 1
    assert review_notices.alert_new_holds(world.db, world.now) == 0
    assert review_notices.remind_due_holds(world.db, world.now) >= 1
    assert len(sent) == 2 and not any(user.nickname in s or "example" in s for s in sent)
    # Past the thirty days it is said every day until it is done.
    world.review(user, 2, visibility="hidden", hold_reason="link", held_since=world.now - 31 * DAY)
    rights = world.review(user, 3)
    hide_review(world.db, rights, world.now - 25 * DAY)
    for _ in range(2):
        review_notices.remind_due_holds(world.db, world.now)
        assert "기한이 지난 경기 평가가 1건" in sent[-1] and "권리 침해 요청 1건은" in sent[-1]
        assert "알리지 않은 권리 침해 조치가 1건" in sent[-1]


@pytest.mark.parametrize("recorded", [True, False])
@pytest.mark.parametrize("change", ["terms", "appeal"])
def test_a_hand_sent_notice_of_the_fourth_step_falls_with_that_step(world, change, recorded):
    """Its seven days are over, then the step no longer holds: the mail is corrected, and the
    account still cannot be closed. One for a separate serious violation stands."""
    from app.services import moderation

    admin = world.confirmed(world.member("adm", is_admin=True))
    user, t = world.member("a"), world.now - 90 * DAY
    for number, at in enumerate((t, t + DAY, t + 9 * DAY)):
        world.violate(user, number, at)
    user.review_mail_count = 4
    world.db.commit()
    world.remove(world.review(user, 4, saved=t + 40 * DAY), at=t + 41 * DAY)
    world.send(t + 42 * DAY)
    strike = world.strikes(user)[-1]

    def record(arrived=t + 43 * DAY):
        moderation.record_closing_notice(
            world.db,
            user.email,
            "abuse",
            "reply",
            "<CAabc1@mail.test>",
            arrived,
            world.now,
            announces=about,
        )

    about = (strike.id, strike.mail_facts)
    with pytest.raises(moderation.ModerationError, match="Settle"):
        record()  # not marked as sent yet
    moderation.notice_to_write(world.db, strike.id, t + 42 * DAY)
    path, facts = f"/api/v1/admin/notices/{strike.id}/accepted", {"facts": strike.mail_facts}
    assert admin.post(path, json=facts).status_code == 204
    with pytest.raises(moderation.ModerationError, match="later minute"):
        record(t)
    if recorded:
        record()

    if change == "terms":
        moderation.set_review_terms(world.db, user.email, "old", world.now)
    else:
        moderation.overturn_removal(world.db, removal_ids(world, user)[0], world.now)
    told = {s.id: s.mail_facts for s in moderation.to_correct(world.db, user.id)}
    moderation.mark_corrected(world.db, user.email, told)
    world.db.refresh(user)
    assert not user.review_closing
    # Its arrival does not become a notice of its own either, before or after this.
    with pytest.raises(moderation.ModerationError, match="not at the fourth step"):
        record()
    with pytest.raises(moderation.ModerationError, match="no closing notice"):
        moderation.close_account(world.db, user.email, world.now)


def test_a_notice_for_a_separate_violation_outlives_the_fourth_step(world):
    from app.services import moderation

    user, t = world.member("a"), world.now - 90 * DAY
    for number, at in enumerate((t, t + DAY, t + 9 * DAY, t + 40 * DAY)):
        world.violate(user, number, at)
    moderation.record_closing_notice(
        world.db,
        user.email,
        "illegal",
        "reply",
        "<CAabc1@mail.test>",
        t + 50 * DAY,
        world.now,
        announces=None,
    )
    moderation.set_review_terms(world.db, user.email, "old", world.now)
    world.db.refresh(user)
    assert user.review_closing


def test_an_answer_about_an_earlier_key_does_not_settle_the_new_mail(world):
    from app.services import moderation

    admin = world.confirmed(world.member("adm", is_admin=True))
    user, t = world.member("a"), world.now
    world.remove(world.review(user, 1), at=t)

    def three_unclear_attempts(start):
        world.mail.errors = errors(True, True, True)
        for minute in (0, 2, 12):
            world.send(start + minute * MINUTE)
        (strike,) = world.strikes(user)
        assert strike.mail_state == "unknown"
        return strike.mail_key, {"facts": strike.mail_facts}

    key, old = three_unclear_attempts(t + 10 * MINUTE)
    path = f"/api/v1/admin/notices/{world.strikes(user)[0].id}"
    moderation.retry_notice(
        world.db, world.strikes(user)[0].id, True, old["facts"], t + 30 * MINUTE
    )
    new_key, new = three_unclear_attempts(t + 30 * MINUTE)
    assert new_key != key
    assert admin.post(f"{path}/accepted", json=old).status_code == 409
    missing = {**old, "confirmedMissing": True}
    assert admin.post(f"{path}/retry", json=missing).status_code == 409
    assert world.strikes(user)[0].mail_state == "unknown"
    assert admin.post(f"{path}/accepted", json=new).status_code == 204


@pytest.mark.parametrize("by", ["operator", "release", "author"])
@pytest.mark.parametrize("over", [True, False])
def test_a_rights_hold_ends_before_what_happens_next(world, by, over):
    """Over but not written down yet: the end is the measure, also when the review is deleted
    or released right then. Still running: the deletion is."""
    from app.models.moderation import ReviewRemoval
    from app.services import moderation

    before = {m.id for m in moderation.rights_to_tell(world.db)}
    user = world.member("a")
    rid = world.review(user, 1, "평범한 평가")
    moderation.hide_review(world.db, rid, world.now - (31 if over else 1) * DAY)
    if by == "operator":
        removed = world.remove(rid, "personal_data")
        by_request = world.db.get(ReviewRemoval, removed.removal_id).by_request
        assert by_request is not over
    elif by == "release":
        moderation.release_review(world.db, rid)
    else:
        assert world.client(user).delete(f"/api/v1/reviews/{rid}").status_code == 204
    _, end = [m for m in moderation.rights_to_tell(world.db) if m.id not in before]
    both = ("requester", "author")
    if over or by == "release":
        assert (end.action, end.untold) == ("shown again", both)
    elif by == "operator":
        assert (end.action, end.untold) == ("deleted", both)
    else:
        assert (end.action, end.untold) == ("deleted by its author", ("requester",))


def test_other_words_saved_without_a_check_end_the_reason_about_the_old_ones(world, monkeypatch):
    from app.models.review import Review
    from app.services import moderation

    user = world.member("a")
    rid = world.review(
        user, 1, "링크", visibility="hidden", hold_reason="link", held_since=world.now
    )
    moderation.hide_review(world.db, rid, world.now)
    assert world.db.get(Review, rid).hold_next == "link"
    monkeypatch.setattr("app.services.reviews._checked", lambda *args: False)
    saved = world.client(user).patch(f"/api/v1/reviews/{rid}", json={"body": "다른 평가"})
    assert saved.status_code == 200
    world.db.expire_all()
    review = world.db.get(Review, rid)
    assert (review.hold_reason, review.hold_next) == ("rights", None)


def test_records_out_of_the_count_under_other_terms_go_after_a_year(world):
    from app.services import moderation
    from app.services.retention import purge_expired

    user, t = world.member("a"), world.now
    world.violate(user, 1, t - 300 * DAY)
    moderation.set_review_terms(world.db, user.email, "old", t)
    purge_expired(world.db, t + 364 * DAY)
    assert len(removal_ids(world, user)) == 1
    purge_expired(world.db, t + 366 * DAY)
    assert removal_ids(world, user) == []


def test_an_earlier_mail_of_the_same_minute_is_no_new_notice(world):
    """Codex N36: the first notice arrives at 12:00:05, the facts change, and the new text is
    read at 12:00:50. Arrivals are written down to the minute."""
    from app.services import moderation
    from app.services.review_mail import closing_from

    user, t = world.member("a"), world.now - 60 * DAY
    for number, at in enumerate((t, t + DAY, t + 9 * DAY)):
        world.violate(user, number, at)
    last = t + 40 * DAY
    for number in (3, 4):
        world.remove(world.review(user, number, saved=last), at=last + MINUTE)
    assert world.send(last + 12 * MINUTE) == 1
    strike = world.strikes(user)[-1]
    noon = (last + 2 * DAY).replace(hour=3, minute=0, second=0, microsecond=0)

    def record(at, ref):
        return moderation.record_closing_notice(
            world.db,
            user.email,
            "abuse",
            "reply",
            ref,
            at,
            world.now,
            announces=(strike.id, strike.mail_facts),
        )

    old, unknown = "<CAold1@mail.test>", "<CAold2@mail.test>"
    moderation.notice_to_write(world.db, strike.id, noon - 5 * MINUTE)
    record(noon + timedelta(seconds=5), old)
    moderation.overturn_removal(world.db, removal_ids(world, user)[-1], noon)
    world.db.refresh(strike)
    moderation.notice_to_write(world.db, strike.id, noon + timedelta(seconds=50))
    moderation.mark_corrected(world.db, user.email, {strike.id: strike.mail_facts})
    for at in (noon, noon + timedelta(seconds=5), noon + timedelta(seconds=50)):
        with pytest.raises(moderation.ModerationError, match="later minute"):
            record(at, unknown)
        with pytest.raises(moderation.ModerationError, match="already written down"):
            record(at, old)
    with pytest.raises(moderation.ModerationError, match="already written down"):
        record(noon + MINUTE, old)
    with pytest.raises(moderation.ModerationError, match="already written down"):
        moderation.record_closing_notice(
            world.db, user.email, "abuse", "reply", old, noon, world.now, announces=None
        )
    with pytest.raises(moderation.ModerationError, match="facts of now"):
        moderation.close_account(world.db, user.email, world.now)
    assert record(noon + MINUTE, "<CAnew1@mail.test>") == closing_from(noon + MINUTE)
    moderation.close_account(world.db, user.email, world.now)


def test_paused_mails_wait_and_go_out_afterwards(world, monkeypatch):
    user, t = world.member("a"), world.now
    world.remove(world.review(user, 1), at=t)
    monkeypatch.setattr("app.services.review_mail.settings.review_mails_paused", True)
    assert world.send(t + 11 * MINUTE) == 0 and world.strikes(user)[0].mail_state == "waiting"
    monkeypatch.setattr("app.services.review_mail.settings.review_mails_paused", False)
    assert world.send(t + 12 * MINUTE) == 1


def test_the_command_asks_what_a_closing_notice_is_about():
    from app.moderation import _parser

    given = ["closing-notice", "a@b.c", "--reason", "abuse", "--proof", "reply"]
    given += ["--mail-id", "<abc123@d>", "--arrived", "2027-02-01 09:30"]
    with pytest.raises(SystemExit):
        _parser().parse_args(given)
    assert _parser().parse_args([*given, "--violation", "12:3"]).violation == (12, 3)
    assert _parser().parse_args([*given, "--separate"]).separate
