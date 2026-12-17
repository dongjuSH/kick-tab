"""Korean coach names: a candidate list for the user, and storing what the user confirmed
(04 lineup stage 2, 2026-12-17).

  uv run python -m app.coach_names candidates <file.csv>
      Reads the stored coaches (read only) and asks Wikidata, free of charge, for football
      managers with a Korean label. Nothing is stored. A candidate that only shares the name
      is marked 이름만 일치; the teams its item names are written next to it.
  uv run python -m app.coach_names apply <file.csv>
      Stores the rows the user marked `y` in the column 확정. The user may change 한글명: a
      spelling other than the item's label, or a row without an item, is the operator's own and
      is never replaced by a Wikidata name later.
"""

import argparse
import csv
import re
import sys
import time
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.session import get_engine, get_sessionmaker
from app.services.coach_names import ConfirmedCoach, save_confirmed
from app.services.name_ko import korean_label
from app.services.player_photos import (
    NAME_LANGUAGES,
    PlayerNames,
    Wikimedia,
    WikimediaError,
    name_confirmed,
    name_tokens,
)

COLUMNS = (
    "확정",
    "coach_id",
    "원문",
    "팀",
    "한글명",
    "위키데이터 한글명",
    "위키데이터",
    "위키데이터 원문",
    "생년",
    "근거",
    "위키데이터 팀",
)
REQUEST_PAUSE = 2.0  # seconds between Wikidata requests (one at a time)
BUSY_PAUSES = (15.0, 30.0, 60.0, 120.0)
ITEMS_PER_QUERY = 300
MANAGER = "Q628099"  # association football manager
TEAM_MATCH, NAME_ONLY = "팀 일치", "이름만 일치(확인 필요)"
# Words that say nothing about which club it is.
_CLUB_WORDS = frozenset(
    "fc cf afc ac as sc sv ssc us ud cd rc rcd sd ca if bk fk sk nk club de the 1 04 05 07 1860"
    " real athletic sporting united city town".split()
)
_LANGUAGES = ", ".join(f'"{lang}"' for lang in NAME_LANGUAGES)


@dataclass
class Coach:
    coach_id: int
    name: str
    teams: list[str] = field(default_factory=list)


@dataclass
class Manager:
    qid: str
    label: str = ""
    names: set[str] = field(default_factory=set)
    born: str = ""
    # club item -> its names
    clubs: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))


def stored_coaches(session: Session) -> list[Coach]:
    """Every coach of a stored lineup or team page, with the teams they were seen with
    (latest first), unless a confirmed name is stored already."""
    rows = session.execute(
        text("""
        SELECT (b.value -> 'coach' ->> 'id')::int, b.value -> 'coach' ->> 'name',
               b.value -> 'team' ->> 'name', f.kickoff_at
        FROM fixture_details d JOIN fixtures f ON f.id = d.fixture_id
        CROSS JOIN LATERAL jsonb_array_elements(
            CASE jsonb_typeof(d.lineups) WHEN 'array' THEN d.lineups ELSE '[]'::jsonb END) b
        WHERE (b.value -> 'coach' ->> 'id')::int > 0 AND b.value -> 'coach' ->> 'name' <> ''
        UNION ALL
        SELECT c.coach_id, c.name, t.name_en, c.synced_at
        FROM team_coaches c JOIN teams t ON t.id = c.team_id
        WHERE c.coach_id > 0 AND c.name <> ''
        ORDER BY 4 DESC
        """)
    )
    done = (
        set(session.scalars(text("SELECT coach_id FROM coach_names_ko")))
        if session.scalar(text("SELECT to_regclass('coach_names_ko')"))
        else set()
    )
    found: dict[int, Coach] = {}
    for coach_id, name, team, _ in rows:
        if coach_id in done:
            continue
        coach = found.setdefault(coach_id, Coach(coach_id, name))
        if team and team not in coach.teams:
            coach.teams.append(team)
    return list(found.values())


def _rows(data: Mapping[str, Any]) -> Iterable[dict[str, str]]:
    for row in data["results"]["bindings"]:
        yield {key: cell["value"] for key, cell in row.items()}


def _qid(uri: str) -> str:
    return uri.rsplit("/", 1)[-1]


def _search(client: Wikimedia, query: str) -> set[str]:
    """One search, asked again after a longer pause when the search cluster is busy."""
    for pause in BUSY_PAUSES:
        try:
            return client.search_items(query)
        except WikimediaError as exc:
            if not any(word in str(exc) for word in ("busy", "maxlag", "429")):
                raise
            time.sleep(pause)
    return client.search_items(query)


def find_managers(client: Wikimedia, coaches: Iterable[Coach]) -> dict[str, Manager]:
    """Football managers with a Korean label whose names confirm one of the coaches. Each coach
    is searched by the whole words of the name; asking for all managers at once runs into the
    query service's time limit."""
    names = {PlayerNames(coach.name, None, None) for coach in coaches}
    searches = {
        " ".join(sorted(token for token in name_tokens(n.name) if len(token) > 1)) for n in names
    }
    qids: set[str] = set()
    for words in sorted(searches - {""}):
        qids |= _search(client, f"{words} haswbstatement:P106={MANAGER} haslabel:ko")
    managers = {qid: Manager(qid) for qid in qids}
    for values in _batches(managers):
        data = client.sparql(f"""SELECT DISTINCT ?p ?ko ?name ?dob WHERE {{
  VALUES ?p {{ {values} }}
  ?p rdfs:label ?ko . FILTER(LANG(?ko) = "ko")
  {{ ?p rdfs:label ?name }} UNION {{ ?p skos:altLabel ?name }}
  FILTER(LANG(?name) IN ({_LANGUAGES}))
  OPTIONAL {{ ?p wdt:P569 ?dob }}
}}""")
        for row in _rows(data):
            manager = managers[_qid(row["p"])]
            manager.label = korean_label(row["ko"]) or ""
            manager.names.add(row["name"])
            manager.born = row.get("dob", "")[:4]
    return {
        qid: manager
        for qid, manager in managers.items()
        if manager.label and any(name_confirmed(name, manager.names) for name in names)
    }


def _batches(qids: Iterable[str]) -> Iterable[str]:
    ordered = sorted(qids)
    for start in range(0, len(ordered), ITEMS_PER_QUERY):
        yield " ".join(f"wd:{qid}" for qid in ordered[start : start + ITEMS_PER_QUERY])


def fetch_clubs(client: Wikimedia, managers: Iterable[Manager]) -> None:
    """The teams these items are linked to as a coach: `coach of sports team` of the person
    and `head coach` of the team."""
    by_qid = {m.qid: m for m in managers}
    for values in _batches(by_qid):
        data = client.sparql(f"""SELECT DISTINCT ?p ?club ?name WHERE {{
  VALUES ?p {{ {values} }}
  {{ ?p p:P6087/ps:P6087 ?club }} UNION {{ ?club p:P286/ps:P286 ?p }}
  ?club rdfs:label ?name . FILTER(LANG(?name) IN ({_LANGUAGES}))
}}""")
        for row in _rows(data):
            by_qid[_qid(row["p"])].clubs[_qid(row["club"])].add(row["name"])


def same_club(team: str, names: Iterable[str]) -> bool:
    """Every telling word of the provider's team name is in one of the club's names."""

    def tokens(name: str) -> set[str]:
        return {"saint" if word == "st" else word for word in name_tokens(name)}

    words = tokens(team)
    telling = words - _CLUB_WORDS or words
    reserve = bool(re.search(r"\b(II|B|U\d\d)\b", team))
    return any(
        telling <= tokens(name)
        and reserve == bool(re.search(r"\b(II|B|U\d\d)\b", name))
        # 'Manchester United' is not 'Manchester City', but 'Leeds' is 'Leeds United'
        and not (words | tokens(name)) >= {"united", "city"}
        for name in names
    )


def _shortest(names: Iterable[str]) -> str:
    return min(names, key=lambda name: (len(name), name))


def candidate_rows(
    coaches: Iterable[Coach], managers: Mapping[str, Manager]
) -> Iterable[dict[str, str]]:
    """One row per coach and matching item, a team match first; a coach without any item has
    one row with empty Wikidata columns for the user's own spelling."""
    for coach in coaches:
        names = PlayerNames(coach.name, None, None)
        matches = []
        for manager in managers.values():
            if not name_confirmed(names, manager.names):
                continue
            shared = [
                _shortest(club)
                for club in manager.clubs.values()
                if any(same_club(team, club) for team in coach.teams)
            ]
            # One word ("Míchel") is part of too many names to say anything on its own.
            if not shared and len(name_tokens(coach.name)) == 1:
                if all(name_tokens(n) != name_tokens(coach.name) for n in manager.names):
                    continue
            matches.append((not shared, manager.qid, manager, shared))
        base = {
            "확정": "",
            "coach_id": str(coach.coach_id),
            "원문": coach.name,
            "팀": " / ".join(coach.teams),
        }
        if not matches:
            yield {**base, "근거": "후보 없음"}
        for name_only, _, manager, shared in sorted(matches, key=lambda m: m[:2]):
            clubs = sorted(_shortest(club) for club in manager.clubs.values())
            yield {
                **base,
                "한글명": manager.label,
                "위키데이터 한글명": manager.label,
                "위키데이터": manager.qid,
                "위키데이터 원문": _shortest(
                    n for n in manager.names if name_confirmed(names, [n])
                ),
                "생년": manager.born,
                "근거": NAME_ONLY if name_only else f"{TEAM_MATCH}: {', '.join(sorted(shared))}",
                "위키데이터 팀": ", ".join(clubs),
            }


def confirmed_rows(rows: Iterable[Mapping[str, str]]) -> list[ConfirmedCoach]:
    """The rows marked `y`. Refuses the whole file when one of them cannot be stored."""
    found: dict[int, ConfirmedCoach] = {}
    for row in rows:
        if (row.get("확정") or "").strip().casefold() != "y":
            continue
        coach_id, name_ko = int(row["coach_id"]), (row.get("한글명") or "").strip()
        if coach_id <= 0 or korean_label(name_ko) != name_ko:
            raise ValueError(f"{coach_id}: 한글명이 비었거나 한글이 아닙니다")
        if coach_id in found:
            raise ValueError(f"{coach_id}: 확정이 두 줄입니다")
        qid = (row.get("위키데이터") or "").strip() or None
        from_item = qid is not None and name_ko == (row.get("위키데이터 한글명") or "").strip()
        found[coach_id] = ConfirmedCoach(
            coach_id=coach_id,
            name_en=row["원문"].strip(),
            name_ko=name_ko,
            source="wikidata" if from_item else "operator",
            wikidata_qid=qid,
            evidence=(row.get("근거") or "").strip() or None,
        )
    return list(found.values())


def _candidates(path: Path) -> None:
    with get_engine().connect() as connection:
        connection.execute(text("SET TRANSACTION READ ONLY"))
        coaches = stored_coaches(Session(bind=connection))
        connection.rollback()
    client = Wikimedia()
    client.before_request = lambda: time.sleep(REQUEST_PAUSE if client.requests else 0)
    try:
        managers = find_managers(client, coaches)
        fetch_clubs(client, managers.values())
    finally:
        client.close()
    rows = list(candidate_rows(coaches, managers))
    # utf-8-sig: spreadsheet programs read the Korean columns correctly.
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, COLUMNS, restval="")
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(coaches)} coaches, {len(rows)} rows, {client.requests} Wikidata requests: {path}")


def _apply(path: Path) -> None:
    with path.open(encoding="utf-8-sig", newline="") as file:
        confirmed = confirmed_rows(csv.DictReader(file))
    now = datetime.now(UTC)
    with get_sessionmaker()() as session:
        saved = [save_confirmed(session, coach, now) for coach in confirmed]
        session.commit()
    print(f"{sum(saved)} stored, {saved.count(False)} kept (operator's spelling)")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="app.coach_names")
    parser.add_argument("command", choices=("candidates", "apply"))
    parser.add_argument("file", type=Path)
    args = parser.parse_args(argv)
    try:
        {"candidates": _candidates, "apply": _apply}[args.command](args.file)
    except ValueError as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
