"""API-Football client protections, using a mock transport only (0 real calls)."""

import logging
from datetime import date

import httpx
import pytest
from pydantic import SecretStr

from app.config import settings
from app.providers.api_football import (
    ApiFootballBudgetExceeded,
    ApiFootballBudgetUnavailable,
    ApiFootballClient,
    ApiFootballConfigError,
    ApiFootballResponseError,
    ApiFootballStopped,
    ApiFootballUnavailable,
)
from app.providers.api_quota import MemoryQuota, QuotaDenied, QuotaUnavailable

KEY = "test-secret-key-123"
OK_BODY = {
    "errors": [],
    "results": 1,
    "paging": {"current": 1, "total": 1},
    "response": [{"id": 1}],
}


class Recorder:
    """httpx.MockTransport handler that replays queued responses and records requests."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def make_client(recorder, *, quota=None, sleeps=None, key=KEY, **kwargs):
    return ApiFootballClient(
        SecretStr(key),
        base_url="https://api-football.test",
        quota=quota or MemoryQuota(7000),
        **kwargs,
        transport=httpx.MockTransport(recorder),
        sleep=(sleeps.append if sleeps is not None else (lambda _: None)),
    )


def test_success_returns_response_and_records_quota():
    recorder = Recorder(
        httpx.Response(
            200,
            json=OK_BODY,
            headers={
                "x-ratelimit-requests-limit": "7500",
                "x-ratelimit-requests-remaining": "7400",
            },
        )
    )
    quota = MemoryQuota(7000)
    with make_client(recorder, quota=quota) as client:
        result = client.get("/fixtures", {"date": "2026-11-01"})
    assert result.response == [{"id": 1}]
    assert result.results == 1
    assert client.request_count == 1
    assert result.quota["x-ratelimit-requests-remaining"] == "7400"
    # The day's total rises to the provider's own count (its 7,500 limit - 7,400 = 100).
    assert quota.total() == 100
    request = recorder.requests[0]
    assert request.headers["x-apisports-key"] == KEY
    assert KEY not in str(request.url)


def test_http_200_with_errors_is_a_failure_not_empty_data():
    recorder = Recorder(httpx.Response(200, json={"errors": {"date": "bad"}, "response": []}))
    with make_client(recorder) as client, pytest.raises(ApiFootballResponseError) as exc:
        client.get("/fixtures")
    assert exc.value.error_keys == ["date"]
    assert client.request_count == 1  # validation errors are not retried


def test_server_errors_are_retried_at_most_twice_with_backoff():
    sleeps: list[float] = []
    recorder = Recorder(*(httpx.Response(503) for _ in range(5)))
    with make_client(recorder, sleeps=sleeps) as client, pytest.raises(ApiFootballUnavailable):
        client.get("/fixtures")
    assert len(recorder.requests) == 3
    assert client.request_count == 3
    assert sleeps == [1.0, 2.0]


def test_network_error_then_success():
    recorder = Recorder(httpx.ConnectError("boom"), httpx.Response(200, json=OK_BODY))
    with make_client(recorder) as client:
        assert client.get("/fixtures").response == [{"id": 1}]
    assert client.request_count == 2


def test_auth_or_quota_failure_stops_further_calls():
    body = {"errors": {"requests": "You have reached the request limit"}}
    recorder = Recorder(httpx.Response(200, json=body))
    with make_client(recorder) as client:
        with pytest.raises(ApiFootballResponseError):
            client.get("/fixtures")
        with pytest.raises(ApiFootballStopped):
            client.get("/fixtures")
    assert len(recorder.requests) == 1


def test_http_429_stops_without_retry():
    recorder = Recorder(httpx.Response(429, json={"errors": {"rateLimit": "Too many requests"}}))
    with make_client(recorder) as client:
        with pytest.raises(ApiFootballResponseError):
            client.get("/fixtures")
        with pytest.raises(ApiFootballStopped):
            client.get("/standings")
    assert len(recorder.requests) == 1


def test_daily_budget_blocks_before_any_network_call():
    recorder = Recorder(httpx.Response(200, json=OK_BODY), httpx.Response(200, json=OK_BODY))
    with make_client(recorder, quota=MemoryQuota(1)) as client:
        client.get("/fixtures")
        with pytest.raises(ApiFootballBudgetExceeded):
            client.get("/fixtures")
    assert len(recorder.requests) == 1


def test_daily_budget_resets_on_new_utc_day():
    days = iter([date(2026, 10, 31)] * 2 + [date(2026, 11, 1)])
    quota = MemoryQuota(1, today=lambda: next(days))
    quota.reserve("scheduled")
    with pytest.raises(QuotaDenied):
        quota.reserve("scheduled")
    assert quota.reserve("scheduled") == date(2026, 11, 1)  # a new day starts at zero


def test_retries_each_take_a_slot_and_a_unit_of_budget():
    quota = MemoryQuota(7000)
    recorder = Recorder(httpx.ConnectError("boom"), httpx.Response(200, json=OK_BODY))
    with make_client(recorder, quota=quota) as client:
        client.get("/fixtures")
    assert quota.total() == 2 and quota.slots == 2 and client.request_count == 2


def test_lower_priorities_stop_at_their_line_and_cap():
    """live up to 7,000 · scheduled below 6,000 · view below 4,500 and 300 of its own ·
    backfill below 3,000 and 1,500 of its own (10 SEO A)."""
    day = date(2026, 12, 5)
    quota = MemoryQuota(today=lambda: day)

    def at(total, **own):
        quota.used = {(day, "total"): total, **{(day, b): n for b, n in own.items()}}

    at(2999)
    quota.reserve("backfill")
    with pytest.raises(QuotaDenied, match="line"):
        quota.reserve("backfill")  # the day reached 3,000 first: its own 1,500 is not owed
    at(100, backfill=1500)
    with pytest.raises(QuotaDenied, match="cap"):
        quota.reserve("backfill")
    at(4499, view=10)
    quota.reserve("view")
    with pytest.raises(QuotaDenied, match="line"):
        quota.reserve("view")
    at(100, view=300)
    with pytest.raises(QuotaDenied, match="cap"):
        quota.reserve("view")
    at(5999)
    quota.reserve("scheduled")
    with pytest.raises(QuotaDenied):
        quota.reserve("scheduled")
    quota.reserve("live")  # the last 1,000 are kept for live scores and TOP 5
    at(7000)
    with pytest.raises(QuotaDenied):
        quota.reserve("live")
    assert quota.denied[(day, "view", "cap")] == 1


def test_a_budget_store_that_cannot_be_reached_sends_nothing():
    class Broken(MemoryQuota):
        def reserve(self, bucket):
            raise QuotaUnavailable("down")

    recorder = Recorder(httpx.Response(200, json=OK_BODY))
    with make_client(recorder, quota=Broken()) as client:
        with pytest.raises(ApiFootballBudgetUnavailable):
            client.get("/fixtures")
    assert recorder.requests == [] and client.request_count == 0


def test_a_page_that_would_wait_too_long_for_a_slot_gives_up_without_sending():
    class Busy(MemoryQuota):
        def take_slot(self, max_wait):
            assert max_wait == 3.0
            raise QuotaDenied("API-Football send slot is 9.0s away")

    recorder = Recorder(httpx.Response(200, json=OK_BODY))
    quota = Busy()
    with make_client(recorder, quota=quota, bucket="view", max_wait=3.0) as client:
        with pytest.raises(ApiFootballBudgetExceeded):
            client.get("/fixtures")
    # The budget was reserved before the slot (counted, conservatively); nothing was sent.
    assert recorder.requests == [] and quota.total() == 1


def test_the_provider_count_only_raises_the_reserved_day():
    day = [date(2026, 12, 5)]
    quota = MemoryQuota(today=lambda: day[0])
    quota.reserve("scheduled")
    quota.observe(date(2026, 12, 5), 7500, 7000)
    assert quota.total() == 500
    quota.observe(date(2026, 12, 5), 7500, 7400)  # a lower count never lowers the total
    assert quota.total() == 500
    day[0] = date(2026, 12, 6)
    quota.observe(date(2026, 12, 5), 7500, 1000)  # a late answer from yesterday
    assert quota.total(date(2026, 12, 5)) == 500 and quota.total() == 0


def test_buckets_follow_the_job_and_the_page():
    import threading
    from types import SimpleNamespace

    from app.providers.api_football import view_client
    from app.sync.registry import JobContext, job_bucket

    assert job_bucket("fixtures_live") == job_bucket("top5_weekly") == "live"
    assert job_bucket("top5_retry") == job_bucket("top5") == "live"
    assert job_bucket("fixtures") == job_bucket("player_stats") == "scheduled"
    assert job_bucket("") == "scheduled"
    page = view_client()
    assert (page.bucket, page.max_wait) == ("view", 3.0)
    page.close()
    # TOP 5 hands ctx.api_football to a worker thread: the client there is still 'live'.
    ctx = JobContext(session=SimpleNamespace(), params={}, job="top5_weekly")
    made = []
    worker = threading.Thread(target=lambda: made.append(ctx.api_football()))
    worker.start()
    worker.join()
    assert made[0].bucket == "live"
    ctx.close()
    with pytest.raises(ValueError):
        ApiFootballClient(SecretStr(KEY), bucket="other")


def test_status_reads_todays_count_without_spending_budget():
    quota = MemoryQuota(7000)
    body = {"errors": [], "results": 1, "paging": {},
            "response": {"requests": {"current": 1766, "limit_day": 7500}}}
    recorder = Recorder(httpx.Response(200, json=body))
    with make_client(recorder, quota=quota) as client:
        assert client.provider_usage() == (1766, 7500)
    assert recorder.requests[0].url.path == "/status"
    assert quota.total() == 0 and quota.slots == 1


def test_missing_key_never_sends_a_request():
    recorder = Recorder()
    with make_client(recorder, key="") as client, pytest.raises(ApiFootballConfigError):
        client.get("/fixtures")
    assert recorder.requests == []


def test_key_is_not_exposed_in_errors_or_logs(caplog):
    caplog.set_level(logging.DEBUG)
    recorder = Recorder(
        httpx.ConnectError(f"failed with {KEY}"),
        httpx.ConnectError("again"),
        httpx.ConnectError("again"),
    )
    with make_client(recorder) as client, pytest.raises(ApiFootballUnavailable) as exc:
        client.get("/fixtures")
    assert KEY not in str(exc.value)
    assert exc.value.__cause__ is None
    assert KEY not in caplog.text
    assert KEY not in repr(client.__dict__)


@pytest.mark.parametrize("status", [401, 403, 429])
@pytest.mark.parametrize(
    "response_kwargs",
    [{"text": "<html>Too Many Requests</html>"}, {"json": {"errors": {"token": "bad"}}}],
    ids=["non-json", "json"],
)
def test_auth_and_rate_limit_statuses_stop_even_without_json(status, response_kwargs):
    recorder = Recorder(
        httpx.Response(status, **response_kwargs), httpx.Response(200, json=OK_BODY)
    )
    with make_client(recorder) as client:
        with pytest.raises(ApiFootballResponseError) as exc:
            client.get("/fixtures")
        assert exc.value.status_code == status
        with pytest.raises(ApiFootballStopped):
            client.get("/fixtures")
    assert len(recorder.requests) == 1
    assert client.request_count == 1


def test_seed_job_raises_todays_total_to_the_provider_count(memory_quota, monkeypatch):
    from types import SimpleNamespace

    from app.sync import api_quota as job
    from app.sync.registry import JobContext

    body = {"errors": [], "results": 1, "paging": {},
            "response": {"requests": {"current": 1766, "limit_day": 7500}}}
    recorder = Recorder(httpx.Response(200, json=body))
    ctx = JobContext(session=SimpleNamespace(), params={}, job="api_quota_seed")
    monkeypatch.setattr(ctx, "api_football", lambda: make_client(recorder, quota=memory_quota))
    job.seed_api_quota(ctx)
    assert memory_quota.total() == 1766
    assert ctx.recorded == {"provider_used": 1766, "stored_total": 1766,
                            "day": memory_quota.today().isoformat()}


def test_a_seed_that_is_not_stored_fails_the_run(monkeypatch):
    from types import SimpleNamespace

    from app.providers import api_quota
    from app.sync import api_quota as job
    from app.sync.registry import JobContext

    class Unstored(MemoryQuota):
        def seed(self, day, provider_used):
            raise QuotaUnavailable("OperationalError")

    monkeypatch.setattr(api_quota, "_default", Unstored())
    body = {"errors": [], "results": 1, "paging": {},
            "response": {"requests": {"current": 825, "limit_day": 7500}}}
    recorder = Recorder(httpx.Response(200, json=body))
    ctx = JobContext(session=SimpleNamespace(), params={}, job="api_quota_seed")
    monkeypatch.setattr(ctx, "api_football", lambda: make_client(recorder))
    with pytest.raises(ApiFootballBudgetUnavailable, match="not seeded"):
        job.seed_api_quota(ctx)
    assert ctx.recorded == {}  # no success recorded


def test_the_request_leaves_right_after_its_slot():
    """Budget first, slot last: nothing stands between the slot and the send (Codex N1)."""
    events: list[str] = []

    class Logged(MemoryQuota):
        def reserve(self, bucket):
            events.append("reserve")
            return super().reserve(bucket)

        def take_slot(self, max_wait):
            events.append("slot")
            return super().take_slot(max_wait)

    def handler(request):
        events.append("send")
        return httpx.Response(200, json=OK_BODY)

    with make_client(handler, quota=Logged(7000)) as client:
        client.get("/fixtures")
    assert events == ["reserve", "slot", "send"]


def test_a_slot_on_the_next_utc_day_is_counted_in_that_day():
    """Codex N5: the days compared are the reservation's and the slot's, both on the database
    clock; the app clock plays no part. Reserve 12/4 (23:59:59.8), slot 12/5 (00:00:00.09):
    the request is counted in 12/5, where it is sent."""
    days = iter([date(2026, 12, 4),   # reserve
                 date(2026, 12, 5),   # slot
                 date(2026, 12, 5),   # reserve again, after the slot passed
                 date(2026, 12, 5)])  # new slot
    quota = MemoryQuota(7000, today=lambda: next(days))
    recorder = Recorder(httpx.Response(200, json=OK_BODY))
    with make_client(recorder, quota=quota) as client:
        client.get("/fixtures")
    assert quota.used[(date(2026, 12, 4), "total")] == 1  # spent, conservatively
    assert quota.used[(date(2026, 12, 5), "total")] == 1 and quota.slots == 2
    assert len(recorder.requests) == 1


def test_a_day_that_keeps_changing_sends_nothing():
    days = iter([date(2026, 12, d) for d in (1, 2, 3, 4, 5, 6, 7)])
    quota = MemoryQuota(7000, today=lambda: next(days))
    recorder = Recorder(httpx.Response(200, json=OK_BODY))
    with make_client(recorder, quota=quota) as client:
        with pytest.raises(ApiFootballBudgetUnavailable, match="kept changing"):
            client.get("/fixtures")
    assert recorder.requests == []


class FakeClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def _scripted_quota(clock, claims, sleeps=None):
    """A DbQuota whose slot booking is scripted: each claim is (wait, commit delay[, clock
    read delay[, lock delay]]); the clock moves by the lock delay before the DB clock is read,
    by the read delay while it is read and by the commit delay before the claim returns."""
    from app.providers.api_quota import DbQuota

    taken = []

    def sleep(seconds):
        clock.now += seconds + (sleeps.pop(0) if sleeps else 0.0)

    class Scripted(DbQuota):
        def _claim_slot(self, interval, grace, deadline):
            wait, delay, read, lock = (*claims.pop(0), 0.0, 0.0)[:4]
            clock.now += lock
            before = clock.now
            clock.now += read
            after = clock.now
            if deadline is not None and after + wait > deadline:
                raise QuotaDenied(f"API-Football send slot is {wait:.1f}s away")
            clock.now += delay
            taken.append(after + wait)
            return after + wait, before + wait + grace, date(2026, 12, 4)

    return Scripted(engine_factory=lambda: None, sleep=sleep, clock=clock), taken


def test_a_slot_whose_commit_answered_late_is_taken_again(monkeypatch):
    """Codex N1 잔여: the wait is counted from the slot's own time, and a slot that has passed
    by more than half an interval when the commit answers is dropped, not used late."""
    monkeypatch.setattr(settings, "api_football_per_minute", 250)  # 0.24 s, grace 0.12 s
    clock = FakeClock()
    quota, taken = _scripted_quota(clock, [(0.24, 1.0), (0.24, 0.0)])
    assert quota.take_slot(None) == date(2026, 12, 4)
    assert len(taken) == 2 and clock.now == pytest.approx(taken[1])  # left at the new slot


def test_a_slot_reached_within_its_grace_is_used_without_waiting_again(monkeypatch):
    monkeypatch.setattr(settings, "api_football_per_minute", 250)
    clock = FakeClock()
    quota, taken = _scripted_quota(clock, [(0.24, 0.30)])  # commit 0.06 s after the slot
    quota.take_slot(None)
    assert len(taken) == 1 and clock.now == pytest.approx(taken[0] + 0.06)  # no extra wait


def test_a_late_wake_up_takes_a_new_slot(monkeypatch):
    monkeypatch.setattr(settings, "api_football_per_minute", 250)
    clock = FakeClock()
    quota, taken = _scripted_quota(clock, [(0.24, 0.0), (0.24, 0.0)], sleeps=[0.5, 0.0])
    quota.take_slot(None)
    assert len(taken) == 2 and clock.now == pytest.approx(taken[1])


def test_a_slow_clock_read_uses_up_the_slots_window(monkeypatch):
    """Codex N1 잔여 (2nd): the DB read its clock somewhere in a 0.4 s answer; the slot could
    have been at either end, more than the 0.12 s grace apart, so it is not used."""
    monkeypatch.setattr(settings, "api_football_per_minute", 250)
    clock = FakeClock()
    quota, taken = _scripted_quota(clock, [(0.24, 0.0, 0.4), (0.24, 0.0, 0.01)])
    quota.take_slot(None)
    assert len(taken) == 2 and clock.now == pytest.approx(taken[1])


def test_a_page_wait_covers_every_retry(monkeypatch):
    monkeypatch.setattr(settings, "api_football_per_minute", 250)
    clock = FakeClock()
    # The first slot expired while its commit took 3.5 s: no new slot after the 3 s.
    quota, taken = _scripted_quota(clock, [(2.0, 3.5), (0.0, 0.0)])
    with pytest.raises(QuotaDenied, match="within the page's wait"):
        quota.take_slot(3.0)
    assert len(taken) == 1
    # 2.5 s were spent; a new slot 2 s away would end past the 3 s, so it is refused too.
    quota, taken = _scripted_quota(clock, [(2.0, 2.5), (2.0, 0.0)])
    with pytest.raises(QuotaDenied, match="away"):
        quota.take_slot(3.0)
    assert len(taken) == 1


def test_a_slow_lock_answer_counts_against_the_page_wait(monkeypatch):
    """Codex N8: the row lock answered after 1.5 s and the slot is 2.5 s away; 1.5 s are left
    of the page's 3 s, so the slot is refused (not booked) and nothing waits for it."""
    monkeypatch.setattr(settings, "api_football_per_minute", 250)
    clock = FakeClock()
    quota, taken = _scripted_quota(clock, [(2.5, 0.0, 0.0, 1.5)])
    with pytest.raises(QuotaDenied, match="away"):
        quota.take_slot(3.0)
    assert taken == [] and clock.now == pytest.approx(101.5)


def test_a_page_that_wakes_after_its_deadline_does_not_send(monkeypatch):
    """Still inside the slot's window (latest 103.07) but past the page's 3 s (103.0)."""
    monkeypatch.setattr(settings, "api_football_per_minute", 250)
    clock = FakeClock()
    quota, _ = _scripted_quota(clock, [(2.95, 0.0)], sleeps=[0.1])
    with pytest.raises(QuotaDenied, match="within the page's wait"):
        quota.take_slot(3.0)


def test_a_page_whose_commit_answers_after_its_deadline_does_not_send(monkeypatch):
    monkeypatch.setattr(settings, "api_football_per_minute", 250)
    clock = FakeClock()
    quota, _ = _scripted_quota(clock, [(2.95, 0.1)])  # committed at 100.1, slot 102.95: ok
    assert quota.take_slot(3.0) == date(2026, 12, 4)
    clock = FakeClock()
    quota, _ = _scripted_quota(clock, [(0.5, 3.1)])  # the commit answered at 103.1
    with pytest.raises(QuotaDenied, match="within the page's wait"):
        quota.take_slot(3.0)


def test_seed_reads_the_provider_again_when_the_db_day_changes(monkeypatch):
    from types import SimpleNamespace

    from app.providers import api_quota
    from app.sync import api_quota as job
    from app.sync.registry import JobContext

    days = iter([date(2026, 12, 4), date(2026, 12, 5), date(2026, 12, 5), date(2026, 12, 5)])
    quota = MemoryQuota(today=lambda: next(days))
    monkeypatch.setattr(api_quota, "_default", quota)
    body = {"errors": [], "results": 1, "paging": {},
            "response": {"requests": {"current": 3, "limit_day": 7500}}}
    recorder = Recorder(httpx.Response(200, json=body), httpx.Response(200, json=body))
    ctx = JobContext(session=SimpleNamespace(), params={}, job="api_quota_seed")
    monkeypatch.setattr(ctx, "api_football", lambda: make_client(recorder))
    job.seed_api_quota(ctx)
    assert len(recorder.requests) == 2 and ctx.recorded["day"] == "2026-12-05"
    assert quota.used == {(date(2026, 12, 5), "total"): 3}


def test_slots_that_keep_expiring_send_nothing(monkeypatch):
    monkeypatch.setattr(settings, "api_football_per_minute", 250)
    clock = FakeClock()
    quota, _ = _scripted_quota(clock, [(0.0, 1.0)] * 3)
    with pytest.raises(QuotaUnavailable, match="kept expiring"):
        quota.take_slot(None)


def test_a_caller_deadline_stops_the_client_before_it_sends():
    quota = MemoryQuota(7000)
    recorder = Recorder(httpx.Response(200, json=OK_BODY))
    over = iter([False, True])  # passes before reserving, over once the slot came
    with make_client(recorder, quota=quota) as client:
        client.should_stop = lambda: next(over)
        with pytest.raises(ApiFootballStopped):
            client.get("/fixtures")
        with pytest.raises(ApiFootballStopped):
            client.get("/fixtures")  # stays stopped
    assert recorder.requests == [] and quota.total() == 1
