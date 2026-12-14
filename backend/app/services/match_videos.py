"""Linking official YouTube videos to matches (chat 04, 2026-12-14).

A video is linked only when it fits exactly one normally finished match and no rule holds
it (Codex 교차 검증 조정안: automatic publication only for certain matches):

- both teams are named in the title (team ids from Korean / English names, unambiguous aliases
  and the extra short names below), and no other team of the candidate matches is;
- the match is a stored fixture of a competition the channel holds rights for, kicked off
  before the upload, and the upload came within 48 hours after the match (kickoff + 3 h);
- named competition, season ("25-26") and round ("15R", "Matchweek 15") agree with it;
- women's, youth, old re-edits, round compilations and non-match videos are held.

The match data is what we already store, so linking keeps working without API-Football.
Held videos are kept only to improve these rules (no operator work list).
"""

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

# The upload must come within this time after kickoff: a match of up to 3 hours (extra time,
# penalties, stoppages) plus the 48 hours the rule allows after the end.
MATCH_SPAN = timedelta(hours=3)
AFTER_MATCH = timedelta(hours=48)
NORMAL_FINISHES = frozenset({"normal", "aet", "pen"})
# Matches not decided yet: a clip may arrive while the match is live; matched again later.
UNDECIDED = frozenset({"scheduled", "live", "unknown"})

# Short names broadcasters use that the alias seed does not hold (team id -> names). Added
# when a held video shows a missing name; never a name shared by two teams.
# 2026-12-14 trial: names SPOTV / Coupang Play / Serie A used that were held for it.
# "Milan" is ambiguous in the alias seed (Inter too) but "Inter Milan" is longer and wins.
EXTRA_ALIASES: Mapping[int, tuple[str, ...]] = {
    489: ("Milan",),  # AC Milan ("NAPOLI-MILAN | HIGHLIGHTS")
    531: ("아틀레틱",),  # Athletic Club
    212: ("포르투", "Porto"),
    569: ("브뤼헤", "브뤼허", "Brugge"),  # Club Brugge ("C.브뤼헤")
    571: ("잘츠부르크", "Salzburg"),
    611: ("페네르바체", "Fenerbahce"),
    656: ("브라티슬라바",),  # Slovan Bratislava
    550: ("샤흐타르", "Shakhtar"),
    1026: ("LASK",),
    3402: ("오모니아", "Omonia"),
    549: ("베식타스", "Besiktas"),
    114: ("Paris Football Club",),  # Paris FC ("PARIS SAINT-GERMAIN - PARIS FOOTBALL CLUB")
    4665: ("Racing Club",),  # Racing Santander ("R. RACING CLUB")
    13976: ("사바",),  # Sabah FA
}

_FLAGS = re.IGNORECASE
HOLD_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "women",
        re.compile(
            r"여자|여성|위민|\bwomen|\bwsl\b|frauen|femenin|femminil|f[ée]minin|\bliga f\b", _FLAGS
        ),
    ),
    (
        "youth",
        re.compile(
            r"\bu-?(1[5-9]|2[0-3])\b|유스|youth|primavera|프리마베라|reserves?\b|\bb팀|2군|academy|아카데미",
            _FLAGS,
        ),
    ),
    (
        "re_edit",
        re.compile(
            r"레전드|명경기|다시 ?보는|그때 그|추억|역대|과거|rewind|classic|throwback|on this day|"
            r"\bhistory\b|years? ago|년 전",
            _FLAGS,
        ),
    ),
    (
        "compilation",
        re.compile(
            r"모든 ?골|전체 ?골|골 ?모음|모음|베스트|best|top ?\d+|\d+ ?best|all (the )?goals|"
            r"tous les buts|todos los goles|tutti i gol|"
            r"every goal|goals of the|round-?up|주간|이주의|이번 주|weekly|this week|"
            r"of the (week|month|season)|"
            r"\d+ ?(라운드|r) ?(전체|모든)|매치데이 ?\d+ ?전",
            _FLAGS,
        ),
    ),
    (
        "not_match",
        re.compile(
            r"인터뷰|interview|기자회견|press conference|\bpresser\b|훈련|training|비하인드|"
            r"behind the scenes|프리뷰|preview|미리 ?보기|예고|언박싱|reaction|리액션|분석|"
            r"tactical|"
            r"전술|팟캐스트|podcast|라이브 ?스트림|live ?stream|생중계",
            _FLAGS,
        ),
    ),
)
# Spanish / French / Italian highlight words, and the Ligue 1 form "A - B (1-2) | Week 14".
HIGHLIGHT = re.compile(
    r"하이라이트|highlights?\b|\bh/?l\b|extended|\bresumen\b|\br[ée]sum[ée]\b|\bsintesi\b|"
    r"\(\d{1,2} ?- ?\d{1,2}\)",
    _FLAGS,
)
KEY_MOMENTS = re.compile(
    r"주요 ?장면|골 ?장면|득점 ?장면|\bgoals?\b|(선제|동점|역전|결승|추가|만회|쐐기)골|"
    r"해트트릭|hat-?trick|"
    r"\bpenalty\b|페널티킥",
    _FLAGS,
)

# Competition words in a title. A title naming another competition than the match's is held.
COMPETITION_WORDS: Mapping[int, re.Pattern[str]] = {
    39: re.compile(r"프리미어 ?리그|\bepl\b|\bpl\b|premier league", _FLAGS),
    45: re.compile(r"fa ?컵|fa cup", _FLAGS),
    48: re.compile(r"efl ?컵|카라바오|carabao|efl cup|리그 ?컵", _FLAGS),
    140: re.compile(r"라리가|la ?liga", _FLAGS),
    143: re.compile(r"코파 ?델 ?레이|국왕컵|copa del rey", _FLAGS),
    135: re.compile(r"세리에|serie a", _FLAGS),
    137: re.compile(r"코파 ?이탈리아|coppa italia", _FLAGS),
    78: re.compile(r"분데스 ?리가|bundesliga", _FLAGS),
    81: re.compile(r"포칼|pokal", _FLAGS),
    61: re.compile(r"(?<![가-힣a-z])리그 ?1(?!\d)|ligue ?1(?!\d)", _FLAGS),
    66: re.compile(r"쿠프 ?드 ?프랑스|coupe de france", _FLAGS),
    2: re.compile(r"챔피언스 ?리그|챔스|\bucl\b|champions league", _FLAGS),
    3: re.compile(r"유로파|europa league|\buel\b", _FLAGS),
    848: re.compile(r"컨퍼런스|conference league|\buecl\b", _FLAGS),
}
ROUND_PATTERNS = (
    re.compile(r"(\d{1,2})(?:r\b| ?라운드| ?주차)", _FLAGS),
    re.compile(
        r"\b(?:matchweek|matchday|gameweek|md|gw|round|jornada|giornata|spieltag|journée)\s*(\d{1,2})\b",
        _FLAGS,
    ),
)
# "25-26", "26/27" and "2016/17" (an old match re-edited with the same two teams).
SEASON_PATTERN = re.compile(r"(?<!\d)(?:20)?(\d{2})\s*[-/]\s*(\d{2})(?!\d)")
FIXTURE_ROUND = re.compile(r"^Regular Season - (\d+)$")


def fold(text: str) -> str:
    """Lowercase, accents removed, NFC; spaces kept (English words keep their boundaries)."""
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", stripped).casefold())


def _compact(text: str) -> str:
    return re.sub(r"[^0-9a-z가-힣]", "", fold(text))


@dataclass(frozen=True)
class FixtureRef:
    id: int
    competition_id: int
    season: int
    round: str | None
    kickoff_at: datetime
    status: str
    finish_type: str | None
    home_team_id: int
    away_team_id: int


@dataclass(frozen=True)
class ChannelRef:
    channel_id: str
    tier: str
    competition_ids: frozenset[int]


@dataclass(frozen=True)
class Decision:
    state: str  # linked / pending / held
    fixture_id: int | None
    kind: str | None
    hold_reason: str | None


class TeamIndex:
    """Names of the teams that can appear: Korean by compact substring, English by words.
    Overlapping hits keep the longest name ("맨체스터 유나이티드" over "맨체스터")."""

    def __init__(self, names: Iterable[tuple[str, int]]) -> None:
        self._ko: list[tuple[str, int]] = []
        self._en: list[tuple[re.Pattern[str], int]] = []
        # One-syllable Korean names ("릴", "렌"): only standing alone, never inside a word.
        self._ko_single: list[tuple[re.Pattern[str], int]] = []
        seen: set[tuple[str, int]] = set()
        for name, team_id in names:
            if not name or (name, team_id) in seen:
                continue
            seen.add((name, team_id))
            folded = fold(name).strip()
            if re.search(r"[가-힣]", folded):
                compact = _compact(folded)
                if len(compact) >= 2:
                    self._ko.append((compact, team_id))
                elif len(compact) == 1:
                    self._ko_single.append(
                        (re.compile(rf"(?<![가-힣]){compact}(?![가-힣])"), team_id)
                    )
            else:
                words = re.findall(r"[0-9a-z]+", folded)
                if words and len("".join(words)) >= 3:
                    pattern = r"\W*".join(map(re.escape, words))
                    self._en.append((re.compile(rf"(?<![0-9a-z]){pattern}(?![0-9a-z])"), team_id))

    @staticmethod
    def _longest(hits: list[tuple[int, int, int]]) -> set[int]:
        kept: list[tuple[int, int, int]] = []
        for start, end, team in sorted(hits, key=lambda h: (h[0] - h[1], h[0])):
            if not any(start < e and s < end for s, e, _ in kept):
                kept.append((start, end, team))
        return {team for _, _, team in kept}

    def teams(self, text: str) -> set[int]:
        compact = _compact(text)
        ko_hits = []
        for alias, team in self._ko:
            start = compact.find(alias)
            while start != -1:
                ko_hits.append((start, start + len(alias), team))
                start = compact.find(alias, start + 1)
        folded = fold(text)
        en_hits = [
            (m.start(), m.end(), team)
            for pattern, team in self._en
            for m in pattern.finditer(folded)
        ]
        singles = {team for pattern, team in self._ko_single if pattern.search(folded)}
        return self._longest(ko_hits) | self._longest(en_hits) | singles


def video_kind(title: str) -> str | None:
    if HIGHLIGHT.search(title):
        return "highlight"
    if KEY_MOMENTS.search(title):
        return "key_moments"
    return None


def hold_reason_of(title: str) -> str | None:
    for reason, pattern in HOLD_RULES:
        if pattern.search(title):
            return reason
    return None


def _named_competitions(text: str) -> set[int]:
    return {cid for cid, pattern in COMPETITION_WORDS.items() if pattern.search(text)}


def _named_round(text: str) -> int | None:
    for pattern in ROUND_PATTERNS:
        match = pattern.search(text)
        if match:
            return int(match.group(1))
    return None


def _named_season(text: str) -> int | None:
    for first, second in SEASON_PATTERN.findall(text):
        if (int(first) + 1) % 100 == int(second):
            return 2000 + int(first)
    return None


def _clues_disagree(text: str, fixture: FixtureRef) -> str | None:
    named = _named_competitions(text)
    if named and fixture.competition_id not in named:
        return "competition_mismatch"
    season = _named_season(text)
    if season is not None and season != fixture.season:
        return "season_mismatch"
    title_round = _named_round(text)
    fixture_round = FIXTURE_ROUND.match(fixture.round or "")
    if title_round is not None and fixture_round and int(fixture_round.group(1)) != title_round:
        return "round_mismatch"
    return None


def decide(
    title: str,
    published_at: datetime | None,
    channel: ChannelRef,
    fixtures: Sequence[FixtureRef],
    index: TeamIndex,
) -> Decision:
    """Where one video belongs. `fixtures` are the stored matches around the upload time
    (any status); the decision itself makes no request."""
    kind = video_kind(title)
    reason = hold_reason_of(title)
    if reason:
        return Decision("held", None, kind, reason)
    if kind is None:
        return Decision("held", None, None, "not_highlight")
    if published_at is None:
        return Decision("held", None, kind, "no_upload_time")
    teams = index.teams(title)
    if len(teams) < 2:
        return Decision("held", None, kind, "one_team" if teams else "no_team")
    if len(teams) > 2:
        return Decision("held", None, kind, "many_teams")
    nearby = [
        f
        for f in fixtures
        if {f.home_team_id, f.away_team_id} == teams
        and f.kickoff_at <= published_at <= f.kickoff_at + MATCH_SPAN + AFTER_MATCH
    ]
    if not nearby:
        return Decision("held", None, kind, "no_match_in_window")
    own = [f for f in nearby if f.competition_id in channel.competition_ids]
    if not own:
        return Decision("held", None, kind, "competition_outside_channel")
    agreeing = [f for f in own if _clues_disagree(title, f) is None]
    if not agreeing:
        return Decision("held", None, kind, _clues_disagree(title, own[0]))
    if len(agreeing) > 1:
        return Decision("held", None, kind, "several_matches")
    fixture = agreeing[0]
    if fixture.status in UNDECIDED:
        return Decision("pending", None, kind, "match_not_finished")
    if fixture.status != "finished" or fixture.finish_type not in NORMAL_FINISHES:
        return Decision("held", None, kind, "not_normal_finish")
    return Decision("linked", fixture.id, kind, None)


def rank(tier: str, kind: str | None) -> int:
    """Lower is better: domestic highlight, domestic key moments, overseas highlight, ..."""
    return (0 if tier == "domestic" else 2) + (0 if kind == "highlight" else 1)


def video_tab_open(status: str, finish_type: str | None, links_enabled: bool) -> bool:
    """The video tab exists for a normal finish only, and only while the switch is on."""
    return links_enabled and status == "finished" and finish_type in NORMAL_FINISHES
