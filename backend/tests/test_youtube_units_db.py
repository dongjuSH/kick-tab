"""The shared YouTube unit count on Postgres (Codex 교차 검증 N4, 2026-12-14), in a schema of
its own: reservations commit in their own transactions, so the tests create a throw-away
schema, point UnitBudget at it and drop it afterwards. Opt-in like the API-Football budget."""

import os
import threading
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from app.services.youtube_units import DailyUnitsReached, UnitBudget, pacific_day

pytestmark = pytest.mark.skipif(
    os.environ.get("KICKTAB_DB_TESTS") != "1",
    reason="opt-in: set KICKTAB_DB_TESTS=1 (uses a throw-away schema on the dev database)",
)

DDL = """
CREATE TABLE {s}.youtube_units (
    day date PRIMARY KEY, used integer NOT NULL DEFAULT 0,
    refused integer NOT NULL DEFAULT 0, updated_at timestamptz NOT NULL DEFAULT now())
"""


@pytest.fixture
def table():
    from app.db.session import get_engine

    engine = get_engine()
    name = f"yt_units_test_{uuid.uuid4().hex[:10]}"
    with engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{name}"'))
        conn.execute(text(DDL.format(s=f'"{name}"')))
    try:
        yield f'"{name}".youtube_units'
    finally:
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{name}" CASCADE'))


def test_parallel_callers_never_pass_the_limit(table):
    budgets = [UnitBudget(limit=40, table=table) for _ in range(4)]
    refused = []

    def spend(budget):
        for _ in range(20):
            try:
                budget.reserve(1)
            except DailyUnitsReached:
                refused.append(1)

    threads = [threading.Thread(target=spend, args=(b,)) for b in budgets]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert budgets[0].used() == 40
    assert sum(b.reserved for b in budgets) == 40 and len(refused) == 40


def test_the_day_is_the_pacific_day_of_each_request(table):
    before = datetime(2026, 12, 15, 7, 59, tzinfo=UTC)  # 23:59 Pacific, Dec 14
    after = datetime(2026, 12, 15, 8, 1, tzinfo=UTC)  # 00:01 Pacific, Dec 15
    now = [before]
    budget = UnitBudget(limit=1, clock=lambda: now[0], table=table)
    budget.reserve(1)
    with pytest.raises(DailyUnitsReached):
        budget.reserve(1)
    now[0] = after  # one run crossing midnight: the next unit counts on the new day
    budget.reserve(1)
    assert pacific_day(before) != pacific_day(after)
    assert budget.used(before) == 1 and budget.used(after) == 1


def test_a_lower_stop_line_shares_the_same_count(table):
    hourly = UnitBudget(limit=10, table=table)
    backfill = UnitBudget(limit=6, table=table)
    for _ in range(5):
        hourly.reserve(1)
    backfill.reserve(1)
    with pytest.raises(DailyUnitsReached):
        backfill.reserve(1)  # 7 > the backfill's line of 6
    hourly.reserve(1)
    assert hourly.used() == 7
