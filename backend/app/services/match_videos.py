"""Linking official YouTube videos to matches (chat 04, 2026-12-14).

A video is linked only when it fits exactly one normally finished match and no rule holds
it (Codex 교차 검증 조정안: automatic publication only for certain matches):

- both teams are named in the title (team ids from Korean / English names, unambiguous aliases
  and the extra short names below), and no other team of the candidate matches is;
- the match is a stored fixture of a competition the channel holds rights for, kicked off
  before the upload, and the upload came within 4 days after the match (kickoff + 3 h);
- named competition, season ("25-26") and round ("15R", "Matchweek 15") agree with it;
- women's, youth, old re-edits, round compilations and non-match videos are held.
- Codex 교차 검증 N2 (2026-12-14): a name two teams share holds the video, so does a B team
  ("Real Madrid B"); a named leg, score or round must agree with the match.
- Codex 재검증 R2 (2026-12-14): when the two teams met in the previous 60 days, or another
  competition's meeting is in the window, every such rival match must be ruled out by a clue
  of the title (competition, round, leg, score) — a clue both matches share proves nothing.
  Times ("20:45"), aggregates ("agg 3-2") and shoot-outs ("4-3 PK") are not scores.
- Codex 2차 재검증 S2 (2026-12-14): a score is read in the order of the two team names right
  next to it ("Liverpool TV | Arsenal 2-1 Liverpool": Arsenal first); otherwise either order,
  which never rules a rival out. A title with two different scores uses none. A named leg
  counts only for a knockout tie with both legs stored (never a league round), and a leg we
  cannot tell never rules a rival out.
- 2026-12-22 (first backfill of 2026-27): the window was 48 hours, which Friday matches missed
  by minutes (Bundesliga and Ligue 1 upload them on Sunday night). After 48 hours the title has
  to join the two teams ("A - B"): round reviews also come late and only mention them.
- 2026-12-22: a third name ("리버풀 vs 맨유 플로리안 비르츠" also reads 비르) no longer holds one
  that joins two teams once, unless it is listed or joined itself ("맨유 vs 코번트리, 맨시티").
- 2026-12-22 (check of all published videos): the headline of one match's highlights may talk
  about the season ("First Win Of The Season | A - B | Highlights"); that is no compilation.
- 2026-12-23 (backfill of 2025-26): "A vs B" names the home team first (all 3,454 linked videos
  whose order can be read), so it rules out the return match of a match A played at home.
  Ligue 1's own 2025-26 titles ("Lens CARTONNE à Lyon | 34ème journée - Ligue 1") name a round
  and one or both teams: linked when just one match of that round fits (`_decide_headline`).
- 2026-12-24 (re-read of the cups): a score marked "dcr" / "AP" may hold the shoot-out too.

The match data is what we already store, so linking keeps working without API-Football.
Held videos are kept only to improve these rules (no operator work list).
"""

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

# The upload must come within this time after kickoff: a match of up to 3 hours (extra time,
# penalties, stoppages) plus the 4 days the rule allows after the end. An upload fits one match
# only by its two teams, so a longer window adds no other pair; other meetings of the same two
# teams are rivals the title must rule out.
MATCH_SPAN = timedelta(hours=3)
AFTER_MATCH = timedelta(days=4)
# Later than this the two teams must be joined in the title (`TeamScan.joined`).
PLAIN_AFTER_MATCH = timedelta(hours=48)
# Earlier meetings of the same two teams looked at (two legs, league + cup, a replay).
HISTORY = timedelta(days=60)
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
    4665: ("Racing Club", "산탄데르"),  # Racing Santander ("R. RACING CLUB")
    13976: ("사바",),  # Sabah FA
    # 2026-12-22 backfill of 2026-27.
    1660: ("엘버스베르크",),  # SV Elversberg
    111: ("Havre AC",),  # Le Havre ("HAVRE AC - ANGERS SCO")
    563: ("베르셰바",),  # Hapoel Beer Sheva
    575: ("아테네",),  # AEK Athens (Panathinaikos is never called by the city)
    # 2026-12-24 re-read of both seasons: each name checked against the match the held video
    # shows. "디나모" is not here: five stored clubs share it.
    41: ("사우스햄튼",),  # Southampton
    43: ("카디프",),  # Cardiff
    54: ("버밍엄",),  # Birmingham
    60: ("WBA",),  # West Brom
    61: ("위건",),  # Wigan
    71: ("노리치",),  # Norwich
    75: ("스토크",),  # Stoke City
    76: ("스완지",),  # Swansea
    1335: ("찰턴",),  # Charlton
    1336: ("플릿우드",),  # Fleetwood Town
    1338: ("옥스퍼드",),  # Oxford United
    1343: ("브래드포드",),  # Bradford
    1352: ("슈루즈베리",),  # Shrewsbury
    1354: ("동커스터",),  # Doncaster
    1357: ("플리머스",),  # Plymouth
    1364: ("엑서터",),  # Exeter City
    1365: ("그림스비",),  # Grimsby
    1370: ("케임브리지",),  # Cambridge United
    1844: ("솔퍼드",),  # Salford City
    37: ("허더즈필드",),  # Huddersfield
    747: ("반슬리",),  # Barnsley
    159: ("헤르타",),  # Hertha BSC
    183: ("드레스덴",),  # Dynamo Dresden
    785: ("카를스루어",),  # Karlsruher SC
    1319: ("비스바덴",),  # SV Wehen Wiesbaden
    1621: ("에센",),  # Rot-Weiss Essen
    527: ("Entella",),  # Virtus Entella
    1584: ("Vicenza",),  # Vicenza Virtus
    9539: ("Cerignola",),  # Audace Cerignola
    9381: ("발레아레스",),  # Atletico Baleares
    541: ("R.마드리드",),  # Real Madrid
    217: ("브라가",),  # SC Braga
    347: ("포즈난",),  # Lech Poznan
    400: ("코펜하겐",),  # FC Copenhagen
    556: ("카라박",),  # Qarabag
    588: ("즈린스키",),  # Zrinjski
    598: ("즈베즈다",),  # Crvena Zvezda
    632: ("크라이오바",),  # Universitatea Craiova
    664: ("카이라트",),  # Kairat Almaty
    728: ("바예카노",),  # Rayo Vallecano
    1393: ("위니옹",),  # Union St. Gilloise
    2250: ("올로모우츠",),  # Sigma Olomouc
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
            r"\bu-?(1[5-9]|2[0-3])\b|유스|youth|primavera|프리마베라|reserves?\b|\bb팀|2군|academy|아카데미|"
            r"castilla|카스티야|\bfilial\b",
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
            r"of the (week|month|season)|jornada de (tres|\d)|"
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
    # Matches no stored competition holds, whatever cup the title names besides (Codex N9).
    # "Friendly fire" and the like are not a kind of match (Codex N19); any other use is held.
    (
        "friendly",
        re.compile(
            r"친선(?! ?(?:대사|관계|도모))|amichevole|amistoso|"
            r"(?<!-)\bfriendl(?:y|ies)\b(?! (?:relations?|fire|reminder|reunion|rivals?|rivalry|"
            r"banter|faces?|gestures?|chat|welcome)\b)",
            _FLAGS,
        ),
    ),
    ("lower_league", re.compile(r"\bserie [cd]\b|세리에 ?[cd]\b", _FLAGS)),
)
# "Headline | A - B | Highlights ...": the video of one match, whatever its headline says about
# the season or history. Only these words are passed over; "BEST GOALS OF THE SEASON" is held.
_MATCH_HIGHLIGHT = re.compile(
    r"\|[^|]+[-–][^|]+\|\s*(?:extended |cinematic )?highlights\b", _FLAGS
)
_HEADLINE_TALK = re.compile(r"\bof the (?:week|month|season)\b|\bhistory\b", _FLAGS)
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
    48: re.compile(r"efl ?컵|카라바오|carabao|efl cup|잉글랜드 ?리그 ?컵", _FLAGS),
    140: re.compile(r"라리가|la ?liga", _FLAGS),
    143: re.compile(r"코파 ?델 ?레이|국왕컵|copa del rey", _FLAGS),
    135: re.compile(r"세리에|serie a", _FLAGS),
    # Not inside "수페르코파 이탈리아나" / "Supercoppa Italiana" / "Super Coppa Italiana" (547).
    137: re.compile(
        r"(?<!수페르)(?<!수페르 )코파 ?이탈리아|(?<!super)(?<!super )coppa italia\b", _FLAGS
    ),
    78: re.compile(r"분데스 ?리가|bundesliga", _FLAGS),
    81: re.compile(r"포칼|pokal", _FLAGS),
    61: re.compile(r"(?<![가-힣a-z])리그 ?1(?!\d)|ligue ?1(?!\d)", _FLAGS),
    66: re.compile(r"쿠프 ?드 ?프랑스|coupe de france", _FLAGS),
    2: re.compile(r"챔피언스 ?리그|챔스|\bucl\b|champions league", _FLAGS),
    3: re.compile(r"유로파|europa league|\buel\b", _FLAGS),
    848: re.compile(r"컨퍼런스|conference league|\buecl\b", _FLAGS),
    # Super cups by their own name only: "슈퍼컵" / "Super Cup" alone may be any of them
    # (`UNCLEAR_CUP`).
    528: re.compile(r"커뮤니티 ?실드|community shield", _FLAGS),
    529: re.compile(
        r"베켄바워 ?슈퍼컵|독일 ?슈퍼컵|beckenbauer[ -]?super ?cup|dfl[ -]?super ?cup", _FLAGS
    ),
    531: re.compile(r"(?:uefa|유럽) ?슈퍼컵|uefa super ?cup", _FLAGS),
    547: re.compile(
        r"수페르 ?코파 ?이탈리아|이탈리아 ?슈퍼컵|super ?coppa italian|ea sports ?fc super ?cup",
        _FLAGS,
    ),
    556: re.compile(r"수페르 ?코파 ?데 ?에스파|스페인 ?슈퍼컵|supercopa de espa", _FLAGS),
    526: re.compile(r"트로페 ?데 ?샹피옹|프랑스 ?슈퍼컵|troph[ée]e des champions", _FLAGS),
}
# Competitions a title need not name: the leagues and UEFA cups the channels are read for. A
# cup's video always names the cup (2026-12-24, checked on the held titles); one that does not
# is held, so a wide `competition_ids` never links a league or friendly clip to a cup match.
UNNAMED_COMPETITIONS = frozenset({39, 140, 135, 78, 61, 2, 3, 848})
# A cup without saying which ("[SPFL 리그컵]", "Supercopa"): with no cup of COMPETITION_WORDS
# beside it, the video fits no match - not a cup's, nor the league match of the same teams.
UNCLEAR_CUP = re.compile(
    r"리그 ?컵|league cup|슈퍼 ?컵|super ?cup|supercopa|super ?coppa|수페르 ?코파", _FLAGS
)
# The Bundesliga channel's "Supercup", said of its own: alone in its part of the title but for
# a year, not "Swiss Super Cup" or "Super Cup Austria" (Codex N19).
_PLAIN_SUPER_CUP = re.compile(
    r"(?:(?<=^)|(?<=[|:,(\[–—-])|(?<=[|:,(\[–—-] )|(?<=\bthe )|(?<=\bgerman ))super ?cup\b"
    r"(?=\s*(?:(?:20)?\d\d(?:/\d\d)?\s*)?(?:$|[|:,)\]!?–—-]|final\b|highlights?\b))",
    _FLAGS,
)
_SUPER_CUP = re.compile(r"\bsuper ?cup\b", _FLAGS)
ROUND_PATTERNS = (
    re.compile(r"(\d{1,2})(?:r\b| ?라운드| ?주차)", _FLAGS),
    re.compile(
        r"\b(?:matchweek|matchday|gameweek|md|gw|round|jornada|giornata|spieltag|journée)\s*(\d{1,2})\b",
        _FLAGS,
    ),
    # "22ª GIORNATA", "34ème journée", "1ère journée".
    re.compile(
        r"(?<!\d)(\d{1,2}) ?(?:ª|[èe]me|[èe]?re|e) (?:giornata|jornada|journ[ée]e)\b", _FLAGS
    ),
)
# The highlights of one match on Ligue 1's own channel in 2025-26: a headline, then the round.
# "TOUS LES BUTS de la 26ème journée | Ligue 1" and "... | Top Skills - 25e journée" are not.
LIGUE_1 = 61
_ROUND_HEADLINE = re.compile(
    r"^[^|]+\|\s*\d{1,2} ?(?:[èe]me|[èe]?re|e) journ[ée]e\s*-\s*ligue ?1(?!\d)[^|]*$", _FLAGS
)
# Club initials of those headlines; read there only (elsewhere they are words or other clubs).
_HEADLINE_INITIALS: Mapping[str, int] = {
    "OM": 81,
    "OL": 80,
    "LOSC": 79,
    "PFC": 114,
    "AJA": 108,
    "HAC": 111,
    "TFC": 96,
    "RCSA": 95,
    "ASM": 91,
}
# "25-26", "26/27" and "2016/17" (an old match re-edited with the same two teams).
SEASON_PATTERN = re.compile(r"(?<!\d)(?:20)?(\d{2})\s*[-/]\s*(\d{2})(?!\d)")
FIXTURE_ROUND = re.compile(r"^Regular Season - (\d+)$")
# Rounds known to be played over two legs, under one provider name for both (stored fixtures of
# 2025-26 and 2026-27 read 2026-12-15): UEFA club competitions only. Any other round - none,
# a league stage, a name not seen yet - has no legs (Codex N1).
TWO_LEG_COMPETITIONS = frozenset({2, 3, 848})
TWO_LEG_ROUNDS = frozenset(
    {
        "1st Qualifying Round",
        "2nd Qualifying Round",
        "3rd Qualifying Round",
        "Play-offs",
        "Playoff round",
        "Round of 32",
        "Round of 16",
        "Quarter-finals",
        "Semi-finals",
    }
)
# Domestic cups whose semi-finals are played home and away: EFL Cup, Coppa Italia, Copa del Rey
# (stored fixtures of 2025-26, and 2026-27 of the EFL Cup). Their other rounds are one match;
# an FA Cup replay is not a second leg.
TWO_LEG_SEMI_FINALS = frozenset({48, 137, 143})
LEG_PATTERNS = (
    (
        1,
        re.compile(
            r"\b(?:1st|first)\s+leg\b|1 ?차전|\bida\b|\bandata\b|\baller\b|hinspiel", _FLAGS
        ),
    ),
    (
        2,
        re.compile(
            r"\b(?:2nd|second)\s+leg\b|2 ?차전|\bvuelta\b|\britorno\b|\bretour\b|r[üu]ckspiel",
            _FLAGS,
        ),
    ),
)
# "2 - 2", "(1-2)", "4:0" — not a season ("25-26") and not part of "2026/27".
SCORE_PATTERN = re.compile(r"(?<![\d/:.])(\d{1,2})\s*([-–:])\s*(\d{1,2})(?![\d/:.])")
# Not the match score: an aggregate or a shoot-out named right before or after it.
_NOT_SCORE_BEFORE = re.compile(
    r"(agg(?:regate)?|합계|합산|총합|pk|p\.?s\.?o|pens?|penalties|승부차기|shoot-?out)\W*$", _FLAGS
)
_NOT_SCORE_AFTER = re.compile(
    r"^\W*(agg(?:regate)?\b|합계|합산|총합|pk\b|p\b|pso\b|pens?\b|penalties|on pen|승부차기)",
    _FLAGS,
)
MAX_GOALS = 15
# A video of (or a headline about) a penalty shoot-out: its match was decided by one. "Shootout"
# alone is also said of a match with many goals.
_SHOOTOUT = re.compile(
    r"승부차기|penalty shoot-?out|\b(?:full|entire|whole|uncut|unedited)\W+(?:\w+\W+)?shoot-?out",
    _FLAGS,
)
# "No shootout needed", "승부차기 없이": says that there was none.
_NO_SHOOTOUT = re.compile(
    r"\b(?:no|without|avoid\w*)\W+(?:(?:an?|the|need for)\W+)*(?:penalty )?shoot-?outs?\b|"
    r"승부차기 ?(?:없|안 ?가|가지 ?않|피)",
    _FLAGS,
)
# "won on penalties": decided by a shoot-out, unlike "two penalties" or "PK 2-1".
_ON_PENALTIES = re.compile(r"\bon pen(?:s|alties)\b", _FLAGS)
# The title's own words for who won: a shoot-out score beside them may be the winner's first.
_WINNER_NAMED = re.compile(
    r"\b(?:wins?|won|beats?|through|advances?|progress|knock)\b|승리|진출|꺾|제압|우승", _FLAGS
)
# "Pens 7-6", "승부차기 4:3", "(4-3 PK)"; not part of a date ("PK 08-12-2026").
_PENS_SCORE = re.compile(
    r"(?:\bpk|\bp\.?s\.?o|\bpens?|penalties|승부차기|shoot-?out)[\s:(]{0,3}"
    r"(\d{1,2})\s*[-–:]\s*(\d{1,2})(?!\d|\s?[-–:/.]\s?\d)|"
    r"(?<![\d/.:-])(\d{1,2})\s*[-–:]\s*(\d{1,2})\s*(?:on )?"
    r"(?:pk\b|pso\b|pens?\b|penalties|승부차기)",
    _FLAGS,
)
# Serie A's own channel adds the shoot-out to the score: "NAPOLI-COMO 7-8 dcr" / "7-8 (AP)" is
# 1-1 and 6-7 on penalties ("dopo i calci di rigore", "after penalties"). Read right after the
# score only.
_WITH_PENS_AFTER = re.compile(r"\s*\(?(?:d\.?c\.?r|ap)\b", _FLAGS)
# "dcr" says there was a shoot-out; "AP" is also extra time in French ("après prolongation").
_DCR = re.compile(r"\d\s*\(?d\.?c\.?r\b", _FLAGS)
# A team name followed by "B" / "II" ("Real Madrid B", "Barcelona II", "레알 B").
_RESERVE_EN = re.compile(r"\s*(?:b|ii)(?![0-9a-z])")
# After a Korean name, read in the text with its spaces ("레알 B", "레알B vs ..." but not
# "레알 - Barcelona").
_RESERVE_KO = re.compile(r"\s*(?:b|ii|2군)(?![0-9a-z])")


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
    goals_home: int | None = None
    goals_away: int | None = None
    pens_home: int | None = None
    pens_away: int | None = None


@dataclass(frozen=True)
class TeamScan:
    teams: set[int]
    ambiguous: bool  # one name stands for two teams ("Milan" of AC Milan and Inter)
    reserve: bool  # a team name followed by "B" / "II"
    # The team named right before the title's one score (the other named right after it): the
    # order the score follows. None when it cannot be told.
    first: int | None = None
    # The match of a title with three names, two of them joined ("A vs B"): see `_joined_pair`.
    pair: frozenset[int] | None = None
    # The title joins its two teams ("A vs B", "A FC - 1. FC B"), not just mentions both.
    joined: bool = False
    # The team named first where the title joins the two: the home team. None when not told.
    home: int | None = None


@dataclass(frozen=True)
class ChannelRef:
    channel_id: str
    tier: str
    competition_ids: frozenset[int]
    # Rights of a season that are recorded on their own (seed SEASON_COMPETITIONS).
    by_season: Mapping[int, frozenset[int]] = field(default_factory=dict)
    # Ligue 1's own channel: titles of a headline and the round (`_ROUND_HEADLINE`).
    round_headlines: bool = False
    # The super cup its titles call "Supercup" and no more (the Bundesliga's own channel).
    own_super_cup: int | None = None

    def shows(self, fixture: FixtureRef) -> bool:
        rights = self.by_season.get(fixture.season, self.competition_ids)
        return fixture.competition_id in rights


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
    def _longest(hits: list[tuple[int, int, int]]) -> tuple[list[tuple[int, int, int]], bool]:
        kept: list[tuple[int, int, int]] = []
        ambiguous = False
        for start, end, team in sorted(hits, key=lambda h: (h[0] - h[1], h[0])):
            same = [k for k in kept if (k[0], k[1]) == (start, end)]
            if same:
                ambiguous = ambiguous or any(k[2] != team for k in same)
            elif not any(start < e and s < end for s, e, _ in kept):
                kept.append((start, end, team))
        return kept, ambiguous

    def teams(self, text: str) -> set[int]:
        return self.scan(text).teams

    def scan(self, text: str) -> TeamScan:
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
        single_hits: dict[str, set[int]] = {}
        for pattern, team in self._ko_single:
            if pattern.search(folded):
                single_hits.setdefault(pattern.pattern, set()).add(team)
        ko, ko_ambiguous = self._longest(ko_hits)
        en, en_ambiguous = self._longest(en_hits)
        teams = (
            {t for *_, t in ko}
            | {t for *_, t in en}
            | {t for group in single_hits.values() for t in group}
        )
        # Where each compact character stands in the folded text (Korean hits are compact).
        kept = [i for i, ch in enumerate(folded) if re.match(r"[0-9a-z가-힣]", ch)]
        reserve = any(_RESERVE_EN.match(folded, end) for _, end, _ in en) or any(
            end and _RESERVE_KO.match(folded, kept[end - 1] + 1) for _, end, _ in ko
        )
        ambiguous = ko_ambiguous or en_ambiguous or any(len(g) > 1 for g in single_hits.values())
        hits = [(kept[s], kept[e - 1] + 1, t) for s, e, t in ko if e] + en
        pair = _joined_pair(folded, hits, teams)
        first = _team_before_score(folded, hits, set(pair) if pair else teams)
        joined = bool(pair) or (len(teams) == 2 and _joined(folded, hits))
        home = _team_joined_first(folded, hits, set(pair) if pair else teams)
        return TeamScan(teams, ambiguous, reserve, first, pair, joined, home)


def video_kind(title: str) -> str | None:
    if HIGHLIGHT.search(title):
        return "highlight"
    if KEY_MOMENTS.search(title):
        return "key_moments"
    return None


def hold_reason_of(title: str) -> str | None:
    if _MATCH_HIGHLIGHT.search(title):
        title = _HEADLINE_TALK.sub(" ", title)
    for reason, pattern in HOLD_RULES:
        if pattern.search(title):
            return reason
    return None


def _named_competitions(text: str) -> set[int]:
    return {cid for cid, pattern in COMPETITION_WORDS.items() if pattern.search(text)}


def _names_an_unclear_cup(text: str) -> bool:
    return bool(UNCLEAR_CUP.search(text)) and _named_competitions(text) <= UNNAMED_COMPETITIONS


def _with_own_super_cup(title: str, channel: ChannelRef) -> str:
    """The title with the channel's plain "Supercup" written out, when it names no other cup."""
    if channel.own_super_cup != 529 or not _names_an_unclear_cup(title):
        return title
    written = _PLAIN_SUPER_CUP.sub("DFL-Supercup", title)
    # One left over is some other super cup: the title stays unclear.
    return title if _SUPER_CUP.search(written.replace("DFL-Supercup", "")) else written


def _pens_scores(text: str) -> set[tuple[int, ...]]:
    return {tuple(int(g) for g in m.groups() if g is not None) for m in _PENS_SCORE.finditer(text)}


def _says_shootout(text: str, fixture: FixtureRef) -> bool:
    """The title says a shoot-out decided the match. "PK 2-1" may be a penalty goal and the
    match score, so a score equal to the match's own proves nothing (Codex N20)."""
    text = _NO_SHOOTOUT.sub(" ", text)
    if _SHOOTOUT.search(text) or _ON_PENALTIES.search(text) or _DCR.search(text):
        return True
    own = (fixture.goals_home, fixture.goals_away)
    return any(score not in (own, own[::-1]) for score in _pens_scores(text))


def _pens_disagree(text: str, fixture: FixtureRef, first: int | None) -> bool:
    """The title's shoot-out score against the stored one, in the title's team order when known.
    Two different scores cannot both be right (Codex N20)."""
    named = _pens_scores(text)
    if len({tuple(sorted(score)) for score in named}) > 1:
        return True
    if fixture.pens_home is None or fixture.pens_away is None or len(named) != 1:
        return False
    score, stored = named.pop(), (fixture.pens_home, fixture.pens_away)
    if first == fixture.home_team_id:
        return score != stored
    if first == fixture.away_team_id:
        return score != stored[::-1]
    return score not in (stored, stored[::-1])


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


def _named_leg(text: str) -> int | None:
    for leg, pattern in LEG_PATTERNS:
        if pattern.search(text):
            return leg
    return None


def _scores(text: str) -> list[re.Match[str]]:
    """Scores of the title, skipping seasons, times, aggregates and shoot-outs."""
    found = []
    for match in SCORE_PATTERN.finditer(text):
        first, sep, second = match.groups()
        a, b = int(first), int(second)
        if len(first) == 2 and len(second) == 2 and (a + 1) % 100 == b:
            continue  # a season ("25-26")
        if sep == ":" and len(second) == 2:
            continue  # a time ("20:45")
        if a > MAX_GOALS or b > MAX_GOALS:
            continue
        before, after = text[max(0, match.start() - 16) : match.start()], text[match.end() :]
        if _NOT_SCORE_BEFORE.search(before) or _NOT_SCORE_AFTER.match(after):
            continue
        found.append(match)
    return found


def _named_score(text: str) -> tuple[int, int] | None:
    """The title's score; None when there is none or two different ones."""
    scores = {(int(m.group(1)), int(m.group(3))) for m in _scores(text)}
    return scores.pop() if len(scores) == 1 else None


_GAP = re.compile(r"[^0-9a-z가-힣]*")
# What stands between the two teams of a match.
_JOIN = re.compile(r"\s*(?:vs?\.?|[-–]|대|\(?\d{1,2}\s*[-–:]\s*\d{1,2}\)?)\s*")
# The same with the rest of a club's name around it ("BRESTOIS 29 - 1. FC ").
_JOIN_LOOSE = re.compile(r"[^|,!?]{0,12}(?:(?<![0-9a-z])vs?(?![0-9a-z])|[-–])[^|,!?]{0,12}")
# A team right after or before one of these is part of a list or of another match.
_LISTED_BEFORE = re.compile(r"(?:[,&/+·]|(?<![0-9a-z])vs?\.?|[-–]|(?<![가-힣])대)\s*$")
_LISTED_AFTER = re.compile(r"\s*(?:[,&/+·]|vs?(?![0-9a-z])|[-–]|대(?![가-힣]))")


def _joined(folded: str, hits: Sequence[tuple[int, int, int]]) -> bool:
    return any(
        a != b and start >= end and _JOIN_LOOSE.fullmatch(folded, end, start)
        for _, end, a in hits
        for start, _, b in hits
    )


def _team_joined_first(
    folded: str, hits: Sequence[tuple[int, int, int]], teams: set[int]
) -> int | None:
    """The team before the "vs" / "-" of a title joining its two teams, None when both are."""
    if len(teams) != 2:
        return None
    firsts = {
        a
        for _, end, a in hits
        for start, _, b in hits
        if {a, b} == teams and start >= end and _JOIN_LOOSE.fullmatch(folded, end, start)
    }
    return firsts.pop() if len(firsts) == 1 else None


def _joined_pair(
    folded: str, hits: Sequence[tuple[int, int, int]], teams: set[int]
) -> frozenset[int] | None:
    """The match of a title that names three teams but joins only two of them, once. The third
    is then part of a player's name ("비르츠", "윌리엄스 바넷") or a passing mention ("맨유전 골이
    생각나는"). None when it is listed or joined too: the title may show several matches."""
    if len(teams) != 3 or {t for *_, t in hits} != teams:
        return None
    pairs = {
        frozenset((a, b))
        for _, end, a in hits
        for start, _, b in hits
        if a != b and start >= end and _JOIN.fullmatch(folded, end, start)
    }
    if len(pairs) != 1:
        return None
    pair = pairs.pop()
    others = [(s, e) for s, e, t in hits if t not in pair]
    if any(_LISTED_BEFORE.search(folded[:s]) or _LISTED_AFTER.match(folded, e) for s, e in others):
        return None
    return pair


def _team_before_score(
    folded: str, hits: Sequence[tuple[int, int, int]], teams: set[int]
) -> int | None:
    """The team named right before the one score when the other is named right after it."""
    scores = _scores(folded)
    if len(teams) != 2 or len(scores) != 1:
        return None
    start, end = scores[0].span()
    before = {t for s, e, t in hits if e <= start and _GAP.fullmatch(folded, e, start)}
    after = {t for s, e, t in hits if s >= end and _GAP.fullmatch(folded, end, s)}
    if len(before) == 1 and len(after) == 1 and before != after and before | after == teams:
        return before.pop()
    return None


def _leg_of(fixture: FixtureRef, fixtures: Sequence[FixtureRef]) -> int | None:
    """1 or 2 for a knockout tie whose both stored meetings in this competition and season are
    known (around a match the stored fixtures reach 60 days either side); None otherwise (a
    league round, a missing leg) — a title naming a leg is then not taken on trust."""
    two_legs = (
        fixture.competition_id in TWO_LEG_COMPETITIONS and fixture.round in TWO_LEG_ROUNDS
    ) or (fixture.competition_id in TWO_LEG_SEMI_FINALS and fixture.round == "Semi-finals")
    if not two_legs:
        return None
    pair = {fixture.home_team_id, fixture.away_team_id}
    # A cancelled match is no leg; a postponed or abandoned one leaves the order open (Codex N21).
    # One tie: the same round name too (a quarter-final and a final of the same pair are not
    # two legs, Codex A1).
    meetings = sorted(
        (f.kickoff_at, f.home_team_id, f.status)
        for f in fixtures
        if {f.home_team_id, f.away_team_id} == pair
        and f.status != "cancelled"
        and f.competition_id == fixture.competition_id
        and f.season == fixture.season
        and f.round == fixture.round
        and abs(f.kickoff_at - fixture.kickoff_at) <= HISTORY
    )
    own = (fixture.kickoff_at, fixture.home_team_id, fixture.status)
    if len(meetings) != 2 or own not in meetings:
        return None
    if any(status in ("postponed", "abandoned") for *_, status in meetings):
        return None
    # Two times and each team at home once: one match stored twice is not two legs (Codex N12).
    (first_at, first_home, _), (second_at, second_home, _) = meetings
    if first_at == second_at or first_home == second_home:
        return None
    return meetings.index(own) + 1


def _score_disagrees(text: str, fixture: FixtureRef, first: int | None = None) -> bool:
    """The title's score against the match: in the title's team order when known, otherwise
    either order."""
    score = _named_score(text)
    if score is None or fixture.goals_home is None or fixture.goals_away is None:
        return False
    results = {(fixture.goals_home, fixture.goals_away)}
    if (
        fixture.finish_type == "pen"
        and fixture.pens_home is not None
        and fixture.pens_away is not None
        and all(_WITH_PENS_AFTER.match(text, m.end()) for m in _scores(text))
    ):
        results.add(
            (fixture.goals_home + fixture.pens_home, fixture.goals_away + fixture.pens_away)
        )
    if first == fixture.home_team_id:
        return score not in results
    if first == fixture.away_team_id:
        return score[::-1] not in results
    return score not in results and score[::-1] not in results


def _clues_disagree(
    text: str,
    fixture: FixtureRef,
    fixtures: Sequence[FixtureRef] = (),
    first: int | None = None,
    unordered_score: bool = True,
) -> str | None:
    """Why the title's clues do not fit the match, or None. `unordered_score=False`: a score
    whose team order is unknown is not a clue (ruling a rival out needs the order, Codex A1)."""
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
    leg = _named_leg(text)
    if leg is not None:
        fixture_leg = _leg_of(fixture, fixtures or (fixture,))
        if fixture_leg is None:
            return "leg_unknown"
        if leg != fixture_leg:
            return "leg_mismatch"
    if (first is not None or unordered_score) and _score_disagrees(text, fixture, first):
        return "score_mismatch"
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
    if channel.round_headlines and _ROUND_HEADLINE.match(title):
        own_league = [f for f in fixtures if channel.shows(f)]
        return _decide_headline(title, published_at, own_league, index)
    title = _with_own_super_cup(title, channel)
    kind = video_kind(title)
    reason = hold_reason_of(title)
    if reason:
        return Decision("held", None, kind, reason)
    if kind is None:
        return Decision("held", None, None, "not_highlight")
    if published_at is None:
        return Decision("held", None, kind, "no_upload_time")
    scan = index.scan(title)
    teams = scan.teams
    if scan.ambiguous:
        return Decision("held", None, kind, "ambiguous_team")
    if scan.reserve:
        return Decision("held", None, kind, "youth")
    if len(teams) < 2:
        return Decision("held", None, kind, "one_team" if teams else "no_team")
    if scan.pair:
        teams = set(scan.pair)
    if len(teams) > 2:
        return Decision("held", None, kind, "many_teams")
    if _names_an_unclear_cup(title) or len(_named_competitions(title) - UNNAMED_COMPETITIONS) > 1:
        return Decision("held", None, kind, "unclear_cup")
    nearby = [
        f
        for f in fixtures
        if {f.home_team_id, f.away_team_id} == teams
        and f.kickoff_at <= published_at <= f.kickoff_at + MATCH_SPAN + AFTER_MATCH
    ]
    if not nearby:
        return Decision("held", None, kind, "no_match_in_window")
    own = [f for f in nearby if channel.shows(f)]
    if not own:
        return Decision("held", None, kind, "competition_outside_channel")
    first = scan.first
    agreeing = [f for f in own if _clues_disagree(title, f, fixtures, first) is None]
    if not agreeing:
        return Decision("held", None, kind, _clues_disagree(title, own[0], fixtures, first))
    if len(agreeing) > 1:
        return Decision("held", None, kind, "several_matches")
    fixture = agreeing[0]
    # Judged by the match it would be linked to: a later meeting of the same teams in another
    # competition does not make an old mention timely (Codex N2 2026-12-24).
    if not scan.joined and published_at > fixture.kickoff_at + MATCH_SPAN + PLAIN_AFTER_MATCH:
        return Decision("held", None, kind, "late_mention")
    if fixture.status == "finished":
        if fixture.finish_type != "pen" and _says_shootout(title, fixture):
            return Decision("held", None, kind, "no_shootout")
        # The order is read with the shoot-out score taken out ("Inter 1-1 (7-6 pens) Lazio");
        # that of "Inter vs Lazio" counts unless the title names a winner.
        order = index.scan(_PENS_SCORE.sub(" ", title)).first
        if order is None and not _WINNER_NAMED.search(title):
            order = scan.home
        if fixture.finish_type == "pen" and (
            _pens_disagree(title, fixture, order) or _score_disagrees(title, fixture, order)
        ):
            return Decision("held", None, kind, "score_mismatch")
    # Every other match this video could show — another competition's meeting in the window,
    # an earlier meeting (leg, replay, league + cup) — must be ruled out by the title.
    rivals = [
        f
        for f in fixtures
        if f.id != fixture.id
        and {f.home_team_id, f.away_team_id} == teams
        and (f in nearby or fixture.kickoff_at - HISTORY <= f.kickoff_at < fixture.kickoff_at)
    ]
    if scan.home == fixture.home_team_id:
        rivals = [f for f in rivals if f.home_team_id == scan.home]
    # A leg we cannot tell for the rival does not rule it out.
    if any(
        _clues_disagree(title, r, fixtures, first, unordered_score=False) in (None, "leg_unknown")
        for r in rivals
    ):
        return Decision("held", None, kind, "needs_clue")
    # Last, so that an unnamed title near a cup match stays unclear instead of falling to the
    # league match beside it.
    words = COMPETITION_WORDS.get(fixture.competition_id)
    if fixture.competition_id not in UNNAMED_COMPETITIONS and not (words and words.search(title)):
        return Decision("held", None, kind, "cup_not_named")
    return _by_status(fixture, kind)


def _by_status(fixture: FixtureRef, kind: str | None) -> Decision:
    if fixture.status in UNDECIDED:
        return Decision("pending", None, kind, "match_not_finished")
    if fixture.status != "finished" or fixture.finish_type not in NORMAL_FINISHES:
        return Decision("held", None, kind, "not_normal_finish")
    return Decision("linked", fixture.id, kind, None)


def _decide_headline(
    title: str,
    published_at: datetime | None,
    fixtures: Sequence[FixtureRef],
    index: TeamIndex,
) -> Decision:
    """A `_ROUND_HEADLINE` title: the one match of the named round a named team played. A club
    of another match of that round named too ("passe DEVANT le PSG") leaves two: held."""
    kind = "highlight"
    reason = hold_reason_of(title)
    if reason:
        return Decision("held", None, kind, reason)
    # Its round is a league round: a title naming a cup too is not told apart (Codex N19).
    if UNCLEAR_CUP.search(title) or _named_competitions(title) - {LIGUE_1}:
        return Decision("held", None, kind, "competition_mismatch")
    if published_at is None:
        return Decision("held", None, kind, "no_upload_time")
    scan = index.scan(title)
    if scan.ambiguous:
        return Decision("held", None, kind, "ambiguous_team")
    teams = scan.teams | {
        team
        for initials, team in _HEADLINE_INITIALS.items()
        if re.search(rf"(?<!\w){initials}(?!\w)", title)
    }
    if not teams:
        return Decision("held", None, kind, "no_team")
    season, title_round = _named_season(title), _named_round(title)
    # No leg is read: "le RETOUR de Pogba" is a comeback.
    matches = [
        f
        for f in fixtures
        if f.competition_id == LIGUE_1
        and season in (None, f.season)
        and f.round == f"Regular Season - {title_round}"
        and teams & {f.home_team_id, f.away_team_id}
        and f.kickoff_at <= published_at <= f.kickoff_at + MATCH_SPAN + AFTER_MATCH
    ]
    if not matches:
        return Decision("held", None, kind, "no_match_in_window")
    if len(matches) > 1:
        return Decision("held", None, kind, "several_matches")
    return _by_status(matches[0], kind)


def rank(tier: str, kind: str | None) -> int:
    """Lower is better: highlights before key moments (one goal is not the match), domestic
    before overseas within each (2026-12-22)."""
    return (0 if kind == "highlight" else 2) + (0 if tier == "domestic" else 1)


def video_tab_shown(status: str, links_enabled: bool) -> bool:
    """The video tab is drawn, dimmed unless `video_tab_open`, wherever the record tabs are
    (2026-12-22): live and finished matches; before kickoff there is no tab row."""
    return links_enabled and status in ("live", "finished")


def video_tab_open(status: str, finish_type: str | None, links_enabled: bool) -> bool:
    """The video tab exists for a normal finish only, and only while the switch is on."""
    return links_enabled and status == "finished" and finish_type in NORMAL_FINISHES
