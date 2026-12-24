"""Korean names, step 1: full names from /players/profiles (chat 01, guide §3.2 ⑥).

    uv run python -m app.sync player_profiles tier=1 [limit=500] [player=276] [recheck=1]

One request per player (`app.services.name_ko.profile_targets`), in the shared API-Football
budget ('scheduled'). Manual for now: the backlog (about 5,300 players on 2026-12-10) is read
over several days with `limit`; a run stopped midway is resumed by running it again (a read
player is not asked again). A failed lookup is asked again next run. A fatal provider stop
(auth, quota, budget) ends the run after keeping what was saved.

Step 2, `player_names_wikidata`: Korean labels of the players' Wikidata items.
Step 3, `player_names_ai`: Gemini transliteration (Batch API), one round per tier.
"""

import json
import logging
import math
import secrets
import time
from collections import Counter
from datetime import UTC, date, datetime, timedelta

from google.genai import types
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.config import settings
from app.models.fixture import Fixture
from app.models.match_detail import FixtureDetail
from app.models.name_ko import PlayerName, PlayerNameBatch
from app.models.reference import Competition
from app.providers.api_football import ApiFootballError
from app.providers.gemini_batch import (
    ANSWERED_STATES,
    TERMINAL_STATES,
    GeminiBatches,
    state_of,
)
from app.services.coach_names import (
    checked_coach_answers,
    coach_prompt,
    name_key,
    save_ai_coach,
)
from app.services.match_detail import (
    LINEUP_SCREEN_STATUSES,
    coach_korean,
    fill_event_ids,
    shown_lineup_coaches,
    stored_coach_words,
)
from app.services.name_ko import (
    _HANGUL,
    AI_MODEL,
    AI_THINKING,
    MAX_NAME_CHARS,
    MAX_NAME_WORDS,
    NAMES_FROM,
    PROMPT_VERSION,
    TIERS,
    AiAnswer,
    TeamAnswer,
    add_missing_players,
    ai_cost,
    ai_prompt,
    ai_targets,
    checked_answers,
    checked_team_answers,
    korean_label,
    last_seen_matches,
    new_players,
    parse_ai_text,
    parse_profile,
    parse_team_text,
    profile_targets,
    remember_item,
    save_ai_name,
    save_profile,
    save_team_name,
    save_wikidata_name,
    team_prompt,
    team_targets,
    wikidata_targets,
)
from app.services.player_photos import (
    DATES_PER_QUERY,
    QIDS_PER_QUERY,
    ItemNames,
    Wikimedia,
    WikimediaError,
    match_player,
)
from app.services.standings import IncompleteData
from app.sync.fixtures import IDS_PER_REQUEST
from app.sync.player_photos import SPARQL_INTERVAL
from app.sync.reference import FATAL
from app.sync.registry import JobContext, JobPartialFailure, register_job

logger = logging.getLogger(__name__)


def _tiers(value: object) -> tuple[int, ...]:
    if value is None:
        return TIERS
    tiers = tuple(int(part) for part in str(value).split(","))
    if not tiers or any(t not in TIERS for t in tiers):
        raise ValueError(f"tier= takes {', '.join(map(str, TIERS))} (comma separated)")
    return tiers


@register_job(
    "player_profiles",
    description="Full names and birth dates of shown players from /players/profiles (1/player)",
)
def sync_player_profiles(ctx: JobContext, *, without_name_row: bool = False) -> None:
    session = ctx.session
    params = ctx.params
    player = int(params["player"]) if params.get("player") is not None else None
    recheck = str(params.get("recheck", "")).lower() in ("1", "true", "yes")
    targets = profile_targets(
        session, _tiers(params.get("tier")), player, recheck, without_name_row=without_name_row,
    )
    if params.get("limit") is not None:
        targets = targets[: int(params["limit"])]
    ctx.recorded["targets"] = len(targets)
    if not targets:
        ctx.recorded["saved"] = 0
        return
    client = ctx.api_football()
    failed: list[str] = []
    saved = 0
    for target in targets:
        try:
            result = client.get("/players/profiles", {"player": target.player_id})
            profile = parse_profile(result.response, target.player_id)
        except FATAL as exc:
            failed.append(f"stopped:{type(exc).__name__}")
            break
        except (ApiFootballError, IncompleteData) as exc:
            failed.append(f"profile:{target.player_id}:{type(exc).__name__}")
            continue
        if save_profile(session, target, profile, datetime.now(UTC)):
            saved += 1
        else:
            failed.append(f"profile:{target.player_id}:no_name")
        session.commit()
    ctx.recorded["saved"] = saved
    logger.info("player_profiles: %s targets, %s saved, %s failed",
                len(targets), saved, len(failed))
    if failed:
        raise JobPartialFailure(f"Failed: {', '.join(failed[:40])}" + (
            f" (+{len(failed) - 40})" if len(failed) > 40 else ""
        ))


# ------------------------------------------------- step 2: Wikidata Korean labels (2026-12-12)


# WDQS answered 502 after 24 label queries 10 s apart (2026-12-12): a server error (5xx) is
# asked once more after this pause; a refusal (4xx, e.g. 429) is not.
SERVER_ERROR_PAUSE = 60.0
# Birth-date queries (~3 MB answers) were refused with 429 after about 25 queries 10 s apart,
# and again 30 s apart (2026-12-12): they wait longer than the label queries.
MATCH_INTERVAL = 60.0
# Names saved this recently are not asked again, so a stopped run resumes where it ended.
FRESH = timedelta(hours=12)


def _ask(call, argument):
    try:
        return call(argument)
    except WikimediaError as exc:
        if "HTTP 5" not in str(exc):
            raise
    time.sleep(SERVER_ERROR_PAUSE)
    return call(argument)


def _chunks(items: list, size: int) -> list[list]:
    return [items[i : i + size] for i in range(0, len(items), size)]


@register_job(
    "player_names_wikidata",
    description="Korean names of shown players from their Wikidata items (birth-date match)",
)
def sync_player_names_wikidata(ctx: JobContext, wikimedia: Wikimedia | None = None) -> None:
    """    uv run python -m app.sync player_names_wikidata [match=0] [limit=400] [from=1992-01-31]

    Players without an item are matched first by birth date and name (DATES_PER_QUERY dates
    per query, MATCH_INTERVAL apart; `limit`: at most this many dates' players; `from`: dates
    from this day on, to resume a stopped run; `match=0`: skip matching), then the
    Korean label of every item is read (QIDS_PER_QUERY per query; names saved within FRESH
    are skipped, so a stopped run resumes). One WDQS query every SPARQL_INTERVAL seconds; a
    server error is asked once more after SERVER_ERROR_PAUSE. A refusal or a cut answer ends
    matching; the labels of the items found so far are still read and saved, and the run ends
    as a partial failure.
    """
    session = ctx.session
    params = ctx.params
    own = wikimedia is None
    client = wikimedia or Wikimedia()
    if own:
        client.before_request = ctx.guard
    failed: list[str] = []
    try:
        only = new_players(session, datetime.now(UTC) - NEW_WINDOW) if str(
            params.get("new", "")) in ("1", "true", "yes") else None
        items, to_match = wikidata_targets(session, only)
        profiles = {i: (name, first) for i, name, first in session.execute(text(
            "SELECT id, name, firstname FROM players WHERE id = ANY(:ids)"
        ), {"ids": list(items) + [t.player_id for t in to_match]})}
        matched = 0
        if str(params.get("match", "1")) != "0":
            by_date: dict = {}
            for target in to_match:
                by_date.setdefault(target.birth_date, []).append(target)
            dates = sorted(by_date)
            if params.get("from") is not None:
                start = date.fromisoformat(str(params["from"]))
                dates = [d for d in dates if d >= start]
            if params.get("limit") is not None:
                dates = dates[: int(params["limit"])]
            for index, chunk in enumerate(_chunks(dates, DATES_PER_QUERY)):
                if index:
                    time.sleep(MATCH_INTERVAL)
                try:
                    found = _ask(client.candidates, chunk)
                except WikimediaError as exc:
                    failed.append(f"match:{chunk[0]}:{exc}")
                    break
                for day in chunk:
                    for target in by_date[day]:
                        result, item = match_player(target.names, found.get(day, {}).values())
                        if result == "matched" and item is not None:
                            items[target.player_id] = item.qid
                            matched += 1
        labelled = kept = 0
        fresh = set(session.scalars(text(
            "SELECT player_id FROM player_names WHERE source = 'wikidata' AND updated_at > :t"
        ), {"t": datetime.now(UTC) - FRESH}))
        by_qid: dict[str, list[int]] = {}
        for player_id, qid in items.items():
            if player_id in fresh:
                continue
            by_qid.setdefault(qid, []).append(player_id)
        for chunk in _chunks(sorted(by_qid), QIDS_PER_QUERY):
            time.sleep(SPARQL_INTERVAL)
            try:
                found_names = _ask(client.item_names, chunk)
            except WikimediaError as exc:
                failed.append(f"names:{chunk[0]}:{exc}")
                break
            now = datetime.now(UTC)
            for qid in chunk:
                label = korean_label((found_names.get(qid) or ItemNames()).label)
                for player_id in by_qid[qid]:
                    name, first = profiles[player_id]
                    if label is None:
                        remember_item(session, player_id, name, qid, now)
                    elif save_wikidata_name(session, player_id, name, qid, label, now, first):
                        labelled += 1
                    else:
                        kept += 1
            session.commit()
        ctx.recorded.update({
            "matched": matched, "items": len(items), "labelled": labelled, "kept": kept,
            "wikimedia_requests": client.requests,
        })
        ctx.other_api_requests += client.requests
        logger.info("player_names_wikidata: %s matched, %s items, %s labelled, %s kept",
                    matched, len(items), labelled, kept)
    finally:
        if own:
            client.close()
    if failed:
        raise JobPartialFailure(f"Failed: {', '.join(failed)}")


# ------------------------------------------- step 3: AI transliteration (Gemini, 2026-12-12)

AI_BATCH = 50
# Output + thinking per request; a cut answer (not STOP) is never stored.
MAX_OUTPUT_TOKENS = 8000
# Measured on the first batch of round 2 (2026-12-12): (1,646 output + 3,419 thinking) / 50.
EXPECTED_OUTPUT_PER_PLAYER = 101
# Expected input only (7,659 prompt characters were 3,266 tokens); never used for the cap.
CHARS_PER_TOKEN = 2
# Input upper bound per request (Codex 검토 2026-12-12: characters / 2 is no bound): a token
# covers at least one byte of the text, so the prompt's UTF-8 bytes bound its tokens; the
# response schema twice over and a fixed margin cover how the request is wrapped.
SCHEMA_BYTES = max(len(json.dumps(m.model_json_schema()).encode())
                   for m in (AiAnswer, TeamAnswer))
REQUEST_MARGIN_TOKENS = 500
BATCH_PREFIX = "kicktab-names"


def _prompt(chunk: list[dict], kind: str) -> str:
    if kind == "coach":
        return coach_prompt(chunk)
    return team_prompt(chunk) if kind == "team" else ai_prompt(chunk)


def _ai_request(chunk: list[dict], tier: int, key: str,
                kind: str = "player") -> types.InlinedRequest:
    return types.InlinedRequest(
        contents=_prompt(chunk, kind),
        metadata={"key": key, "ids": ",".join(str(p["id"]) for p in chunk),
                  "round": str(tier), "kind": kind},
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_json_schema=(TeamAnswer if kind == "team"
                                  else AiAnswer).model_json_schema(),  # coaches: AiAnswer
            temperature=0.2,
            max_output_tokens=MAX_OUTPUT_TOKENS,
            thinking_config=types.ThinkingConfig(
                thinking_level=types.ThinkingLevel(AI_THINKING.upper())),
        ),
    )


def request_bounds(chunk: list[dict], kind: str = "player") -> tuple[float, float]:
    """(expected, reserved) Batch cost in USD of one request. Reserved = input upper bound +
    the output cap, assuming the cap holds thinking too (checked after each job: a response
    above it stops further submissions)."""
    prompt = _prompt(chunk, kind)
    expected = ai_cost({"input": len(prompt) // CHARS_PER_TOKEN,
                        "output": EXPECTED_OUTPUT_PER_PLAYER * len(chunk)})
    reserved = ai_cost({
        "input": len(prompt.encode()) + 2 * SCHEMA_BYTES + REQUEST_MARGIN_TOKENS,
        "output": MAX_OUTPUT_TOKENS,
    })
    return expected, reserved


def ai_estimate(chunks: list[list[dict]]) -> tuple[float, float]:
    bounds = [request_bounds(c) for c in chunks]
    return sum(b[0] for b in bounds), sum(b[1] for b in bounds)


def _budget(value: object) -> float:
    try:
        budget = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        budget = math.nan
    if not math.isfinite(budget) or budget <= 0:
        raise ValueError("max_usd= takes a positive number (the round's total budget)")
    return budget


def _usd_up(value: float) -> float:
    """Round a cost up to the ledger's 4 decimals (never under-count)."""
    return math.ceil(round(value * 10_000, 6)) / 10_000


# A submission may be abandoned only this long after it was written: an accepted job is
# listed within minutes, so absence for a day is the best evidence the API gives that it was
# never accepted. Its reserve still counts against the round, and if it shows up later it is
# linked back and collected (Codex 검토 2026-12-12).
ABANDON_AFTER = timedelta(hours=24)


def round_spent(session, tier: int, month_start: datetime | None = None) -> float:
    """What the round has used or may have used: measured cost + the reserve held for requests
    whose billing is unknown, for settled jobs; the whole reserve of open and abandoned ones.
    With `month_start` (the monthly round): every job submitted this month, every job not
    settled (whenever submitted) and every job settled or changed this month — a job sent on
    the 30th and processed on the 1st counts in both months (the provider's billing month is
    not known to us)."""
    return float(session.scalar(text("""
        SELECT COALESCE(SUM(CASE
            WHEN state = 'settled'
                THEN cost_usd + COALESCE((result->>'held_usd')::numeric, 0)
            ELSE reserved_usd END), 0)
        FROM player_name_batches
        WHERE round = :tier AND (CAST(:since AS timestamptz) IS NULL
              OR created_at >= :since OR updated_at >= :since OR state <> 'settled')
    """), {"tier": tier, "since": month_start}))


def month_start(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _reconcile(session, client: GeminiBatches) -> list[str]:
    """Match the provider's jobs of ours with the ledger. A submission whose create answer was
    lost, or one abandoned that shows up after all, is linked to its job and collected.
    Returns what blocks submitting: submissions still not found, display names listed more
    than once, and provider jobs the ledger does not know."""
    listed = list(client.jobs(BATCH_PREFIX))
    by_display: dict[str, list] = {}
    for job in listed:
        by_display.setdefault(job.display_name, []).append(job)
    rows = {r.display_name: r for r in session.scalars(select(PlayerNameBatch)).all()}
    linked = {r.batch_name for r in rows.values() if r.batch_name}
    blocking = []
    now = datetime.now(UTC)
    for name, jobs in by_display.items():
        row = rows.get(name)
        if len(jobs) > 1:
            blocking.append(f"{name} listed {len(jobs)} times")
        elif row is None:
            blocking.append(f"{jobs[0].name} not in the ledger")
        elif row.state in ("submitting", "abandoned"):
            row.batch_name, row.state, row.updated_at = jobs[0].name, "submitted", now
            linked.add(jobs[0].name)
        elif row.batch_name != jobs[0].name:
            blocking.append(f"{name} is {jobs[0].name} at the provider, {row.batch_name} here")
    for row in rows.values():
        if row.state == "submitting" and row.display_name not in by_display:
            blocking.append(f"{row.display_name} submission answer lost")
    session.commit()
    return blocking


@register_job(
    "player_names_ai",
    description="Korean names of shown players without one, transliterated by Gemini (Batch)",
)
def sync_player_names_ai(ctx: JobContext, batches: GeminiBatches | None = None) -> None:
    """    uv run python -m app.sync player_names_ai approve=1 round=7 players=1,2 max_usd=0.10
    uv run python -m app.sync player_names_ai round=7
    uv run python -m app.sync player_names_ai collect=1
    uv run python -m app.sync player_names_ai abandon=<display name>
    uv run python -m app.sync player_names_ai confirm=<display name>

    Approve: record the approved ids, kind and total budget for a new one-off round, without
    contacting Gemini. Submit: read that approval and send one batch, AI_BATCH per request.
    The total budget includes settled cost, the reserve still held for requests
    of unknown billing, the reserve of open and abandoned jobs, plus the new job's reserve must
    fit. The submission is written to `player_name_batches` and committed before the job is
    created, so a lost answer is never sent again. Refused while: a submission is not found at
    the provider, a job is not collected, the provider lists a job the ledger does not match,
    a settled job has unconfirmed gaps (missing responses, unknown usage, duplicate answers),
    or any response went over MAX_OUTPUT_TOKENS (the cap would not hold; code change needed).
    Collect: each finished job is settled in one transaction with the names it stores. Only a
    complete answer (STOP) that passes the checks is stored; the other players stay without a
    row and go into the next submission.
    Abandon: a submission not listed at the provider ABANDON_AFTER after it was written.
    Confirm: the operator checked a settled job's gaps against AI Studio billing; its held
    reserve keeps counting, but it no longer blocks submitting.
    """
    if "approved_submission" in ctx.params:
        raise ValueError("approved_submission is reserved for the recorded approval")
    if "approve" in ctx.params:
        if str(ctx.params["approve"]) not in ("1", "true", "yes"):
            raise ValueError("approve= takes 1")
        _approve_submission(ctx)
        return
    own = batches is None
    client = batches or GeminiBatches(settings.gemini_api_key)
    try:
        if ctx.params.get("abandon"):
            _abandon(ctx, client, str(ctx.params["abandon"]))
        elif ctx.params.get("confirm"):
            _confirm(ctx, str(ctx.params["confirm"]))
        elif str(ctx.params.get("collect", "")) in ("1", "true", "yes"):
            _collect(ctx, client)
        else:
            _submit(ctx, client)
    finally:
        if own:
            client.close()


def _abandon(ctx: JobContext, client: GeminiBatches, display_name: str) -> None:
    session = ctx.session
    _reconcile(session, client)  # links it instead, if listed now
    row = session.get(PlayerNameBatch, display_name)
    if row is None or row.state != "submitting":
        raise ValueError(f"{display_name} is not a submission waiting for reconciliation")
    if datetime.now(UTC) - row.created_at < ABANDON_AFTER:
        raise JobPartialFailure(
            f"{display_name} was written {row.created_at:%Y-%m-%d %H:%M} UTC: wait"
            f" {ABANDON_AFTER} before abandoning")
    row.state, row.updated_at = "abandoned", datetime.now(UTC)
    session.commit()
    ctx.recorded["abandoned"] = display_name


def _confirm(ctx: JobContext, display_name: str) -> None:
    session = ctx.session
    row = session.get(PlayerNameBatch, display_name)
    if row is None or row.state != "settled" or not (row.result or {}).get("needs_check"):
        raise ValueError(f"{display_name} is not a settled job waiting for a check")
    row.result = {**row.result, "confirmed_at": datetime.now(UTC).isoformat()}
    row.updated_at = datetime.now(UTC)
    session.commit()
    ctx.recorded["confirmed"] = display_name


def _approved_players(value: str | None) -> set[int]:
    """`players=1,2,3`: the ids a one-off round was approved for (required)."""
    ids = {int(v) for v in (value or "").split(",") if v.strip()}
    if not ids or min(ids) <= 0:
        raise ValueError("players=<id,id,...> is required: a one-off round sends only the"
                         " approved players")
    return ids


def _recorded_approval(session, tier: int) -> dict | None:
    return session.scalar(text("""
        SELECT params->'approved_submission' FROM sync_runs
        WHERE job = 'player_names_ai' AND status = 'succeeded'
          AND jsonb_typeof(params->'approved_submission') = 'object'
          AND params->'approved_submission'->>'round' = :tier
        ORDER BY id
        LIMIT 1
    """), {"tier": str(tier)})


def _approve_submission(ctx: JobContext) -> None:
    """Record a separately approved scope and budget in the successful run record."""
    tier = int(ctx.params["round"])
    if tier <= CLEANUP_ROUND:
        raise ValueError("Only a new one-off round can be approved")
    if any(key in ctx.params for key in ("since", "limit", "collect", "abandon", "confirm")):
        raise ValueError("Approval takes round=, players=, max_usd= and optional teams=1")
    if _recorded_approval(ctx.session, tier) is not None or ctx.session.scalar(
        select(PlayerNameBatch.display_name).where(PlayerNameBatch.round == tier).limit(1)
    ) is not None:
        raise ValueError(f"round={tier} already has an approval or submission")
    kind = "team" if str(ctx.params.get("teams", "")) in ("1", "true", "yes") else "player"
    ctx.recorded["approved_submission"] = {
        "round": tier,
        "kind": kind,
        "ids": sorted(_approved_players(ctx.params.get("players"))),
        "max_usd": _budget(ctx.params.get("max_usd")),
    }


def _submit(ctx: JobContext, client: GeminiBatches) -> None:
    session = ctx.session
    tier = int(ctx.params["round"])
    if tier in CLOSED_ROUNDS:
        raise ValueError(f"round={tier} is closed (finished 2026-12-10~12); a new one-off round"
                         f" takes a number from {CLEANUP_ROUND + 1}, once")
    if tier < 1:
        raise ValueError("round= takes a positive number")
    monthly = tier == DAILY_ROUND
    if monthly:
        # The monthly round's budget, month and targets are fixed in code: a manual run follows
        # the same rules as the daily one (Codex 2026-12-12).
        given = sorted(k for k in ("max_usd", "since", "teams", "limit", "players")
                       if ctx.params.get(k) is not None)
        if given:
            raise ValueError(f"round={DAILY_ROUND} takes no {', '.join(given)}: its budget"
                             f" (${DAILY_MONTHLY_USD:.2f} a month) and targets are fixed")
        max_usd, since = DAILY_MONTHLY_USD, month_start(datetime.now(UTC))
    else:
        if any(key in ctx.params for key in ("since", "limit")):
            raise ValueError("since= and limit= are not submission parameters")
        approval = _recorded_approval(session, tier)
        if approval is None:
            raise ValueError(f"round={tier} has no recorded approval")
        approved = set(approval["ids"])
        kind = approval["kind"]
        max_usd, since = _budget(approval["max_usd"]), None
        if ("players" in ctx.params and _approved_players(ctx.params["players"]) != approved
                or "max_usd" in ctx.params and _budget(ctx.params["max_usd"]) != max_usd
                or "teams" in ctx.params and
                (str(ctx.params["teams"]) in ("1", "true", "yes")) != (kind == "team")):
            raise ValueError(f"round={tier} submission does not match its recorded approval")
    blocking = _reconcile(session, client)
    if blocking:
        raise JobPartialFailure(
            f"Ledger and provider disagree: {'; '.join(blocking)} — check AI Studio; collect=1"
            " picks up a job once listed, abandon=<name> a day later if it never was")
    open_jobs = session.scalars(select(PlayerNameBatch.display_name).where(
        PlayerNameBatch.state == "submitted")).all()
    if open_jobs:
        raise JobPartialFailure(
            f"Not collected yet: {', '.join(open_jobs)} — run player_names_ai collect=1 first")
    if session.scalar(text(
        "SELECT count(*) FROM player_name_batches"
        " WHERE COALESCE((result->>'over_cap')::int, 0) > 0"
    )):
        raise JobPartialFailure(
            "A response went over MAX_OUTPUT_TOKENS: the cost cap does not hold, nothing sent")
    unchecked = session.scalars(text(
        "SELECT display_name FROM player_name_batches"
        " WHERE (result->>'needs_check')::boolean AND NOT result ? 'confirmed_at'"
    )).all()
    if unchecked:
        raise JobPartialFailure(
            f"Settled with unconfirmed gaps: {', '.join(unchecked)} — check AI Studio billing,"
            " then confirm=<name>")

    if not monthly:
        # A one-off round is sent once, for the ids and the budget approved for it; a finished
        # round is never opened again (Codex 2026-12-12).
        used = session.scalars(select(PlayerNameBatch.display_name).where(
            PlayerNameBatch.round == tier, PlayerNameBatch.state != "abandoned")).all()
        if used:
            raise ValueError(f"round={tier} was already sent ({', '.join(used)}): a one-off"
                             " round is sent once — use a new number for a new approval")
    if monthly:
        kind = "player"
        asks = times_asked(session)
        waiting, stuck = split_unanswered(
            daily_targets(session, asks), lambda p: asks["player", p["id"]])
        targets = waiting[:DAILY_MAX_PLAYERS]
    elif kind == "team":
        targets = [target for target in team_targets(session) if target["id"] in approved]
    else:
        ctx.recorded["players_added"] = add_missing_players(
            session, datetime.now(UTC), only=approved)
        targets = [p for p in ai_targets(session) if p["id"] in approved]
    if not monthly:
        ctx.recorded["approved"] = len(approved)
    parts = [(kind, targets[i : i + AI_BATCH]) for i in range(0, len(targets), AI_BATCH)]
    if monthly:
        def coach_asks(coach: dict) -> int:
            return asks[coach_key(coach["id"], coach["name"])]

        all_coaches, stuck_coaches = split_unanswered(coach_targets(session), coach_asks)
        # Stable: the least asked first, the latest shown first among them.
        all_coaches.sort(key=coach_asks)
        if stuck or stuck_coaches:  # for the operator: `player_name_set` / the coach commands
            ctx.recorded["unanswered"] = {
                "players": [p["id"] for p in stuck],
                "coaches": [c["name"] for c in stuck_coaches]}
        coaches = all_coaches[:DAILY_MAX_COACHES]
        # What the month still allows: coaches first (few, and every match page shows two),
        # then as many players as fit. The rest waits for the next run.
        left = max_usd - round_spent(session, tier, since)
        coach_parts = within_budget(
            [("coach", coaches[i : i + AI_BATCH]) for i in range(0, len(coaches), AI_BATCH)],
            left)
        players = within_budget(parts, left - parts_reserve(coach_parts))
        if (waiting or all_coaches) and not (players or coach_parts):
            raise JobPartialFailure(
                f"Round {tier}: ${left:.4f} left of ${max_usd:.2f} this month, less than one"
                f" request: nothing submitted ({len(waiting)} players and {len(all_coaches)}"
                " coaches wait)")
        parts = players + coach_parts
        targets = [p for _, chunk in players for p in chunk]
        coaches = [c for _, chunk in coach_parts for c in chunk]
        ctx.recorded.update({"coaches": len(coaches),
                             "players_waiting": len(waiting) - len(targets),
                             "coaches_waiting": len(all_coaches) - len(coaches)})
    chunks = [c for _, c in parts]
    kinds = [k for k, _ in parts]
    bounds = [request_bounds(c, k) for k, c in parts]
    expected = sum(b[0] for b in bounds)
    reserved = _usd_up(sum(_usd_up(b[1]) for b in bounds))
    spent = round_spent(session, tier, since)
    ctx.recorded.update({"round": tier, "kind": kind, "players": len(targets),
                         "requests": len(chunks),
                         "expected_usd": round(expected, 4), "reserved_usd": reserved,
                         "round_spent_usd": round(spent, 4), "max_usd": max_usd})
    if not chunks:
        return
    if spent + reserved > max_usd:
        raise JobPartialFailure(
            f"Round {tier}: used ${spent:.4f} + reserve ${reserved:.4f} exceeds max_usd"
            f" ${max_usd:.2f}: nothing submitted")

    display_name = (f"{BATCH_PREFIX}-r{tier}-{datetime.now(UTC):%Y%m%dT%H%M%S}"
                    f"-{secrets.token_hex(3)}")
    keys = [f"{display_name}:{i}" for i in range(len(chunks))]
    row = PlayerNameBatch(
        display_name=display_name, round=tier, state="submitting",
        requests=[{"key": k, "kind": kd, "ids": [p["id"] for p in c],
                   "reserved_usd": _usd_up(b[1]),
                   # team and coach names live outside `players`: kept for saving
                   **({"names": {str(p["id"]): p["name"] for p in c}}
                      if kd in ("team", "coach") else {})}
                  for k, kd, c, b in zip(keys, kinds, chunks, bounds, strict=True)],
        players=len(targets), expected_usd=round(expected, 4), reserved_usd=reserved,
    )
    session.add(row)
    session.commit()  # the intent is kept before anything is sent
    ctx.recorded["display_name"] = display_name
    requests = [_ai_request(c, tier, k, kd)
                for c, k, kd in zip(chunks, keys, kinds, strict=True)]
    ctx.guard()
    ctx.other_api_requests += len(requests)
    job = client.create(AI_MODEL, requests, display_name)
    row.batch_name, row.state, row.updated_at = job.name, "submitted", datetime.now(UTC)
    session.commit()
    ctx.recorded["batch_job"] = job.name
    logger.info("player_names_ai: submitted %s (%s players, expected $%.2f, reserve $%.2f)",
                job.name, len(targets), expected, reserved)


def _reason(candidate) -> str:
    reason = candidate.finish_reason
    return str(getattr(reason, "value", reason))


def _usage(response) -> dict[str, int] | None:
    """Token counts of a response, or None when they cannot be trusted (missing, empty,
    negative): such a request keeps its reserve."""
    usage = getattr(response, "usage_metadata", None)
    if usage is None:
        return None
    used = {"input": usage.prompt_token_count, "output": usage.candidates_token_count,
            "thoughts": usage.thoughts_token_count or 0}
    if not used["input"] or used["output"] is None or min(used.values()) < 0:
        return None
    return used


def settle_batch(session, row: PlayerNameBatch, job, state: str) -> dict:
    """Store the checked answers of a finished job and settle it (the caller commits both
    together). Every request of the ledger is accounted for. A request whose billing cannot
    be known from the output (no response, an error, untrusted usage, answered more than
    once) keeps its reserve as `held_usd` and marks the job `needs_check`, which blocks the
    next submission until the operator confirms it against AI Studio."""
    responses = list((job.dest.inlined_responses if job.dest else None) or [])
    by_key: dict[str, list] = {}
    for item in responses:
        by_key.setdefault((item.metadata or {}).get("key"), []).append(item)
    keys = {req["key"] for req in row.requests}
    player_ids = [i for req in row.requests if req.get("kind", "player") == "player"
                  for i in req["ids"]]
    names_en, firstnames = {}, {}
    for player_id, name, first in session.execute(text(
            "SELECT id, name, firstname FROM players WHERE id = ANY(:ids)"),
            {"ids": player_ids}):
        names_en[player_id], firstnames[player_id] = name, first
    tokens = {"input": 0, "output": 0, "thoughts": 0}
    cost = held = 0.0
    out = {"job_state": state, "statuses": {}, "inserted": 0, "missing": 0, "no_response": 0,
           "request_errors": 0, "duplicates": 0, "not_stopped": 0, "refused": 0,
           "usage_unknown": 0, "over_cap": 0, "finish_reasons": {},
           "unmatched": sum(len(v) for k, v in by_key.items() if k not in keys)}
    # The cap check looks at every response, also duplicated and unmatched ones.
    for item in responses:
        used = _usage(item.response) if item.response is not None else None
        if used and used["output"] + used["thoughts"] > MAX_OUTPUT_TOKENS:
            out["over_cap"] += 1
    now = datetime.now(UTC)
    for req in row.requests:
        ids = req["ids"]
        items = by_key.get(req["key"], [])
        if len(items) != 1:
            out["no_response" if not items else "duplicates"] += 1
            out["missing"] += len(ids)
            held += req["reserved_usd"]
            continue
        item = items[0]
        if item.error or item.response is None:
            out["request_errors"] += 1
            out["missing"] += len(ids)
            held += req["reserved_usd"]
            continue
        used = _usage(item.response)
        if used is None:
            out["usage_unknown"] += 1
            held += req["reserved_usd"]
        else:
            for k, v in used.items():
                tokens[k] += v
            cost += ai_cost(used)
        reasons = [_reason(c) for c in item.response.candidates or []]
        for reason in reasons:
            out["finish_reasons"][reason] = out["finish_reasons"].get(reason, 0) + 1
        if reasons != ["STOP"] or (item.metadata or {}).get("ids") != ",".join(map(str, ids)):
            out["not_stopped"] += 1
            out["missing"] += len(ids)
            continue
        team = req.get("kind", "player") == "team"
        try:
            answer = (parse_team_text if team else parse_ai_text)(item.response.text or "")
        except (ValueError, ValidationError):
            out["refused"] += 1
            out["missing"] += len(ids)
            continue
        if req.get("kind") == "coach":
            usable = checked_coach_answers(ids, answer)
            out["missing"] += len(ids) - len(usable)
            names = {int(k): v for k, v in req["names"].items()}
            for coach_id, answer_item in usable.items():
                if coach_id not in names:
                    out["missing"] += 1
                    continue
                if save_ai_coach(session, coach_id if coach_id > 0 else None, names[coach_id],
                                 answer_item, row.round, now):
                    out["coaches_inserted"] = out.get("coaches_inserted", 0) + 1
            continue
        usable = (checked_team_answers if team else checked_answers)(ids, answer)
        out["missing"] += len(ids) - len(usable)
        names = ({int(k): v for k, v in req["names"].items()} if team else names_en)
        save = save_team_name if team else save_ai_name
        for subject_id, answer_item in usable.items():
            if subject_id not in names:
                out["missing"] += 1
                continue
            extra = {} if team else {"firstname": firstnames.get(subject_id)}
            status = save(session, subject_id, names[subject_id], answer_item, row.round, now,
                          **extra)
            if status == "refused":  # broke a registered-name rule: no row, a gap (Codex)
                out["rule_refused"] = out.get("rule_refused", 0) + 1
                out["missing"] += 1
            elif status is not None:
                out["inserted"] += 1
                out["statuses"][status] = out["statuses"].get(status, 0) + 1
    out["held_usd"] = _usd_up(held)
    out["needs_check"] = bool(held or out["unmatched"] or out["over_cap"])
    row.state, row.cost_usd, row.tokens, row.result = "settled", _usd_up(cost), tokens, out
    row.updated_at = now
    return out


def _collect(ctx: JobContext, client: GeminiBatches) -> None:
    session = ctx.session
    blocking = _reconcile(session, client)
    rows = session.scalars(select(PlayerNameBatch).where(
        PlayerNameBatch.state == "submitted").order_by(PlayerNameBatch.created_at)).all()
    totals = {"input": 0, "output": 0, "thoughts": 0}
    summary: dict[str, float] = {}
    cost = 0.0
    collected, pending, needs_check = [], [], []
    for row in rows:
        job = client.get(row.batch_name)
        state = state_of(job)
        if state not in TERMINAL_STATES:
            pending.append(row.display_name)
            continue
        if state not in ANSWERED_STATES:
            logger.warning("player_names_ai: %s ended %s", row.batch_name, state)
        try:
            out = settle_batch(session, row, job, state)
            session.commit()  # names and the settlement together
        except Exception:
            session.rollback()
            raise
        collected.append(row.display_name)
        if out["needs_check"]:
            needs_check.append(row.display_name)
        cost += float(row.cost_usd or 0)
        for k in totals:
            totals[k] += row.tokens[k]
        for k, v in out.items():
            if isinstance(v, int | float) and not isinstance(v, bool):
                summary[k] = summary.get(k, 0) + v
            elif k == "statuses":
                for s, n in v.items():
                    summary[f"status_{s}"] = summary.get(f"status_{s}", 0) + n
    ctx.recorded.update({"collected": collected, "pending": pending, "blocking": blocking,
                         "needs_check": needs_check, "tokens": totals,
                         "cost_usd": round(cost, 4), **summary,
                         "model": AI_MODEL, "prompt_version": PROMPT_VERSION})
    logger.info("player_names_ai collect: %s", ctx.recorded)
    if blocking or needs_check or summary.get("missing"):
        raise JobPartialFailure(
            f"Collected with gaps: missing {int(summary.get('missing', 0))} players"
            + (f"; to check: {', '.join(needs_check)}" if needs_check else "")
            + (f"; {'; '.join(blocking)}" if blocking else "")
            + " — missing players go into the next submission")


# ------------------------------------------- timeline player ids (⑥, 2026-12-12)


@register_job(
    "fixture_event_ids",
    description="Re-read stored timelines once to keep the provider player ids (1 request per 20)",
)
def sync_fixture_event_ids(ctx: JobContext) -> None:
    """    uv run python -m app.sync fixture_event_ids [limit=200]

    Timelines stored before the ids were kept (and by servers still running older code) name
    players by text only. Each such match is read again with `/fixtures?ids=` (20 matches per
    request, 'scheduled' budget step) and only the empty `player_id`·`assist_id` of its stored
    events are filled, when the answer pairs one-to-one with them (`fill_event_ids`). Nothing
    else is written: the fixture row, lineups, ratings and statistics stay as stored, and an
    empty, missing or mismatching answer leaves the match as it was.
    """
    session = ctx.session
    targets = list(session.scalars(text("""
        SELECT DISTINCT fixture_id FROM fixture_events
        WHERE (player_name IS NOT NULL AND player_id IS NULL)
           OR (assist_name IS NOT NULL AND assist_id IS NULL)
        ORDER BY fixture_id
    """)))
    if ctx.params.get("limit") is not None:
        targets = targets[: int(ctx.params["limit"])]
    client = ctx.api_football()
    outcome: dict[str, int] = {}
    failed: list[int] = []
    for i in range(0, len(targets), IDS_PER_REQUEST):
        chunk = targets[i : i + IDS_PER_REQUEST]
        try:
            result = client.get("/fixtures", {"ids": "-".join(map(str, chunk)),
                                              "timezone": "UTC"})
        except ApiFootballError as exc:
            logger.warning("fixture_event_ids failed: %s", type(exc).__name__)
            failed += chunk
            if isinstance(exc, FATAL):
                break
            continue
        answers: dict[int, list[dict]] = {}
        for item in result.response or []:
            fixture_id = (item.get("fixture") or {}).get("id")
            if fixture_id in chunk:
                answers.setdefault(fixture_id, []).append(item)
        for fixture_id in chunk:
            items = answers.get(fixture_id, [])
            if len(items) != 1:
                key = "missing" if not items else "duplicate"
            else:
                key = fill_event_ids(session, fixture_id, items[0].get("events") or [])
            outcome[key] = outcome.get(key, 0) + 1
        session.commit()
    still = session.scalar(text(
        "SELECT count(DISTINCT fixture_id) FROM fixture_events"
        " WHERE player_name IS NOT NULL AND player_id IS NULL AND fixture_id = ANY(:ids)"
    ), {"ids": targets})
    ctx.recorded.update({"targets": len(targets), "outcome": outcome, "failed": len(failed),
                         "still_without_ids": still})
    if failed:
        raise JobPartialFailure(f"Failed fixtures: {', '.join(map(str, failed[:50]))}")


# ------------------------------------------- daily run for new players (2026-12-12)

# Ledger round and `player_names.ai_round` of the daily run.
DAILY_ROUND = 4
# One-off round for the shown players still without a row on 2026-12-12 (initials-only and
# lineup-only players), kept apart from the monthly round's budget.
CLEANUP_ROUND = 5
# One-off rounds already finished (1-3 the tiers, 5 the clean-up; round 1 went as standard
# requests, so it is not in the ledger): never sent again.
CLOSED_ROUNDS = (*TIERS, CLEANUP_ROUND)
# A player counts as new for Wikidata when its profile was read this recently (two days: a
# missed day is still covered).
NEW_WINDOW = timedelta(days=2)
DAILY_PROFILES = 300
# Birth dates matched per day: 10 WDQS queries, MATCH_INTERVAL apart (refused after ~25).
DAILY_MATCH_DATES = 400
# User decision 2026-12-12: AI spends only on new players without a Korean name, at most
# this much per calendar month (UTC): settled cost, held and open reserves included.
DAILY_MONTHLY_USD = 2.0
# Players and coaches sent in one day; the others wait for the next run (2026-12-24). Until then
# a day above the limit sent nothing, and five cup days in a row (316 to 618 new players) left
# every new name in Latin letters.
DAILY_MAX_PLAYERS = 300
DAILY_MAX_COACHES = 100


# A name the AI left without a usable answer is asked again in the next runs, this many times in
# all; then it is left to the operator (`unanswered` in the run record).
MAX_ASKS = 3


def coach_key(coach_id: int, name: str) -> tuple[str, object]:
    """A coach asked by name has only an id local to its request (negative)."""
    return ("coach", coach_id) if coach_id > 0 else ("coach_name", name_key(name))


def times_asked(session) -> Counter:
    """("player", id) / `coach_key` -> how often a submitted job asked for it. An abandoned job
    never reached the provider and does not count."""
    asks: Counter = Counter()
    for requests in session.scalars(select(PlayerNameBatch.requests).where(
            PlayerNameBatch.state != "abandoned")):
        for req in requests or []:
            kind = req.get("kind", "player")
            if kind == "player":
                asks.update(("player", i) for i in req["ids"])
            elif kind == "coach":
                asks.update(coach_key(int(i), name)
                            for i, name in (req.get("names") or {}).items())
    return asks


def split_unanswered(targets: list[dict], asks) -> tuple[list[dict], list[dict]]:
    """(to send, asked MAX_ASKS times without a name)."""
    return ([t for t in targets if asks(t) < MAX_ASKS],
            [t for t in targets if asks(t) >= MAX_ASKS])


def parts_reserve(parts: list[tuple[str, list[dict]]]) -> float:
    return sum(_usd_up(request_bounds(chunk, kind)[1]) for kind, chunk in parts)


def within_budget(
    parts: list[tuple[str, list[dict]]], left: float
) -> list[tuple[str, list[dict]]]:
    """The first requests whose reserves together stay within `left`."""
    count = 0
    while count < len(parts) and _usd_up(parts_reserve(parts[: count + 1])) <= left:
        count += 1
    return parts[:count]


def coach_targets(session) -> list[dict]:
    """Coaches shown without a Korean name, for the monthly round (2026-12-18). Every lineup
    the match screen shows (active competition, a state with lineups, fetched detail, a
    starting XI) is judged
    exactly as the screen judges it (`shown_lineup_coaches` + `coach_korean`:
    the same id rules, decoded names, nearby lineups and names kept by name — Codex N4): a
    coach left without a Korean name is asked by id when one is known, else by name with a
    negative id local to the request (saved by name). Team pages add their current coach by
    id. Latest first; each coach once."""
    stored = stored_coach_words(session)
    by_id: dict[int, dict] = {}
    by_name: dict[str, dict] = {}

    def add(found: dict, name: str, team: str | None) -> None:
        if team and team not in found["teams"]:
            found["teams"].append(team)

    # The match page opens fixtures of active competitions, reads a fetched detail only and
    # shows lineups in some match states only (Codex recommendation, 2026-12-18).
    fixtures = session.execute(
        select(Fixture, FixtureDetail.lineups)
        .join(FixtureDetail, FixtureDetail.fixture_id == Fixture.id)
        .join(Competition, (Competition.id == Fixture.competition_id) & Competition.active)
        .where(FixtureDetail.fetched_at.is_not(None),
               Fixture.status.in_(LINEUP_SCREEN_STATUSES),
               text("jsonb_typeof(fixture_details.lineups) = 'array'"))
        .order_by(Fixture.kickoff_at.desc(), Fixture.id)
    ).all()
    for fixture, blocks in fixtures:
        coaches = shown_lineup_coaches(session, fixture, blocks or [], stored)
        korean = coach_korean(session, coaches)
        for side, c in coaches.items():
            if korean[side] is not None or not c.name:
                continue  # Korean already, or an id without a name: nothing to read out
            cid = c.given_id or c.found_id
            if cid:
                add(by_id.setdefault(cid, {"name": c.name, "teams": []}), c.name, c.team)
            elif key := name_key(c.name):
                add(by_name.setdefault(key, {"name": c.name, "teams": []}), c.name, c.team)
    for coach_id, name, team in session.execute(text("""
        SELECT c.coach_id, c.name, t.name_en
        FROM team_coaches c JOIN teams t ON t.id = c.team_id
        WHERE c.coach_id > 0 AND c.name <> ''
          AND NOT EXISTS (SELECT 1 FROM coach_names_ko k WHERE k.coach_id = c.coach_id)
        ORDER BY c.synced_at DESC
    """)):
        add(by_id.setdefault(coach_id, {"name": name, "teams": []}), name, team)
    return ([{"id": cid, **c} for cid, c in by_id.items()]
            + [{"id": -n, **c} for n, c in enumerate(by_name.values(), start=1)])


def daily_targets(session, asks: Counter) -> list[dict]:
    """The monthly round's players: shown, without any `player_names` row (rows to review and
    'no name' rows included are never sent), whose profile was read since the Korean names
    began (NAMES_FROM) or was stored whole by another job (`new_players`) — the players new to
    the screens. They wait as long as it takes (2026-12-24: a player left over for two days
    used to fall out for good), whichever way the profile came. The least asked (`asks`,
    `times_asked`) first, among them the players of the latest matches.
    Read right before the job is written, after the Wikidata step, so a name found there is not
    paid for again."""
    new = new_players(session, NAMES_FROM)
    targets = [p for p in ai_targets(session) if p["id"] in new]
    seen = last_seen_matches(session, [p["id"] for p in targets])

    def order(player: dict) -> tuple:
        kickoff = seen.get(player["id"])
        return (asks["player", player["id"]],
                -kickoff.timestamp() if kickoff else math.inf, player["id"])

    return sorted(targets, key=order)


def _daily_enabled(session, params) -> bool:
    return settings.names_daily_enabled


@register_job(
    "player_names_daily",
    description="New players: profile, Wikidata label, then Gemini (Batch) within $2 a month",
    schedule={"trigger": "cron", "hour": 7, "minute": 20},  # 16:20 KST
    # Off until the user approves the paid run (NAMES_DAILY_ENABLED); never caught up.
    precheck=_daily_enabled,
)
def sync_player_names_daily(
    ctx: JobContext,
    batches: GeminiBatches | None = None,
    wikimedia: Wikimedia | None = None,
    lock=None,
) -> None:
    """Once a day (16:20 KST, user decision 2026-12-13: an afternoon hour without matches
    and after the day's standings, rankings and team jobs, which end by 15:35 KST):
    1. collect pending batch jobs; 2. read the profiles of shown players without a name row
    (DAILY_PROFILES at most, 'scheduled' budget step); 3. Wikidata labels of new players
    (NEW_WINDOW); 4. submit the players still without a row to Gemini as round DAILY_ROUND,
    refused once the month's spend + the new reserve would pass DAILY_MONTHLY_USD. Players
    with a row (also 'needs_review' and 'no name') and initials-only players are never sent.
    Steps 1 and 4 hold the `player_names_ai` lock, so a manual run is never doubled.
    """
    steps: dict[str, object] = {}
    problems: list[str] = []

    def step(name: str, func, params: dict, *args, **kwargs) -> None:
        sub = JobContext(
            session=ctx.session, params=params, job=ctx.job,
            guard=ctx.guard, guard_write=ctx.guard_write,
        )
        try:
            sub.guard()
            func(sub, *args, **kwargs)
            steps[name] = sub.recorded or "ok"
        except JobPartialFailure as exc:
            steps[name] = {**sub.recorded, "partial": str(exc)[:300]}
            problems.append(name)
        finally:
            ctx.other_api_requests += sub.api_requests
            sub.close()

    if lock is None:
        from app.db.session import get_engine
        from app.sync.runner import pg_advisory_lock

        lock = pg_advisory_lock(get_engine())
    own = batches is None
    client = batches or GeminiBatches(settings.gemini_api_key)
    try:
        with lock("player_names_ai") as acquired:
            if acquired:
                step("collect", _collect, {"collect": "1"}, client)
            else:
                steps["collect"] = "skipped: player_names_ai is running"
        step("profiles", sync_player_profiles, {"limit": DAILY_PROFILES}, without_name_row=True)
        step("wikidata", sync_player_names_wikidata,
             {"new": "1", "limit": DAILY_MATCH_DATES}, wikimedia)
        with lock("player_names_ai") as acquired:
            if acquired:
                step("ai", _submit, {"round": DAILY_ROUND}, client)
            else:
                steps["ai"] = "skipped: player_names_ai is running"
    finally:
        if own:
            client.close()
    ctx.recorded["steps"] = steps
    if problems:
        raise JobPartialFailure(f"Daily name steps with gaps: {', '.join(problems)}")


# ------------------------------------------- operator fix by player id (2026-12-12)


@register_job(
    "player_name_set",
    description="Set one player's Korean name by id (operator, locked against later runs)",
)
def sync_player_name_set(ctx: JobContext) -> None:
    """    uv run python -m app.sync player_name_set player=123 ko="엘링 홀란" [note=제보]

    A wrong name found after the review or reported by a user is fixed here, by provider id
    (never by name). The row becomes the operator's and locked: Wikidata, AI and the daily
    run never replace it. The previous value is kept in the run record.
    """
    session = ctx.session
    player_id = int(ctx.params["player"])
    ko = " ".join(str(ctx.params.get("ko") or "").split())
    if (not ko or not all(_HANGUL.match(ch) or ch == " " for ch in ko)
            or len(ko) > MAX_NAME_CHARS or len(ko.split()) > MAX_NAME_WORDS):
        raise ValueError(f"ko= takes Hangul and spaces, at most {MAX_NAME_CHARS} characters"
                         f" and {MAX_NAME_WORDS} words")
    name_en = session.scalar(text("SELECT name FROM players WHERE id = :i"), {"i": player_id})
    if name_en is None:
        raise ValueError(f"No player {player_id}")
    before = session.get(PlayerName, player_id)
    ctx.recorded["before"] = (None if before is None else
                              {"name_ko": before.name_ko, "source": before.source,
                               "status": before.status})
    values = {"name_en": name_en, "name_ko": ko, "source": "operator", "status": "confirmed",
              "locked": True, "note": str(ctx.params.get("note") or "") or None,
              "confidence": None, "known_usage": None, "ai_model": None,
              "prompt_version": None, "ai_round": None, "updated_at": datetime.now(UTC)}
    session.execute(pg_insert(PlayerName).values(player_id=player_id, **values)
                    .on_conflict_do_update(index_elements=[PlayerName.player_id], set_=values))
    session.commit()
    ctx.recorded["after"] = ko
