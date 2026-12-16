"""Rules that check a review before it is saved (REV, user decision 2026-12-15). No AI.

Passing is the default: football talk, club nicknames, teasing and swearing that is not aimed
at a person are never stopped. Only two results differ:

- `block`: four kinds that are plain without context — insults aimed at someone's family; set
  hate, sexual and threatening phrases; personal data by its form; an invitation to a betting
  site. Nothing is stored.
- `hold`: stored but hidden until the operator looks — a direct insult at a person, an attack
  on another member, a claim of crime about a person, an outside link, the same long text on
  many matches (`reviews.py`), or a blocked phrase written apart to get past the rules.

Single words never decide a threat ("killer pass", "the attack died"), and digits are only
joined inside one phone-shaped run, so scores, formations and dates stay free. Every example
the planning documents list is a test (`tests/test_review_rules.py`).
"""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

HoldReason = Literal["person_insult", "member_attack", "allegation", "link", "repeat", "evasion"]
# What the author and the operator read.
HOLD_LABELS: dict[str, str] = {
    "person_insult": "사람을 직접 겨냥한 욕설 확인 필요",
    "member_attack": "다른 이용자를 겨냥한 표현 확인 필요",
    "allegation": "확인되지 않은 범죄·사생활 의혹 확인 필요",
    "link": "외부 링크 확인 필요",
    "repeat": "여러 경기에 올린 같은 내용 확인 필요",
    "evasion": "주의사항에 어긋나는 표현 확인 필요",
    # Never a rule's answer: hidden by the operator after someone's request (terms 제8조 제8항).
    "rights": "권리 침해 요청 확인 필요",
}

REPEAT_MIN_CHARS = 30  # without spaces
REPEAT_MATCHES = 5  # this match included
REPEAT_HOURS = 24


@dataclass(frozen=True)
class Verdict:
    kind: Literal["pass", "block", "hold"]
    # Hold: a HoldReason. Block: the kind of rule (tests only; never sent or logged).
    reason: str | None = None


PASS = Verdict("pass")


def plain(text: str) -> str:
    """The text the rules read: full-width forms folded, lower case, no invisible characters."""
    folded = unicodedata.normalize("NFKC", text).lower()
    return "".join(ch for ch in folded if unicodedata.category(ch) != "Cf")


def _rx(*patterns: str) -> re.Pattern[str]:
    # Patterns are folded like the text, so single letters such as ㅂㅅ compare equal.
    return re.compile("|".join(f"(?:{unicodedata.normalize('NFKC', p)})" for p in patterns))


# --- block -----------------------------------------------------------------------------------

_FAMILY = _rx(
    r"느금마|엠창",
    r"(?<!어머)(?<!언)(?:니|느그|너희|네)\s*(?:애미|애비)",
    r"(?<![가-힣])(?:니|느그|너희|네|너네)\s*(?:엄마|아빠|부모)(?:는|가|도)?\s*"
    r"(?:없(?:냐|지|네|음|니)|뒤[졌진질]|창[녀놈]|씨발|시발|병신)",
)
# The syllable 충 also starts everyday words after '맘'(마음) or '한남'(동): '내 맘충분히 알지'.
_NOT_ENOUGH = (
    r"(?!분(?:히|하|한|했|할|해|함|치)|전(?:하|한|했|할|해|중|이\s)|격(?:이|적|을|받)|돌(?:하|했|이)"
    r"|실(?:히|하|한|했)|만(?:하|한|했|함)|청(?:도|권|남|북)|성|동|족|원|고)"
)
_HATE = _rx(
    r"깜둥이|짱깨|쪽바리|니그로|nigg(?:er|a)",
    rf"김치녀(?!석)|보슬아치|(?:맘|한[남녀])충{_NOT_ENOUGH}",
    r"창녀(?!석)|걸레년|젖탱|강간(?:하|해|당)|(?:보지|자지)(?:년|새끼|\s?빨)",
    r"(?:년|여자|그녀|누나|아나운서|치어리더)(?:을|를)?\s*따먹",
)
# Praise is full of the same verbs ('너 오늘 폼 죽인다', '너를 죽여버리는 패스'): a form that
# describes a football noun, or follows one, says nothing to a person.
_PLAY = (
    r"(?:폼|실력|기술|감각|센스|활약|움직임|플레이|퍼포먼스|(?:코너|프리|페널티)?\s?킥|(?:스루|킬)?\s?패스"
    r"|슛|슈팅|골|크로스|드리블|태클|선방|세이브|침투|역습|돌파|압박|수비|공격|헤더|발리|중거리|터치"
    r"|전술|경기|장면|어시스트)"
)
_KILL = (
    r"(?:죽여\s?(?:버[리린릴]|줄[게까])|죽이겠|죽일\s?(?:거|게)|찔러\s?(?:죽|버[리린릴])"
    r"|칼로\s?(?:찌[르른를]|찔|쑤)|패\s?죽|때려\s?죽)"
    rf"(?!일?\s?(?:듯|기세|것\s?같은))(?![가-힣]{{0,2}}(?:는|던)\s+(?:[^\s.!?]+\s+)?{_PLAY})"
)
_TO_YOU = r"(?<![가-힣])(?:널|너를|너희를|너희|너|니놈|네놈|니들|당신을|당신)[\s,~]+"
# Spoken to someone, anywhere in the sentence ('너 끝나면 기다려, 내가 …'). With '너는' the same
# verbs also praise a teammate, so it takes the speaker ('내가') or a knife that is announced, and
# neither counts when it is meant for the other side's defence.
_ADDRESSED = (
    r"(?<![가-힣])(?:(?:너희|너|니들|네놈|니놈)한테(?:는|도|만)?|너한텐|당신(?:은|을|한테|도)?"
    r"|너희는|너희를|너희|너는|너도|너를|너|넌|널|니들|니놈|네놈)[\s,~]+"
)
_PITCH = r"(?:수비|공간|라인|측면|중원|골문|골망|골대|진영|상대|압박|빈틈|허점|약점)"
_AT_PITCH = rf"{_PITCH}(?:수|진|라인|뒷공간)?(?:을|를|만|도)?\s+(?:[^\s.!?]+\s+)?(?:칼로|{_KILL})"
_ASIDE = rf"(?:(?!{_AT_PITCH})[^.!?\n]){{0,40}}?"
_KNIFE = (
    r"칼로\s?(?:찌를\s?(?:거|게|께|꺼|테)(?!\s?같)|찌른다(?![는고며])"
    r"|찔러\s?(?:버[리린릴]|죽|줄)|쑤[셔실])"
)
_THREAT = _rx(
    rf"{_ADDRESSED}{_ASIDE}{_KNIFE}",
    rf"{_ADDRESSED}{_ASIDE}(?:내가|제가)\s+(?:[^\s.!?]+\s+){{0,2}}?{_KILL}",
    rf"{_TO_YOU}(?:(?!{_PLAY}(?:이|가|은|는|도|을|를|만)?\s)[^\s.!?]+\s+){{0,3}}{_KILL}",
    # '죽인다' alone also means 'great': only right after the person, or with '널'.
    rf"{_TO_YOU}(?:(?:진짜|정말|꼭|반드시|내가)\s+){{0,2}}죽인다",
    r"(?<![가-힣])(?:널|너를|너희를)\s+(?:[^\s.!?]+\s+){0,2}죽인다",
    r"죽인다\s*(?:널|너|니놈|네놈)(?![가-힣])",
    _KILL + r"\s*(?:널|너|니놈|네놈)(?![가-힣])",
    r"(?<![가-힣])(?:니|네|너희|느그)\s?(?:집|회사|학교|동네)[^.!?\n]{0,12}(?:찾아가|쳐들어가)"
    r"[^.!?\n]{0,12}(?:죽|찔|패|때)",
    rf"찾아가(?:서)?\s*(?:널\s*|너\s*)?(?:{_KILL}|죽인다)",
)

_SEP = r"[\s.\-_·•‧∙・ᆞ~*/()]"
_DIGIT_WORD = "[영공일이삼사오육륙칠팔구]"
_PERSONAL = _rx(
    rf"(?<!\d)01[016789]{_SEP}{{0,3}}\d{{3,4}}{_SEP}{{0,3}}\d{{4}}(?!\d)",
    rf"\+?82{_SEP}{{0,2}}0?10{_SEP}{{0,3}}\d{{4}}{_SEP}{{0,3}}\d{{4}}(?!\d)",
    r"(?<!\d)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\s?-\s?[1-4]\d{6}(?!\d)",
    r"[a-z0-9._%+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}",
    r"[가-힣]+(?:로|길)\s?\d+(?:-\d+)?[^\n]{0,20}\d+동\s?\d+호",
    r"(?:아파트|빌라|오피스텔)\s?\d+동\s?\d+호",
)

_LINK = _rx(
    r"https?://|www\.|(?<![a-z0-9])t\.me/",
    r"(?<![a-z0-9@.-])[a-z0-9][a-z0-9-]+\.(?:com|net|org|kr|co|me|gg|io|ly|xyz|tv|shop|site|link"
    r"|app|be|info|vip|club|bet)(?![a-z0-9])",
)
_BET = _rx(
    r"토토|베팅|배팅|카지노|바카라|꽁머니|사설\s?놀이터",
    r"[a-z0-9-]*(?:bet|toto|casino)[a-z0-9-]*\.[a-z]{2,}",
)
_INVITE = _rx(
    r"가입\s?(?:하세|하면|하시|하고|해\s?(?:주세|봐|라|요)|시\s|코드|링크|문의|환영|고고)",
    r"추천인|추천\s?코드|첫\s?충|충전\s?(?:보너스|이벤트)|문의|오세요|입장",
)
_CHANNEL = _rx(
    r"텔레(?:그램)?|카톡|오픈\s?채팅|추천인|(?:가입|추천)\s?코드",
    r"코드(?:는|:)?\s?[a-z0-9]{2,}",
)
# An invitation written in slang: the operator decides ('토쟁이' alone is just name-calling).
_BET_SLANG = _rx(r"토쟁이|토사장|픽스터|놀이터")
_COME = _rx(r"들어\s?(?:와|오세|오실)|(?:추가|친추)\s?(?:해|하세|주세)|오세요|모집|문의")
_WARNING = _rx(
    r"(?:가입|이용|클릭|접속|베팅|배팅)(?:은|을)?\s?하지|하지\s?(?:말|마)|하면\s?안|조심하|신고하"
)
# Asked for after the warning ('공식 토토는 하지 말고 … 가입하세요'): the warning was the bait.
_ASKED = _rx(
    r"가입\s?(?:하세|하시|해\s?(?:주세|봐|라|요)|환영|고고)",
    r"(?:추천인|코드)(?:는|:)?\s?[a-z0-9]{2,}|첫\s?충|오세요",
)

# --- hold ------------------------------------------------------------------------------------

_MEMBER = r"(?:윗글|윗분|윗댓|위\s?댓글|위\s?글쓴이|@[^\s@]{2,})"
_YOU = r"(?:(?<![가-힣])(?:너|넌|너는|니가|네가|니들|너네|너희)(?=\s)|" + _MEMBER + ")"
_STAFF = r"(?:심판|주심|부심|감독|코치|선수|골키퍼|키퍼|기자|해설)"
# Insults that name a person. '미친놈' is left to members: about a player it is mostly praise.
_INSULT = (
    r"(?:병신(?!\s?같[은이])|븅신|개새끼|개색[끼기]|씨발[놈년새]|시발[놈년새]|좆밥|등신"
    r"|썅[놈년]|새끼|ㅂㅅ)"
)
_SWEAR = r"(?:씨발|시발(?!점)|씨바|ㅅㅂ|좆|지랄|썅|미친[놈년]|닥쳐|꺼져)"
_MEMBER_ATTACK = _rx(
    _YOU + r"[^.!?\n]{0,14}(?:" + _INSULT + "|" + _SWEAR + ")",
    _MEMBER + r"[^\n]{0,20}(?:축구\s?(?:를\s?)?본\s?적|한심하|머리가?\s?(?:나쁘|비었))",
)
_CRIME = r"(?:도박|승부\s?조작|마약|성범죄|성폭행|음주\s?운전|불륜|폭행)"
_ALLEGATION = _rx(
    _CRIME + r"(?:을|를)?\s?"
    r"(?:했(?:다|네|지|음|더|잖|던)|하더니|한다던데|한\s?(?:놈|새끼)|범(?:이|인|죄자))",
)
_CLUB = _rx(r"구단|클럽|팀(?:이|은|의|도)")
# What follows a claim that the sentence only reports in order to say it was denied. Not when
# the denial is doubted or taken back ('부인했지만', '부인은 거짓말', '해명도 없다').
_DENIED = _rx(r"부인|반박|해명|사실\s?무근|사실이?\s?아니|헛소리")
_REPORTED = _rx(r"^\s?(?:는|고|라는|라고)")
_DOUBTED = _rx(
    r"거짓|뻔뻔|(?:안|못)\s?믿|믿을\s?수\s?없|지만|으나|는데도|해도|(?:부인|반박|해명)(?:도|은|을|이)?\s?"
    r"(?:하지|안|못|없|요구|거부|해\s?(?:라|봐))",
)
# A knife without saying to whom: the operator looks, unless the sentence is about the pitch.
_KNIFE_ALONE = _rx(rf"^(?:(?!{_AT_PITCH})[^.!?\n])*?{_KNIFE}")

# A blocked phrase written apart ('느 금 마') or with marks between the letters.
_MARKS = r".·•‧∙・ᆞ*_\-~!1"
_GAPS = re.compile(rf"(?<=[가-힣ᄀ-ᄒ])[\s{_MARKS}]+(?=[가-힣ᄀ-ᄒ])")
_APART = _rx(
    r"느금마|엠창|(?<!어머)(?<!언)(?:니|느그)(?:애미|애비)",
    r"깜둥이|짱깨|쪽바리|김치녀(?!석)",
)
# Read where it stands, as '내 맘 충분히 알지' is the same letters: only when the word ends there
# (or is followed by its usual company), or marks alone stand between the two.
_APART_IN_PLACE = _rx(
    rf"(?:맘|한[남녀])[\s{_MARKS}]+충(?=$|[^가-힣]|들|이(?:[\s가냐네]|라|란)|은\s|는\s|을\s|의\s"
    r"|으로|년|놈|분탕)",
    rf"(?:맘|한[남녀])[{_MARKS}]+충{_NOT_ENOUGH}",
    # Both kinds between them ('맘 · 충'): nobody writes '내 맘 충분히' that way.
    rf"(?:맘|한[남녀])\s+[{_MARKS}]+\s*충{_NOT_ENOUGH}",
)
# A phone number spelled out, or one separator between every digit (0 1 0 2 3 4 …).
_APART_PHONE = re.compile(
    rf"(?:공|영){_SEP}*일{_SEP}*(?:공|영){_SEP}*(?:{_DIGIT_WORD}{_SEP}*){{7,8}}"
    rf"|(?<!\d)0(?P<gap>{_SEP})1(?P=gap)0(?P=gap)[2-9](?:(?P=gap)\d){{7}}(?!\d)"
)


# Letters typed one by one ('ㅂ ㅕ ㅇ ㅅ ㅣ ㄴ') put back together.
_LETTERS = re.compile(r"[ㄱ-ㅎㅏ-ㅣ](?:[\s.·*_\-~]*[ㄱ-ㅎㅏ-ㅣ])+")
_LEAD = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
_VOWEL = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"
_TAIL = " ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ"


def _join_letters(found: re.Match[str]) -> str:
    letters = re.findall(r"[ㄱ-ㅎㅏ-ㅣ]", found[0])
    out, at = [], 0
    while at < len(letters):
        pair = letters[at : at + 2]
        if len(pair) < 2 or pair[0] not in _LEAD or pair[1] not in _VOWEL:
            out.append(letters[at])
            at += 1
            continue
        code = 0xAC00 + (_LEAD.index(pair[0]) * 21 + _VOWEL.index(pair[1])) * 28
        at += 2
        # A final consonant, unless it starts the next syllable.
        starts_next = at + 1 < len(letters) and letters[at + 1] in _VOWEL
        if at < len(letters) and letters[at] in _TAIL and not starts_next:
            code += _TAIL.index(letters[at])
            at += 1
        out.append(chr(code))
    return "".join(out)


def _accused(body: str, names: Iterable[str]) -> bool:
    """A claim of crime about a person. One that is only reported to say that it was denied is
    none, nor is a sentence about a club, unless a person in it is the one who did it ('이 구단
    감독이 도박했다'). Every claim of a sentence is looked at."""
    person = _who(names)
    # '승부조작한 김가명 감독이라는데': who did it comes after the crime.
    blamed = _rx(
        rf"{_CRIME}(?:을|를)?\s?(?:한|했던|저지른)\s+(?:[^\s.!?]+\s+)?(?:{person})(?!들)이?"
    )
    did = re.compile(rf"(?:{person})[^.!?\n]{{0,12}}(?:이|가|은|는|도)\s[^.!?\n]{{0,10}}$")
    for part in re.split(r"[.!?\n]+", body):
        for claim in _ALLEGATION.finditer(part):
            rest = part[claim.end() :]
            if _REPORTED.search(rest) and _DENIED.search(rest) and not _DOUBTED.search(rest):
                continue
            if not _CLUB.search(part) or did.search(part[: claim.start()]):
                return True
        for claim in blamed.finditer(part):
            rest = part[claim.end() :]
            if not (_REPORTED.search(rest) and _DENIED.search(rest) and not _DOUBTED.search(rest)):
                return True
    return False


def _invited(body: str) -> bool:
    """Asked to join, also after a warning; a text that only warns is not an invitation."""
    warnings = list(_WARNING.finditer(body))
    return not warnings or _ASKED.search(body, warnings[-1].end()) is not None


def _who(names: Iterable[str]) -> str:
    """A referee, coach or player by role, or a player of this match by name."""
    known = sorted({re.escape(plain(n)) for n in names if len(n.strip()) >= 2}, key=len)
    return "|".join([_STAFF, *reversed(known)])


def _person(names: Iterable[str]) -> re.Pattern[str]:
    target = _who(names)
    return re.compile(
        unicodedata.normalize(
            "NFKC",
            rf"(?:{target})[^.!?\n]{{0,10}}{_INSULT}|{_INSULT}\s?(?:같은\s?)?(?:{target})"
            rf"|(?:{target})\s{{0,2}}(?:씨발|시발(?!점)|ㅅㅂ|썅)\s*(?:$|[.!?\n])",
        )
    )


def judge(text: str, names: Iterable[str] = ()) -> Verdict:
    """`names`: Korean names of the two teams' players, so '[name] [insult]' is recognised."""
    names = list(names)
    verdict = _judge(text, names)
    joined = _LETTERS.sub(_join_letters, text)
    if verdict.kind != "pass" or joined == text:
        return verdict
    # Nobody types single letters by accident: what they spell is the operator's to decide.
    return PASS if _judge(joined, names).kind == "pass" else Verdict("hold", "evasion")


def _judge(text: str, names: list[str]) -> Verdict:
    body = plain(text)
    if _PERSONAL.search(body):
        return Verdict("block", "personal")
    if _FAMILY.search(body):
        return Verdict("block", "family")
    if _HATE.search(body):
        return Verdict("block", "hate")
    if _THREAT.search(body):
        return Verdict("block", "threat")
    linked = _LINK.search(body) is not None
    if (
        _BET.search(body)
        and _INVITE.search(body)
        and (linked or _CHANNEL.search(body))
        and _invited(body)
    ):
        return Verdict("block", "betting")

    if (
        (_BET.search(body) or _BET_SLANG.search(body))
        and _CHANNEL.search(body)
        and _COME.search(body)
        and _invited(body)
    ):
        return Verdict("hold", "evasion")
    apart = _APART.search(_GAPS.sub("", body)) or _APART_IN_PLACE.search(body)
    if apart or _APART_PHONE.search(body):
        return Verdict("hold", "evasion")
    if _MEMBER_ATTACK.search(body):
        return Verdict("hold", "member_attack")
    if any(_KNIFE_ALONE.search(part) for part in re.split(r"[.!?\n]+", body)):
        return Verdict("hold", "member_attack")
    if _person(names).search(body):
        return Verdict("hold", "person_insult")
    if _accused(body, names):
        return Verdict("hold", "allegation")
    if linked:
        return Verdict("hold", "link")
    return PASS


def repeat_key(text: str) -> str | None:
    """The text compared for repeats, or None when it is too short to count."""
    key = re.sub(r"\s+", "", plain(text))
    return key if len(key) >= REPEAT_MIN_CHARS else None
