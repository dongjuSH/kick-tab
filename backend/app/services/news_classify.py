"""Rule-based news classification (PRD 17장, NEWS-002·003, P-08). No AI, no article body.

Only the title and the provider description are read. Missing an article is preferred to
a wrong label:
- a competition badge needs an explicit competition name in the text, and the story must be
  about it: the headline names the competition, or names a team playing in that very
  competition this season; a team's league or next opponent alone is never used;
- UEFA wins over a domestic league named in the same article; two domestic leagues and no
  UEFA is ambiguous (no badge);
- other confederations (AFC·CAF…) and other-country leagues invalidate the matching
  evidence; women's football and other sports exclude the article;
- teams are linked only by unambiguous aliases (team_aliases.for_news), several per article.
"""

import html
import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

_TAG = re.compile(r"<[^>]*>")
_COMPACT_DROP = re.compile(r"[\s.\-·'’`_/&()\[\]「」『』\"“”,:;!?…]+")


def plain_text(value: str) -> str:
    """Provider text without <b> tags and HTML entities."""
    return html.unescape(_TAG.sub("", value or "")).strip()


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return unicodedata.normalize("NFC", stripped).casefold()


def _compact(text: str) -> str:
    return _COMPACT_DROP.sub("", _fold(text))


@dataclass(frozen=True)
class CompetitionRule:
    """Explicit names of one competition. UEFA's three competitions are kept apart so a
    team's participation is checked against the competition actually named."""

    competition_id: int
    badge: str
    # Matched in the compact text (Korean, no spaces) / as whole words (English).
    ko: tuple[str, ...]
    en: tuple[str, ...]
    # Names that may mean another competition too ("슈퍼컵": UEFA's or a country's): they
    # count only for a headline club that plays this very competition, never on their own.
    weak_ko: tuple[str, ...] = ()
    weak_en: tuple[str, ...] = ()

    def names(self, weak: bool) -> tuple[tuple[str, ...], tuple[str, ...]]:
        if not weak:
            return self.ko, self.en
        return self.ko + self.weak_ko, self.en + self.weak_en


# Badges are the menu's leagues and UEFA (user decision 2026-12-03): a league badge is that
# league's news only; UEFA covers all four UEFA club competitions, the Super Cup included.
COMPETITION_RULES: tuple[CompetitionRule, ...] = (
    CompetitionRule(39, "EPL", ("프리미어리그",), ("premier league", "epl")),
    CompetitionRule(140, "LaLiga", ("라리가", "프리메라리가"), ("laliga", "la liga")),
    CompetitionRule(135, "SerieA", ("세리에a",), ("serie a",)),
    CompetitionRule(78, "Bundesliga", ("분데스리가",), ("bundesliga",)),
    CompetitionRule(61, "Ligue1", ("리그앙",), ("ligue 1", "ligue1")),
    CompetitionRule(2, "UEFA", ("챔피언스리그", "챔스"), ("champions league", "ucl")),
    CompetitionRule(3, "UEFA", ("유로파리그",), ("europa league", "uel")),
    CompetitionRule(848, "UEFA", ("컨퍼런스리그", "콘퍼런스리그"), ("conference league", "uecl")),
    CompetitionRule(
        531, "UEFA", ("uefa슈퍼컵", "유럽슈퍼컵"), ("uefa super cup",),
        ("슈퍼컵",), ("super cup", "supercup"),
    ),
)

# Competitions with no badge (user decision 2026-12-03): domestic cups and super cups (the
# menu says "프리미어리그", not "잉글랜드"), FIFA tournaments and national-team football, and
# friendlies / pre-season games (Codex 2026-12-03: two Premier League clubs in a pre-season
# friendly got the EPL badge). Their stories go to team news only. Named in the headline,
# or in the description before any competition, they leave the article without a badge;
# named anywhere they stop the badge being guessed from the clubs' league.
OTHER_COMPETITIONS = (
    r"fa컵|카라바오컵|efl컵|리그컵|커뮤니티실드|코파델레이|국왕컵|스페인슈퍼컵|수페르코파|"
    r"코파이탈리아|이탈리아슈퍼컵|독일컵|포칼|독일슈퍼컵|dfl슈퍼컵|쿠프드프랑스|프랑스컵|"
    r"트로페데샹피옹|프랑스슈퍼컵|월드컵|아시안컵|대표팀|국가대표|a매치|네이션스리그|올림픽|"
    r"facup|carabaocup|eflcup|leaguecup|communityshield|copadelrey|supercopa|coppaitalia|"
    r"supercoppa|dfbpokal|dflsupercup|coupedefrance|tropheedeschampions|worldcup|asiancup|"
    r"nationsleague|친선|프리시즌|평가전|friendl|preseason"
)
DOMESTIC_LEAGUES = frozenset(r.competition_id for r in COMPETITION_RULES if r.badge != "UEFA")

_OTHER_COUNTRY = (
    "러시아|우크라이나|이집트|인도|카자흐스탄|벨라루스|아르메니아|바레인|쿠웨이트|이라크|요르단|"
    "레바논|시리아|팔레스타인|가나|케냐|탄자니아|우간다|잠비아|말라위|홍콩|캐나다|싱가포르|"
    "스코틀랜드|북아일랜드|웨일스|몰타|오스트리아|브라질|에콰도르|볼리비아|베트남|태국"
)

# Compact-text patterns showing the text may mean another competition: any match drops
# that badge's evidence for the whole article.
BADGE_EXCLUDES: dict[str, tuple[str, ...]] = {
    "UEFA": (
        # Latin codes only as whole tokens ("lafc" is a club, not the AFC).
        r"(?<![a-z])(afc|caf|ofc|concacaf)(?![a-z])|아시아|아시안|아프리카|북중미|오세아니아|k리그",
        # AFC Champions League Elite / Two ("ACL" alone also means a knee ligament).
        r"acl(엘리트|2)|챔피언스리그(엘리트|2)",
    ),
    "EPL": (rf"({_OTHER_COUNTRY}|인디언|다트)프리미어리그", r"프리미어리그2"),
    "LaLiga": (r"라리가2",),
    "SerieA": (rf"({_OTHER_COUNTRY})세리에a",),
    "Bundesliga": (rf"({_OTHER_COUNTRY}|2)분데스리가", r"분데스리가2"),
}

# The story happens in a league outside the supported ones (e.g. a former Premier League
# player now in MLS): a competition named only as background is not the subject.
OTHER_LEAGUE_CONTEXT = (
    r"(?<![a-z])(lafc|mls)(?![a-z])|메이저리그사커|인터마이애미|서부컨퍼런스|동부컨퍼런스|"
    r"알나스르|알힐랄|알이티하드|사우디프로리그|j리그|중국슈퍼리그"
)

_CLAUSE_BOUNDARY = re.compile(r"[,.;!?…]+")
_BACKGROUND = re.compile(
    r"출신|시절|과거|전직|옛\s|\b전\s+|몸담았|활약했|회상|비교|지난해|"
    r"전\s*소속|\bformer\b|\bpreviously\b|\bcompared\b", re.IGNORECASE
)


def subject_text(value: str) -> str:
    """A historical/comparative clause alone is insufficient evidence for a badge."""
    return " ".join(
        clause for clause in _CLAUSE_BOUNDARY.split(plain_text(value))
        if not _BACKGROUND.search(clause)
    )


def names_other_competition(*texts: str) -> bool:
    return bool(re.search(OTHER_COMPETITIONS, _parts(*texts)[1]))


def other_league(*texts: str) -> bool:
    folded, compact = _parts(*texts)
    return bool(re.search(OTHER_LEAGUE_CONTEXT, folded) or re.search(OTHER_LEAGUE_CONTEXT, compact))

# Women's football is out of scope (P-08): the whole article is dropped before any team is
# linked, since the aliases name the men's clubs (남녀 대회 혼동 배제).
WOMEN_MARKERS = (
    # "라리가F" (Liga F), not "프리메라리가 FC바르셀로나" once spaces are gone.
    r"여자축구|여자부|여자팀|wsl|위민|라리가f(?!c)|"
    r"(여자|여성)(프리미어리그|라리가|프리메라리가|세리에a|분데스리가|리그앙|챔피언스리그|챔스)"
)

# A competition name alone (e.g. a sponsor's "UEFA Champions League" partnership) is not
# football news: the article must also name a team or one of these match/club words.
FOOTBALL_CONTEXT = (
    "축구", "경기", "골", "감독", "선수", "득점", "승리", "패배", "무승부", "라운드", "강전",
    "조별", "리그페이즈", "원정", "이적", "부상", "선발", "우승", "결승",
    # 2026-12-03 (Brave headlines often name only a player).
    "슈팅", "교체", "데뷔", "평점", "페널티", "어시스트",
)

# Articles about another sport, a game title or sports betting are dropped entirely.
OTHER_SPORTS = (
    "다트", "크리켓", "배구", "농구", "핸드볼", "e스포츠", "이스포츠", "당구", "럭비", "하키",
    "fc온라인", "fc모바일", "피파온라인", "풋볼매니저",
    "축구토토", "승무패", "프로토", "베트맨",
    # 2026-12-03 (Brave): American football ("NCAA풋볼 … 경기 프리뷰"), golf ("골프" also
    # holds "골"), motor racing ("레이싱 … 감독 선임").
    "ncaa", "nfl", "미식축구", "슈퍼볼", "골프", "레이싱", "모터스포츠", "포뮬러",
    # Baseball (2026-12-03, Brave: "골든글러브 시상식" holds "골").
    "야구", "kbo", "mlb", "골든글러브", "홈런", "투수",
)
# Search-optimised summary pages, not news (2026-12-03, Brave: "… 핵심 요약·FAQ 및 키워드
# 분석", "… 월 검색량 20 경쟁도 분석"). Read in the compact headline only.
LOW_QUALITY_TITLE = r"핵심요약|faq|키워드분석|검색량|경쟁도분석"


def _english(text: str, words: Iterable[str]) -> bool:
    return any(re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", text) for w in words)


def _mentioned(folded: str, compact: str, *, weak: bool = True) -> set[int]:
    """Competition ids named in the text, minus badges whose evidence is excluded. With
    `weak`, names that may mean another competition count too (CompetitionRule.weak_ko)."""
    excluded = {
        badge for badge, patterns in BADGE_EXCLUDES.items()
        if any(re.search(p, compact) for p in patterns)
    }
    found = set()
    for rule in COMPETITION_RULES:
        ko, en = rule.names(weak)
        if rule.badge not in excluded and (any(k in compact for k in ko) or _english(folded, en)):
            found.add(rule.competition_id)
    return found


def _parts(*texts: str) -> tuple[str, str]:
    raw = " ".join(plain_text(t) for t in texts)
    return _fold(raw), _compact(raw)


_BADGE_OF = {rule.competition_id: rule.badge for rule in COMPETITION_RULES}


def choose_badge(badges: set[str]) -> str | None:
    if "UEFA" in badges:
        return "UEFA"
    return next(iter(badges)) if len(badges) == 1 else None


def _first_named(competitions: set[int], text: str) -> int | None:
    """The competition whose name comes first in the text (None when none is named, or when
    a competition with no badge is named before it: "FA컵 4라운드… 프리미어리그 선두")."""
    folded, compact = _parts(text)
    other = re.search(OTHER_COMPETITIONS, compact)
    positions = [(other.start() / max(len(compact), 1), None)] if other else []
    for rule in COMPETITION_RULES:
        if rule.competition_id not in competitions:
            continue
        ko, en = rule.names(weak=True)
        found = [compact.find(k) / max(len(compact), 1) for k in ko if k in compact]
        for word in en:
            match = re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", folded)
            if match:
                found.append(match.start() / max(len(folded), 1))
        if found:
            positions.append((min(found), rule.competition_id))
    return min(positions, key=lambda p: p[0])[1] if positions else None


@dataclass
class AliasIndex:
    """Unambiguous news aliases: Korean by compact substring, English by whole words."""

    ko: list[tuple[str, int]] = field(default_factory=list)
    en: list[tuple[re.Pattern[str], int]] = field(default_factory=list)

    @classmethod
    def build(cls, aliases: Iterable[tuple[str, int]]) -> "AliasIndex":
        index = cls()
        for alias, team_id in aliases:
            if alias.isascii():
                word = _fold(alias).strip()
                if word:
                    pattern = re.compile(
                        rf"(?<![a-z0-9]){re.escape(word).replace(r'\ ', r'\s+')}(?![a-z0-9])"
                    )
                    index.en.append((pattern, team_id))
            else:
                compact = _compact(alias)
                if compact:
                    index.ko.append((compact, team_id))
        return index

    def teams(self, title: str, description: str) -> set[int]:
        raw = f"{plain_text(title)} {plain_text(description)}"
        folded, compact = _fold(raw), _compact(raw)
        found = {team for alias, team in self.ko if alias in compact}
        found |= {team for pattern, team in self.en if pattern.search(folded)}
        return found


@dataclass(frozen=True)
class Classification:
    badge: str | None
    team_ids: tuple[int, ...]
    excluded_reason: str | None = None

    @property
    def keep(self) -> bool:
        return self.excluded_reason is None and (self.badge is not None or bool(self.team_ids))


Participation = Mapping[int, frozenset[int]]


def subject_competitions(
    title: str, description: str, index: "AliasIndex", participation: Participation
) -> set[int]:
    """Competitions the story is about, not merely mentions (PRD 17장: 명시된 근거).

    A named competition counts when the headline names it, or when the story's subject team
    takes part in that very competition this season (a Europa League memory does not label
    a story about a club now in the Champions League). The subject team is a team in the
    headline only (2026-12-03, Brave: a description's first team is often a player's former
    club, e.g. a Rangers story naming Girona and La Liga).
    """
    original_title, original_description = title, description
    title, description = subject_text(title), subject_text(description)
    mentioned = _mentioned(*_parts(title, description)) & _mentioned(
        *_parts(original_title, original_description)
    )
    # A name in the headline counts on its own; a weak name only for a headline club that
    # plays that competition (played_by).
    in_title = _mentioned(*_parts(title), weak=False)
    title_teams = index.teams(title, "")

    def played_by(teams: Iterable[int]) -> set[int]:
        return {c for c in mentioned if any(c in participation.get(t, ()) for t in teams)}

    if other_league(original_title, original_description):
        return played_by(title_teams)
    return (mentioned & in_title) | played_by(title_teams)


def shared_league(
    title: str, description: str, index: "AliasIndex", participation: Participation
) -> str | None:
    """No competition named: two or more headline clubs that share exactly one supported
    league get that league (2026-12-03, Brave: "바르셀로나 1-0 아틀레티코" match reports).
    Clubs of one country never meet in a UEFA league phase, so a match between them is a
    league match unless a competition with no badge (a cup) is named."""
    if names_other_competition(title, description) or other_league(title, description):
        return None
    teams = index.teams(subject_text(title), "")
    if len(teams) < 2:
        return None
    shared = set(DOMESTIC_LEAGUES)
    for team in teams:
        shared &= set(participation.get(team, ()))
    return _BADGE_OF[next(iter(shared))] if len(shared) == 1 else None


def subject_badge(
    title: str, description: str, index: "AliasIndex", participation: Participation
) -> tuple[str | None, int]:
    """The badge and how many badges were possible (2026-12-03, Brave quality test).

    A competition with no badge named first in the headline (a domestic cup, a FIFA or
    national-team match) means no badge, and so does a "슈퍼컵" whose headline club is not in
    the UEFA Super Cup (a country's super cup). A competition the headline names decides
    (UEFA first when it names several). With none named anywhere, see
    `shared_league`. Otherwise, of the competitions the headline's team plays that the
    description names, the one named first decides: a league report that mentions the
    Champions League later in passing stays a league story.

    UEFA from the description alone needs a UEFA match in the headline: two clubs of
    different leagues that both play that very competition. Otherwise (a transfer or club
    story whose description names the club's European campaign) the article gets no badge
    rather than a wrong one.
    """
    if names_other_competition(title) and _first_named(
        _mentioned(*_parts(subject_text(title)), weak=False), subject_text(title)
    ) is None:
        # A cup / FIFA / national-team name comes first in the headline (a league named
        # before it still decides: "라리가 승격팀 돌풍 이끄는 'U-20 월드컵 스타'").
        return None, 0
    subjects = subject_competitions(title, description, index, participation)
    if _mentioned(*_parts(subject_text(title))) - _mentioned(
        *_parts(subject_text(title)), weak=False
    ) - subjects:
        return None, 0
    if not subjects:
        return shared_league(title, description, index, participation), 0
    badges = {_BADGE_OF[c] for c in subjects}
    in_title = subjects & _mentioned(*_parts(subject_text(title)))
    if in_title:
        return choose_badge({_BADGE_OF[c] for c in in_title}), len(badges)
    first = _first_named(subjects, subject_text(description))
    if first is None:
        # A tournament named first (or no name found): no badge rather than a guess.
        return None, 0
    if _BADGE_OF[first] == "UEFA" and not _uefa_match(first, title, index, participation):
        return None, 0
    return _BADGE_OF[first], len(badges)


def uefa_in_headline(title: str, index: "AliasIndex", participation: Participation) -> bool:
    """The headline alone supports a UEFA badge: the headline alone gets UEFA, or names two
    clubs of different leagues that both play one UEFA competition (used for stored
    articles, whose description is not kept)."""
    uefa = {r.competition_id for r in COMPETITION_RULES if r.badge == "UEFA"}
    return subject_badge(title, "", index, participation)[0] == "UEFA" or any(
        _uefa_match(c, title, index, participation) for c in uefa
    )


# A headline about a game, not about clubs meeting in the transfer market or anywhere else
# (Codex 2026-12-03: "토트넘, 레알 마드리드 수비수 영입 추진" and "… 유니폼 판매 경쟁서 승리" with
# the Champions League in the description got UEFA). A word like "승리" or "경기" alone is
# not enough: a score, "vs", a head-to-head, a result verb or a stage of the competition is.
MATCH_HEADLINE = (
    r"\d+\s?[-:대]\s?\d+|(?<![a-z])vs(?![a-z])|맞대결|무승부|비겼|꺾|격파|제압|완파|대파|"
    r"역전승|원정\s?경기|홈\s?경기|킥오프|16강|8강|4강|결승전|조별|리그\s?페이즈|플레이오프"
)
NOT_A_GAME_HEADLINE = (
    r"영입|이적|관심|협상|계약|러브콜|노린|노려|타깃|임대|하이재킹|스카우트|transfer|signing|"
    r"판매|매출|수익|재정|브랜드|스폰서|유니폼|입장권|시청률|팔로워"
)


def _uefa_match(
    competition: int, title: str, index: "AliasIndex", participation: Participation
) -> bool:
    """The headline reports a game between two or more clubs of different leagues, all in
    the competition (a transfer or business story between such clubs is not a UEFA story)."""
    folded = _fold(subject_text(title))  # spaces and "2-1" kept
    if not re.search(MATCH_HEADLINE, folded) or re.search(NOT_A_GAME_HEADLINE, folded):
        return False
    teams = index.teams(subject_text(title), "")
    if len(teams) < 2 or not all(competition in participation.get(t, ()) for t in teams):
        return False
    shared = set(DOMESTIC_LEAGUES)
    for team in teams:
        shared &= set(participation.get(team, ()))
    return not shared


def classify(
    title: str,
    description: str,
    index: "AliasIndex",
    participation: Participation | None = None,
) -> Classification:
    compact = _compact(f"{plain_text(title)} {plain_text(description)}")
    if any(word in compact for word in OTHER_SPORTS):
        return Classification(None, (), "other_sport")
    if re.search(WOMEN_MARKERS, compact):
        return Classification(None, (), "women")
    if re.search(LOW_QUALITY_TITLE, _compact(plain_text(title))):
        return Classification(None, (), "low_quality")
    badge, possible = subject_badge(title, description, index, participation or {})
    # Team news (2026-12-03, Brave test): only the headline's teams. A team found only in the
    # description was wrong in most real results (a former club, a past opponent, a club
    # the player once joined), so a headline naming no team links none.
    teams = tuple(sorted(index.teams(subject_text(title), "")))
    if not teams and not any(word in compact for word in FOOTBALL_CONTEXT):
        reason = "no_football_context"
    elif badge is None and possible > 1:
        reason = "several_leagues"
    elif badge is None and not teams:
        reason = "no_evidence"
    else:
        reason = None
    return Classification(badge, teams, reason)
