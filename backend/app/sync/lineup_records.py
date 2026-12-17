"""lineup_team_records: season records of lineup teams outside the five leagues (04 lineup
stage 2, 2026-12-17), for the player window of the match detail only.

Every page of /players?team=&season= (about 2-3 a team). A team is read at once when it was
never stored, then once 48 hours after the job first sees a newly finished match; a team
season the provider has nothing for waits 30 days or for such a finish.

Limits: LINEUP_RECORDS_DAILY_LIMIT requests a UTC day, counted before each attempt in
`lineup_record_days` (retries, stopped and repeated runs included), inside the shared
'scheduled' budget line. A run that reaches a limit stops; the remaining teams stay due.

Scheduled runs need LINEUP_RECORDS_ENABLED. By hand, with the switch off as well:
    uv run python -m app.sync lineup_team_records team=600,603      these teams, due or not
    uv run python -m app.sync lineup_team_records all=1 [limit=50]  every due team
"""

import logging
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import settings
from app.db.session import get_engine
from app.providers import api_quota
from app.providers.api_football import (
    ApiFootballBudgetExceeded,
    ApiFootballBudgetUnavailable,
    ApiFootballClient,
    ApiFootballError,
)
from app.services.lineup_records import (
    DailyCapQuota,
    DayEnded,
    cap_left,
    due_teams,
    mark_lineup_team_failed,
    note_finishes,
    parse_lineup_team,
    save_lineup_team,
    target_teams,
    unseen_finishes,
)
from app.services.standings import IncompleteData
from app.services.team_detail import unsynced_leagues
from app.sync.reference import FATAL
from app.sync.registry import JobContext, JobPartialFailure, register_job

logger = logging.getLogger(__name__)


def _by_hand(params: Mapping[str, Any]) -> bool:
    return params.get("team") is not None or str(params.get("all", "")) == "1"


def _precheck(session: Session, params: Mapping[str, Any]) -> bool:
    if _by_hand(params):
        return True
    if not settings.lineup_records_enabled:
        return False
    if unsynced_leagues(session):
        return True  # the run says why it cannot tell the targets
    now, season = datetime.now(UTC), settings.current_season
    targets = target_teams(session, season)
    if unseen_finishes(session, season, targets):
        return True
    return bool(due_teams(session, season, targets, now)) and cap_left(session, now) > 0


def _pages(client: ApiFootballClient, team: int, season: int) -> list[dict[str, Any]]:
    params = {"team": team, "season": season}
    first = client.get("/players", {**params, "page": 1})
    pages = [{"response": first.response, "paging": first.paging}]
    for page in range(2, int((first.paging or {}).get("total") or 0) + 1):
        result = client.get("/players", {**params, "page": page})
        pages.append({"response": result.response, "paging": result.paging})
    return pages


@register_job(
    "lineup_team_records",
    description="Season records of lineup teams outside the five leagues (/players?team=&season=)",
    # 11:37 and 17:37 KST: off the hour and outside the 14:00-16:30 jobs. Twice, so that the
    # 48 hours after a finish are not missed by a whole day when a run starts seconds earlier.
    schedule={"trigger": "cron", "hour": "2,8", "minute": 37},
    precheck=_precheck,
)
def sync_lineup_team_records(ctx: JobContext) -> None:
    session, params, season = ctx.session, ctx.params, settings.current_season
    missing = unsynced_leagues(session)
    if missing:
        # Without a league's team list its clubs would look like outside teams.
        raise JobPartialFailure(f"Team lists not collected: {', '.join(map(str, missing))}")
    targets = target_teams(session, season)
    note_finishes(session, season, targets, datetime.now(UTC))
    session.commit()

    if params.get("team") is not None:
        teams = list(dict.fromkeys(int(part) for part in str(params["team"]).split(",")))
        unknown = [team for team in teams if team not in targets]
        if unknown:
            raise JobPartialFailure(f"Not a target team: {', '.join(map(str, unknown))}")
    else:
        teams = due_teams(session, season, targets, datetime.now(UTC))
    if params.get("limit") is not None:
        teams = teams[: int(params["limit"])]
    ctx.recorded["targets"] = len(teams)

    quota = DailyCapQuota(
        api_quota.default_quota(), get_engine, settings.lineup_records_daily_limit
    )
    client = ctx.api_football(quota=quota)
    guard = client.before_request

    def before_request() -> None:
        guard()
        quota.check_day()  # last, right before the request leaves

    client.before_request = before_request
    failed: list[str] = []
    saved, stopped = 0, None
    for team in teams:
        try:
            lines = parse_lineup_team(_pages(client, team, season), team, season)
            save_lineup_team(session, team, season, lines, targets[team], datetime.now(UTC))
            session.commit()
            saved += 1
            continue
        except (*FATAL, ApiFootballBudgetUnavailable) as exc:
            # Nothing is wrong with this team: it stays due, like the ones after it.
            session.rollback()
            stopped = exc
            break
        except IncompleteData as exc:
            reason = f"IncompleteData: {exc}"
        except (ApiFootballError, SQLAlchemyError) as exc:
            reason = type(exc).__name__
        session.rollback()
        mark_lineup_team_failed(session, team, season, datetime.now(UTC), reason)
        session.commit()
        failed.append(f"team:{team}")
        logger.warning("lineup_team_records %s failed: %s", team, reason)
    left = len(teams) - saved - len(failed)
    ctx.recorded.update({"saved": saved, "left": left})
    logger.info("lineup_team_records: %s saved, %s failed, %s left", saved, len(failed), left)
    # Reaching the own daily limit or the end of its day is the plan (the next run goes on),
    # any other stop is reported.
    planned = isinstance(stopped, DayEnded) or (
        isinstance(stopped, ApiFootballBudgetExceeded) and cap_left(session, datetime.now(UTC)) == 0
    )
    if stopped is not None and not planned:
        failed.append(f"stopped:{type(stopped).__name__} ({left} left)")
    if failed:
        raise JobPartialFailure(
            f"Failed: {', '.join(failed[:40])}"
            + (f" (+{len(failed) - 40})" if len(failed) > 40 else "")
        )
