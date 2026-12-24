"""The backfill of past match videos (chat 04, 2026-12-22): walk, resume, refusals, undo.
Titles stand in for the matching rules: "L..." links, anything else is held."""

import os
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.providers.youtube import Upload, VideoState, YouTubePageTokenInvalid
from app.services.match_videos import ChannelRef, Decision, FixtureRef
from app.services.youtube_units import DailyUnitsReached
from app.sync import video_backfill
from app.sync.registry import JobPartialFailure
from app.sync.video_backfill import Backfill, complete, covered, load_channels, season_start
from app.sync.videos import REVIEW

STAMP = datetime(2026, 12, 22, 5, 0, tzinfo=UTC)
CHANNEL = SimpleNamespace(
    channel_id="UCc",
    handle="@c",
    title="Channel",
    tier="overseas",
    embed=True,
    competition_ids=[39],
    uploads_playlist_id="UUc",
)


def uploads(start, count, first=0, step=1, title="L"):
    """`count` uploads going back from `start`, `step` days apart."""
    return [
        Upload(f"{title}{first + i}", start - timedelta(days=i * step), f"{title}{first + i}")
        for i in range(count)
    ]


class FakeClient:
    """A list of uploads in pages of 5; tokens are offsets into it, like YouTube's."""

    def __init__(self, items, budget=10_000, gone=(), stale=()):
        self.items, self.budget, self.gone, self.stale = list(items), budget, set(gone), set(stale)
        self.request_count, self.pages, self.asked = 0, [], []

    def _spend(self):
        if self.request_count >= self.budget:
            raise DailyUnitsReached("daily unit limit reached")
        self.request_count += 1

    def uploads(self, playlist_id, token=None, *, titles=False):
        assert playlist_id == "UUc" and titles
        self._spend()
        self.pages.append(token)
        if token in self.stale:
            self.stale.discard(token)  # refused once: the list gives tokens of its own
            raise YouTubePageTokenInvalid("HTTP 400 invalidPageToken")
        start = int(token or 0)
        following = str(start + 5) if start + 5 < len(self.items) else None
        return self.items[start : start + 5], following

    def videos_in_batches(self, ids):
        ids = list(ids)
        for _ in range(0, len(ids), 50):
            self._spend()
        self.asked += ids
        times = {u.video_id: u.published_at for u in self.items}
        return {
            v: VideoState(v, "UCc", v, "", times.get(v, STAMP), "public", True, True, None)
            for v in ids
            if v not in self.gone
        }


class FakeMatcher:
    def __init__(self, *span):
        pass

    def decide(self, title, published_at, ref):
        if title.startswith("L"):
            return Decision("linked", 1, "highlight", None)
        return Decision("held", None, "highlight", "needs_clue")


@contextmanager
def free():
    yield True


class Memory(Backfill):
    """The walk with the database replaced by a dict."""

    def __init__(self, client, rows, channels, season=2026, **kwargs):
        self.rows, self.pending, self.saved = rows, {}, channels
        session = SimpleNamespace(scalars=lambda *_: [39])
        super().__init__(
            session, client, season, deepcopy(channels), STAMP, self._save, free, **kwargs
        )

    def _save(self, channels):
        self.rows.update(self.pending)
        self.pending = {}
        self.saved.clear()
        self.saved.update(deepcopy(channels))

    def _known(self, video_ids):
        return {v for v in video_ids if v in self.rows}

    def _add(self, row):
        if row.video_id in self.rows:
            return False
        self.pending[row.video_id] = row
        return True


@pytest.fixture(autouse=True)
def _rules():
    with patch.object(video_backfill, "Matcher", FakeMatcher):
        yield


SEASON_LIST = uploads(STAMP - timedelta(days=5), 80, step=4)  # back to February 2026


def test_a_season_is_read_down_to_three_old_pages_and_links_only_are_asked():
    items = list(SEASON_LIST)
    items[7] = Upload("H7", items[7].published_at, "H7")
    client, rows, saved = FakeClient(items), {}, {}
    Memory(client, rows, saved).channel(CHANNEL)
    state = saved["UCc"]
    assert state["state"] == "reached" and complete(state, 2026) and not complete(state, 2025)
    old = [i for i, u in enumerate(items) if u.published_at < season_start(2026)]
    assert len(client.pages) == old[0] // 5 + 1 + 3  # the mixed page, then three old ones
    assert len(client.pages) < 16  # not the whole list
    assert "H7" not in rows
    assert state["held"] == {"needs_clue": 1}
    assert state["staged"] == len(rows)
    assert {(r.state, r.hold_reason, r.fixture_id) for r in rows.values()} == {("held", REVIEW, 1)}
    assert {r.first_seen_at for r in rows.values()} == {STAMP}
    # Again: nothing to do, no unit.
    client = FakeClient(items)
    Memory(client, rows, saved).channel(CHANNEL)
    assert client.request_count == 0


def test_two_old_pages_never_complete_a_season():
    late = uploads(STAMP - timedelta(days=5), 5)
    old = uploads(season_start(2026) - timedelta(days=30), 10, first=100)
    more = uploads(STAMP - timedelta(days=20), 5, first=200)
    end = uploads(season_start(2026) - timedelta(days=60), 25, first=300)
    saved, rows = {}, {}
    Memory(FakeClient([*late, *old, *more, *end]), rows, saved).channel(CHANNEL)
    assert "L200" in rows and saved["UCc"]["state"] == "reached"


def test_the_earlier_season_carries_on_and_a_list_that_ends_is_told_apart():
    rows, saved = {}, {}
    Memory(FakeClient(SEASON_LIST), rows, saved).channel(CHANNEL)
    token = saved["UCc"]["token"]
    client = FakeClient(SEASON_LIST)
    Memory(client, rows, saved, season=2025).channel(CHANNEL)
    assert client.pages == [None, "5", *client.pages[2:]] and client.pages[2] == token
    assert saved["UCc"]["state"] == "list_end" and complete(saved["UCc"], 2025)
    assert set(rows) == {u.video_id for u in SEASON_LIST}
    assert covered(saved["UCc"], 2026) == "read to its start"
    assert covered(saved["UCc"], 2025).startswith("list ends at 2026-0")  # not its start


@pytest.mark.parametrize("budget", range(1, 14))
def test_a_run_stopped_at_any_unit_leaves_no_gap(budget):
    """The day's share may end before any request; the runs after it finish the list."""
    rows, saved, runs = {}, {}, 0
    with patch.object(video_backfill, "FLUSH_PAGES", 2):
        while not complete(saved.get("UCc"), 2026):
            runs += 1
            assert runs < 30
            # A share of a few units can end before the first save: a day has far more.
            client = FakeClient(SEASON_LIST, budget=max(budget, 7) if runs > 1 else budget)
            try:
                Memory(client, rows, saved).channel(CHANNEL)
            except DailyUnitsReached:
                pass
    wanted = {u.video_id for u in SEASON_LIST if u.published_at >= season_start(2026)}
    assert wanted <= set(rows)


def _tries(saved):
    return {v: tries for v, (tries, _) in saved["UCc"]["missing"].items()}


def _half_read(pages=4):
    rows, saved = {}, {}
    Memory(FakeClient(SEASON_LIST), rows, saved, max_pages=pages).channel(CHANNEL)
    assert saved["UCc"]["state"] == "open" and saved["UCc"]["token"] == str(5 * pages - 5)
    return rows, saved


@pytest.mark.parametrize("new", [0, 3, 12])
def test_new_uploads_push_the_saved_page_down(new):
    rows, saved = _half_read()
    pushed = [*uploads(STAMP - timedelta(days=4, hours=12), new, first=900, step=0), *SEASON_LIST]
    client = FakeClient(pushed)
    Memory(client, rows, saved).channel(CHANNEL)
    assert client.pages[:3] == [None, "5", "15"] and None not in client.pages[1:]
    assert {u.video_id for u in SEASON_LIST if u.published_at >= season_start(2026)} <= set(rows)
    assert saved["UCc"]["state"] == "reached"


@pytest.mark.parametrize("case", ["token", "deleted"])
def test_a_lost_position_reads_from_the_newest_page_again(case):
    rows, saved = _half_read()
    before = dict(rows)
    if case == "token":
        client = FakeClient(SEASON_LIST, stale={"15"})
    else:  # 12 earlier uploads deleted: the page now starts past the saved uploads
        client = FakeClient(SEASON_LIST[12:])
    Memory(client, rows, saved).channel(CHANNEL)
    assert client.pages[2:4] == ["15", None]
    assert {u.video_id for u in SEASON_LIST if u.published_at >= season_start(2026)} <= set(rows)
    assert all(rows[v] is row for v, row in before.items())  # stored rows stay as they were
    assert not set(before) & set(client.asked)
    assert saved["UCc"]["state"] == "reached"


def test_stored_rows_are_left_alone_and_the_newest_uploads_are_the_hourly_jobs():
    kept = object()  # e.g. taken down by the operator
    rows, saved = {"L3": kept}, {}
    fresh = uploads(STAMP - timedelta(hours=1), 2, first=700, step=0)
    client = FakeClient([*fresh, *SEASON_LIST])
    Memory(client, rows, saved, max_pages=2).channel(CHANNEL)
    assert rows["L3"] is kept and "L3" not in client.asked
    assert not {"L700", "L701"} & (set(rows) | set(client.asked))


def test_unanswered_videos_are_asked_three_times_in_all():
    items = [*SEASON_LIST]
    items[4] = Upload("P4", None, "Private video")
    rows, saved = {}, {}
    Memory(FakeClient(items, gone={"L6"}), rows, saved, max_pages=2).channel(CHANNEL)
    assert _tries(saved) == {"L6": 1} and saved["UCc"]["undated"] == 1
    for tries in (2, 3):
        client = FakeClient(items, gone={"L6"})
        Memory(client, rows, saved).channel(CHANNEL)
        assert client.asked.count("L6") == 1 and _tries(saved) == {"L6": tries}
    assert "L6" not in rows and saved["UCc"]["dropped"] == {"never_answered": 1}
    client = FakeClient(items, gone={"L6"})  # given up: read again, never asked again
    Memory(client, rows, saved, season=2025).channel(CHANNEL)
    assert "L6" not in client.asked and _tries(saved) == {"L6": 3}


def test_a_long_run_asks_an_unanswered_video_once():
    rows, saved = {}, {}
    client = FakeClient(SEASON_LIST, gone={"L1"})
    with patch.object(video_backfill, "FLUSH_PAGES", 1):
        Memory(client, rows, saved).channel(CHANNEL)
        assert client.asked.count("L1") == 1 and _tries(saved) == {"L1": 1}
        client = FakeClient(SEASON_LIST, gone={"L1"})
        Memory(client, rows, saved, season=2025).channel(CHANNEL)
    assert client.asked.count("L1") == 1 and _tries(saved) == {"L1": 2}


def test_listed_titles_are_asked_for_only_by_the_backfill():
    import httpx
    from pydantic import SecretStr

    from app.providers.youtube import YouTubeClient

    parts = []

    def handler(request):
        parts.append(request.url.params["part"])
        item = {
            "id": "i",
            "snippet": {"title": "A 1-0 B"},
            "contentDetails": {"videoId": "v", "videoPublishedAt": "2026-08-01T00:00:00Z"},
        }
        return httpx.Response(
            200, json={"kind": "youtube#playlistItemListResponse", "items": [item]}
        )

    client = YouTubeClient(SecretStr("k"), transport=httpx.MockTransport(handler))
    assert client.uploads("UUc")[0][0].title is None
    assert client.uploads("UUc", titles=True)[0][0].title == "A 1-0 B"
    assert parts == ["contentDetails", "snippet,contentDetails"]


def test_an_answered_title_or_channel_that_does_not_fit_is_not_stored():
    client, rows, saved = FakeClient(SEASON_LIST), {}, {}
    answer = client.videos_in_batches

    def changed(ids):
        states = answer(ids)
        for video_id, field, value in (("L1", "title", "H"), ("L2", "channel_id", "UCother")):
            if video_id in states:
                states[video_id] = SimpleNamespace(**{**vars(states[video_id]), field: value})
        return states

    client.videos_in_batches = changed
    Memory(client, rows, saved, max_pages=1).channel(CHANNEL)
    assert set(rows) == {"L0", "L3", "L4"} and saved["UCc"]["dropped"] == {"other_channel": 1}


def test_held_highlights_go_to_the_review_file(tmp_path):
    file = tmp_path / "held.csv"
    items = uploads(STAMP - timedelta(days=5), 5, title="H")
    Memory(FakeClient(items), {}, {}, held_file=str(file)).channel(CHANNEL)
    lines = file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 5 and lines[0].startswith("UCc,H0,")
    assert ",needs_clue,listed,H0" in lines[0]


def test_rights_are_judged_by_the_season_of_the_match():
    def match(season, competition):
        return FixtureRef(1, competition, season, None, STAMP, "finished", "normal", 1, 2, 0, 0)

    ref = ChannelRef("c", "domestic", frozenset({39}), {2025: frozenset({140})})
    assert ref.shows(match(2026, 39)) and not ref.shows(match(2026, 140))
    assert ref.shows(match(2025, 140)) and not ref.shows(match(2025, 39))
    # A competition switched off has no match page: nothing is added for it.
    spotv = SimpleNamespace(**{**vars(CHANNEL), "handle": "@SPOTV", "competition_ids": [39, 135]})
    ref = Memory(FakeClient([]), {}, {}).decider.ref(spotv)  # only competition 39 is active there
    assert ref.competition_ids == {39} and not ref.shows(match(2025, 135))


def test_an_older_video_made_public_above_the_saved_page_is_read_on_resume():
    """Codex N2 (1): listed among the newest pages, long after they were read."""
    rows, saved = _half_read()
    late = Upload("L500", season_start(2026) + timedelta(days=20), "L500")
    Memory(FakeClient([*SEASON_LIST[:2], late, *SEASON_LIST[2:]]), rows, saved).channel(CHANNEL)
    assert "L500" in rows and saved["UCc"]["state"] == "reached"


def test_a_page_cap_never_stands_still():
    """Codex N2 (2): the saved page was pushed further down than the cap."""
    rows, saved = _half_read(pages=2)
    seen, pushed = [], list(SEASON_LIST)
    for step in range(3):
        new = uploads(STAMP - timedelta(days=4, hours=12), 15, first=900 + 20 * step, step=0)
        pushed = [*new, *pushed]
        Memory(FakeClient(pushed), rows, saved, max_pages=1).channel(CHANNEL)
        seen.append(saved["UCc"]["oldest"])
    assert seen == sorted(set(seen), reverse=True)  # one page further each time


def test_pages_with_few_dated_uploads_move_the_position_on():
    """Codex N2 (3): two dated uploads a page."""
    items = [
        u if i % 5 < 2 else Upload(f"P{i}", None, "Private video")
        for i, u in enumerate(SEASON_LIST)
    ]
    rows, saved, tokens = {}, {}, []
    for _ in range(2):
        Memory(FakeClient(items), rows, saved, max_pages=2).channel(CHANNEL)
        tokens.append(saved["UCc"]["token"])
    assert tokens == ["5", "15"]


def test_undated_or_out_of_order_pages_never_complete_a_season():
    """Codex N3: old, old, undated, old, then a video of the season."""
    late = uploads(STAMP - timedelta(days=5), 5)
    old = uploads(season_start(2026) - timedelta(days=30), 25, first=100)
    undated = [Upload(f"P{i}", None, "Private video") for i in range(5)]
    found = uploads(STAMP - timedelta(days=60), 5, first=200)
    tail = uploads(season_start(2026) - timedelta(days=90), 40, first=300)
    rows, saved = {}, {}
    items = [*late, *old[:10], *undated, *old[10:15], *found, *tail]
    Memory(FakeClient(items), rows, saved).channel(CHANNEL)
    assert "L200" in rows and saved["UCc"]["state"] == "reached"
    # Three old pages, but the third is newer than the second: the order proves nothing.
    rows, saved = {}, {}
    items = [*late, *old[:5], *old[15:20], *old[5:10], *found, *tail]
    Memory(FakeClient(items), rows, saved).channel(CHANNEL)
    assert "L200" in rows


def test_free_places_measure_what_the_listed_titles_miss():
    """Codex N6: no extra unit; a held upload that fits by its own answer is staged."""
    items = list(SEASON_LIST[:5])
    items[1] = Upload("H1", items[1].published_at, "H1")
    client, rows, saved = FakeClient(items), {}, {}
    answer = client.videos_in_batches

    def fuller_title(ids):
        states = answer(ids)
        states["H1"] = SimpleNamespace(**{**vars(states["H1"]), "title": "L with both teams"})
        return states

    client.videos_in_batches = fuller_title
    Memory(client, rows, saved).channel(CHANNEL)
    assert client.request_count == 2 and "H1" in rows
    assert saved["UCc"]["probe"] == {"asked": 1, "fits (needs_clue)": 1}


def test_a_copied_position_keeps_its_age():
    """Codex N8: 29 days old when copied, gone a day later."""
    _, saved = _half_read()
    read = datetime.fromisoformat(saved["UCc"]["read_at"])
    saved["UCc"]["missing"] = {
        "old": [1, (read - timedelta(days=5)).isoformat()],
        "new": [1, read.isoformat()],
    }
    copied = load_channels(saved, read + timedelta(days=29))
    assert copied["UCc"]["read_at"] == saved["UCc"]["read_at"]
    assert set(copied["UCc"]["missing"]) == {"new"}
    assert load_channels(copied, read + timedelta(days=31)) == {}


def test_a_lock_that_stays_taken_stores_nothing():
    @contextmanager
    def taken():
        yield False

    rows, saved = {}, {}
    run = Memory(FakeClient(SEASON_LIST), rows, saved)
    run.lock = taken
    with pytest.raises(JobPartialFailure):
        run.channel(CHANNEL)
    assert rows == {} and saved == {}


@pytest.mark.skipif(
    os.environ.get("KICKTAB_DB_TESTS") != "1",
    reason="opt-in: set KICKTAB_DB_TESTS=1 (temporary tables on the dev database)",
)
def test_position_review_undo_and_expiry_on_postgres():
    """The real statements and the real runner, on temporary tables that hide the shared ones
    from this connection: nothing outside it is read or written."""
    from sqlalchemy import func, select, text
    from sqlalchemy.exc import OperationalError
    from sqlalchemy.orm import Session

    from app.db.session import get_engine
    from app.models.sync_run import SyncRun
    from app.models.video import VideoCandidate, VideoChannel
    from app.services.video_read import published_video
    from app.sync.runner import run_job
    from app.sync.video_backfill import (
        approve_staged,
        latest_checkpoint,
        run_rows,
        undo_run,
    )
    from app.sync.videos import BACKFILL_JOB, purge_expired, rematch_stored

    tables = ("video_candidates", "video_channels", "sync_runs", "competitions", "fixtures")
    connection = get_engine().connect()
    try:
        for table in tables:
            connection.execute(
                text(f"CREATE TEMP TABLE {table} (LIKE public.{table} INCLUDING ALL)")
            )
        # Only what the test reads; the other columns stay empty.
        for column in connection.execute(
            text(
                "SELECT attname FROM pg_attribute WHERE attrelid = 'pg_temp.fixtures'::regclass"
                " AND attnum > 0 AND attnotnull AND attname NOT IN ('id')"
            )
        ).scalars():
            connection.execute(text(f'ALTER TABLE fixtures ALTER "{column}" DROP NOT NULL'))
        connection.commit()
        found = connection.execute(
            text(
                "SELECT count(*) FROM pg_class WHERE relname = ANY(:t)"
                " AND pg_table_is_visible(oid) AND relpersistence = 't'"
            ),
            {"t": list(tables)},
        ).scalar()
        assert found == len(tables)  # the shared tables are hidden, or nothing runs
        connection.commit()  # the sessions start their own transactions

        def make():
            return Session(bind=connection, expire_on_commit=False)

        session = make()
        session.execute(text("INSERT INTO fixtures (id, season) VALUES (1, 2026), (2, 2025)"))
        session.execute(
            text(
                "INSERT INTO video_channels (channel_id, handle, title, tier, language,"
                " competition_ids, uploads_playlist_id, publish) VALUES"
                " ('UCc', '@c', 'Channel', 'overseas', 'en', '{39}', 'UUc', true)"
            )
        )
        stored = "INSERT INTO video_candidates (video_id, channel_id, title, state, privacy,"
        stored += " embeddable, plays_in_korea, removed, checked_at) VALUES"
        stored += " ('L3', 'UCc', 'kept', 'held', 'public', true, true, true, now())"
        session.execute(text(stored))
        session.commit()

        @contextmanager
        def lock(_job):
            yield True

        def one_run(client, factory=make, **params):
            session.commit()  # one connection: the run's sessions must not join this one's
            client.close = lambda: None
            budget = SimpleNamespace(reserve=None, confirm_day=None)
            with (
                patch.object(video_backfill, "YouTubeClient", lambda: client),
                patch.object(video_backfill, "UnitBudget", lambda limit: budget),
                patch.object(video_backfill, "waiting_lock", lambda *_: lock("videos")),
            ):
                outcome = run_job(
                    BACKFILL_JOB,
                    {"season": 2026, **params},
                    session_factory=factory,
                    lock_factory=lock,
                )
            session.expire_all()
            return session.get(SyncRun, outcome.run_id)

        def count():
            return session.scalar(select(func.count()).select_from(VideoCandidate))

        # The commit goes through and its answer is lost: rows, position and undo stay
        # together (Codex N4).
        class LostAnswer(Session):
            def commit(self):
                super().commit()
                raise OperationalError("COMMIT", {}, Exception("connection lost"))

        made = []

        def losing():  # the runner's second session is the job's own
            made.append(1)
            kind = LostAnswer if len(made) == 2 else Session
            return kind(bind=connection, expire_on_commit=False)

        lost = one_run(FakeClient(SEASON_LIST), losing, pages=2)
        assert lost.status == "failed" and count() == 10
        assert lost.params["channels"]["UCc"]["token"] == "5" and lost.params["units"] == 3
        assert latest_checkpoint(session).id == lost.id and run_rows(session, lost) == 9
        undo_run(session, lost)
        session.commit()
        assert count() == 1 and latest_checkpoint(session) is None

        first = one_run(FakeClient(SEASON_LIST), pages=2)
        assert first.status == "succeeded" and count() == 10
        assert session.get(VideoCandidate, "L3").title == "kept"
        second = one_run(FakeClient(SEASON_LIST, budget=1))  # stopped before its first save
        assert "channels" not in second.params and "stopped" in second.params
        assert latest_checkpoint(session).id == first.id
        with patch.object(video_backfill, "rules_version", lambda: "changed"):  # Codex N9
            refused = one_run(FakeClient(SEASON_LIST))
            assert refused.status == "failed" and "rules changed" in refused.error_summary
        third = one_run(FakeClient(SEASON_LIST))
        assert complete(third.params["channels"]["UCc"], 2026) and count() > 35

        # Nothing is public before the approval, and `rematch` leaves the rows alone (N1).
        def public():
            shown = session.scalars(
                select(VideoCandidate.video_id).where(VideoCandidate.state == "linked")
            ).all()
            return len(shown), published_video(session, 1)

        assert public() == (0, None)
        with patch("app.sync.videos.Matcher", FakeMatcher):
            assert rematch_stored(session, datetime.now(UTC)) == []
        # Approved: gone, renamed and other-season videos do not become public.
        session.get(VideoCandidate, "L10").removed = True
        session.get(VideoCandidate, "L11").fixture_id = 2
        session.commit()
        client = FakeClient(SEASON_LIST, gone={"L12"})
        answer = client.videos_in_batches

        def videos(ids):
            states = answer(ids)
            if "L13" in states:
                states["L13"] = SimpleNamespace(**{**vars(states["L13"]), "title": "H13"})
            return states

        client.videos = videos
        before = count()
        counts = approve_staged(session, client, 2026, datetime.now(UTC))
        assert counts["deleted: gone"] == 1 and counts["deleted: needs_clue"] == 1
        assert counts["linked"] == before - 5 and count() == before - 2  # L3, L10-L13
        assert public()[0] == before - 5 and public()[1] is not None
        assert session.get(VideoCandidate, "L11").hold_reason == REVIEW
        assert session.get(VideoCandidate, "L10").removed

        rows = run_rows(session, third)
        assert rows > 25 and undo_run(session, third) == rows
        session.commit()
        assert session.get(VideoCandidate, "L10").removed
        assert latest_checkpoint(session).id == first.id and "undone" in third.params
        again = one_run(FakeClient(SEASON_LIST))
        assert complete(again.params["channels"]["UCc"], 2026)

        # A position is as old as what was read, whenever the run that holds it started.
        old = (datetime.now(UTC) - timedelta(days=31)).isoformat()
        first.params = {**first.params, "oldest_read": old}
        session.commit()
        assert session.scalar(select(func.count()).select_from(VideoChannel)) == 1
        purge_expired(session, datetime.now(UTC))
        session.commit()
        session.expire_all()
        assert "channels" not in first.params and first.params["season"] == 2026
        assert "channels" in again.params
        session.close()
    finally:
        connection.invalidate()  # the temporary tables go with the connection
        connection.close()
