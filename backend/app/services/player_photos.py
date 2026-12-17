"""Player photos from Wikimedia Commons (chat 01, image decision 2026-12-01, guide §6 '이미지').

API-Football player -> Wikidata footballer with the same birth date (day precision) and a
matching name -> the item's image (P18) -> the Commons file, used only when its own page shows
an allowed license, an author and, for files from outside sources (Flickr, YouTube...), a
passed license review. Wikidata having an image is never taken as permission by itself.

When every image of the item is refused, a crop of an outside-source photo whose review is
missing or pending ({{Extracted from|…}} and its aliases, one original only) passes when the
original passes every rule, the crop credits the original's author and both carry the same
full license (version and port) — the original's review covers the crop (2026-12-04 사용자
결정, Codex 검토 반영: 매칭 정확도 우선, 가능한 많이). The match itself (birth date + name) is
never relaxed, and a file that is another person's photo is refused (`depicts_someone_else`).

Allowed (user decision 2026-12-01): CC BY, CC BY-SA (any version, ported versions too) and
CC0. Plain "public domain" claims, missing authors and outside-source files whose review is
needed, failed or missing are left out; the player keeps the placeholder.

Wikimedia etiquette: one request at a time with a descriptive User-Agent (site address, no
personal contact), paced by the caller; thumbnails only at a standard width.
"""

import html
import re
import time
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any
from urllib.parse import unquote, urlsplit, urlunsplit

import httpx

from app.services.images import ImageRefused, fetch_image

USER_AGENT = "KickTab (https://kicktab.app)"
SPARQL_URL = "https://query.wikidata.org/sparql"
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
KOWIKI_API = "https://ko.wikipedia.org/w/api.php"
KOWIKI = "https://ko.wikipedia.org/"
QIDS_PER_QUERY = 100
TITLES_PER_QUERY = 50
# Wikimedia serves thumbnails from either host.
THUMB_HOSTS = frozenset({"thumb.wikimedia.org", "upload.wikimedia.org"})
# A standard Wikimedia thumbnail width (other widths are throttled since 2026); shown at
# 20-48px, so 120px also covers high-density screens.
THUMB_WIDTH = 120
DATES_PER_QUERY = 40  # ~3 MB answers: 100 dates (~8.5 MB) were cut off on the server
RETRY_PAUSE = 10.0  # seconds before asking once more for a body that is not JSON
# Seconds before a continued request of the same call: the job's own pause (1 s for Commons)
# only spaces the calls, not the pages of one answer (Codex 재검토 2026-12-04).
CONTINUE_PAUSE = 1.0
FILES_PER_QUERY = 50
# Names in Latin-script languages, where API-Football's spellings are found.
NAME_LANGUAGES = ("en", "es", "pt", "fr", "de", "it", "nl", "mul")
CHANGES = f"{THUMB_WIDTH}px 너비로 축소, 원형으로 잘라 표시"
CC0_URL = "https://creativecommons.org/publicdomain/zero/1.0/"
PHOTO_MIMES = frozenset({"image/jpeg", "image/png", "image/webp", "image/tiff"})
# A category with any of these marks a file whose license is in doubt.
DOUBT_MARKS = (
    "review needed", "needing review", "needing human review", "failed", "deletion",
    "copyright violation", "no permission", "missing permission", "no source",
    "possibly unfree", "unknown author", "unreviewed", "not reviewed", "not yet reviewed",
)
# A passed review of an outside source, or permission confirmed by the volunteer team (VRTS):
# only categories that say so ('Flickr images reviewed by FlickreviewR', 'Files from external
# sources with reviewed licenses'). Negative ones ('Unreviewed …', '… not reviewed by …') are
# doubt marks above and are rejected before this is looked at.
REVIEWED_MARKS = ("reviewed by", "with reviewed licenses", "license review passed",
                  "vrts permission confirmed", "otrs permission confirmed")
# An author we cannot credit: Commons writes these when the photographer is not known.
_UNKNOWN_AUTHOR = re.compile(
    r"^(unknown|anonymous|author unknown|not provided|n/?a|unbekannt|inconnu|desconocido|"
    r"an[oó]nimo|미상|작자\s*미상)\b",
    re.IGNORECASE,
)
COMMONS_FILE_PAGE = "https://commons.wikimedia.org/wiki/File:"
# The credit as Commons's own-work templates render it: it must open with this span.
_OWN_WORK_SPAN = re.compile(r'<span\b[^>]*\bclass="[^"]*\bint-own-work\b')
OUTSIDE_UNREVIEWED = "outside source without license review"
REVIEW_PENDING = "license review pending"
# Doubt marks that only say a review has not been done yet …
PENDING_MARKS = ("review needed", "needing review", "needing human review", "unreviewed",
                 "not reviewed", "not yet reviewed")
# … unless the same category also says something worse.
HARD_DOUBT_MARKS = ("failed", "deletion", "copyright violation", "no permission",
                    "missing permission", "no source", "possibly unfree", "unknown author")
# {{Extracted from|1=Original.jpg}} on a crop's description page, with the template's aliases
# on Commons (Template:Extracted from and the pages redirecting to it).
_EXTRACTED_FROM = re.compile(
    r"\{\{\s*(?:extracted[ _]?from|extracted[ _]image|image[ _]extracted[ _]from|ef|efrom|"
    r"cropped(?:[ _]from)?)\s*\|\s*(?:1\s*=\s*)?([^|{}\n]+?)\s*[|}]",
    re.IGNORECASE,
)
# Wikitext whose templates are never run: comments (an unclosed one runs to the end) and
# nowiki, pre, source and similar spans, with attributes or spaces in the tag (Codex 검토
# 2026-12-04: '<nowiki >{{Extracted from|…}}</nowiki>' and '<pre>' were taken as an original).
# A self-closing '<nowiki/>' or '<nowiki / >' hides nothing (Codex 재검토 2026-12-04).
_HIDDEN = re.compile(
    r"<!--.*?(?:-->|\Z)"
    r"|<(nowiki|pre|syntaxhighlight|source|math|includeonly)(?:\s(?:[^>/]|/(?!\s*>))*)?>"
    r".*?(?:</\1\s*>|\Z)",
    re.IGNORECASE | re.DOTALL,
)
_QID = re.compile(r"Q\d+")
_LICENSE_RE = re.compile(r"cc-(by|by-sa)-(\d(?:\.\d)?)(?:-[a-z]{2,})?")
_LETTERS = str.maketrans({"ø": "o", "đ": "d", "ł": "l", "ß": "ss", "æ": "ae", "œ": "oe",
                          "ı": "i", "þ": "th", "ð": "d"})


class WikimediaError(Exception):
    """Wikidata or Commons refused or failed; the job stops and keeps what it saved."""


class _CutOff(WikimediaError):
    """The connection broke or the body was not JSON: worth asking once more."""


def _ordered_tokens(text: str | None) -> list[str]:
    if not text:
        return []
    plain = unicodedata.normalize("NFKD", html.unescape(text).casefold().translate(_LETTERS))
    plain = "".join(ch for ch in plain if not unicodedata.combining(ch))
    return [t for t in re.split(r"[^a-z0-9]+", plain) if t]


def name_tokens(text: str | None) -> set[str]:
    """Lower-case words without accents: 'Kovačić' -> {'kovacic'}."""
    return set(_ordered_tokens(text))


@dataclass(frozen=True)
class PlayerNames:
    """What API-Football gives us about a player's name."""

    name: str
    firstname: str | None
    lastname: str | None


def name_matches(player: PlayerNames, names: Iterable[str]) -> bool:
    """True when one of the item's labels or aliases carries the player's name: the shown
    name without initials ('I. Ndiaye' -> 'ndiaye'), the full surname, or a surname word
    together with a first-name word ('Álvaro Fernández Carreras' ~ 'Álvaro Carreras')."""
    shown = {t for t in name_tokens(player.name) if len(t) > 1}
    first, last = name_tokens(player.firstname), name_tokens(player.lastname)
    for candidate in names:
        words = name_tokens(candidate)
        if shown and shown <= words:
            return True
        if last and last <= words and (not first or first & words):
            return True
        if last & words and first & words:
            return True
    return False


def name_confirmed(player: PlayerNames, names: Iterable[str]) -> bool:
    """The item's names confirm the player, not merely share his surname: first name and
    surname in one name, or the whole shown name with its initial agreeing ('J. Fletcher' is
    not 'Tyler Fletcher' even when Tyler is the only Fletcher born that day)."""
    names = list(names)
    if full_name_matches(player, names):
        return True
    tokens = name_tokens(player.name)
    initials = {t for t in tokens if len(t) == 1}
    shown = tokens - initials
    for words in map(name_tokens, names):
        if not shown or not shown <= words:
            continue
        if not initials or any(word[0] in initials for word in words - shown):
            return True
    return False


@dataclass
class Candidate:
    qid: str
    names: set[str] = field(default_factory=set)
    files: set[str] = field(default_factory=set)


def sparql_for(dates: Iterable[date]) -> str:
    """Footballers born on these days (day precision only), with Latin-script labels and
    aliases and their images."""
    values = " ".join(f'"{d.isoformat()}T00:00:00Z"^^xsd:dateTime' for d in sorted(set(dates)))
    languages = ", ".join(f'"{lang}"' for lang in NAME_LANGUAGES)
    return f"""SELECT ?p ?dob ?name ?img WHERE {{
  VALUES ?dob {{ {values} }}
  ?p p:P569/psv:P569 [ wikibase:timeValue ?dob ; wikibase:timePrecision 11 ] .
  ?p wdt:P106 wd:Q937857 .
  {{ ?p rdfs:label ?name }} UNION {{ ?p skos:altLabel ?name }}
  FILTER(LANG(?name) IN ({languages}))
  OPTIONAL {{ ?p wdt:P18 ?img }}
}}"""


def parse_candidates(data: Mapping[str, Any]) -> dict[date, dict[str, Candidate]]:
    found: dict[date, dict[str, Candidate]] = {}
    for row in data["results"]["bindings"]:
        qid = row["p"]["value"].rsplit("/", 1)[-1]
        born = date.fromisoformat(row["dob"]["value"][:10])
        candidate = found.setdefault(born, {}).setdefault(qid, Candidate(qid))
        candidate.names.add(row["name"]["value"])
        if "img" in row:
            # http://commons.wikimedia.org/wiki/Special:FilePath/Name%20x.jpg
            candidate.files.add(unquote(row["img"]["value"].rsplit("/", 1)[-1]))
    return found


def full_name_matches(player: PlayerNames, names: Iterable[str]) -> bool:
    """A stricter test: one label or alias carries both a first-name word and a surname word
    (twins share a surname and a birthday: 'Jack Fletcher' is not 'Tyler Fletcher')."""
    first, last = name_tokens(player.firstname), name_tokens(player.lastname)
    if not first or not last:
        return False
    return any(first & words and last & words for words in map(name_tokens, names))


def match_player(
    player: PlayerNames, candidates: Iterable[Candidate]
) -> tuple[str, Candidate | None]:
    """('matched', item) when exactly one footballer born that day carries the name.

    Several namesakes born that day (user decision 2026-12-01, so a star like Kylian Mbappé is
    not left out because of an empty duplicate item): the one with an image is taken when it is
    the only one with an image and its own names carry the player's first name and surname.
    Two or more with images stay 'ambiguous': we cannot tell which photo is our player."""
    hits = [c for c in candidates if name_matches(player, c.names)]
    if not hits:
        return "no_match", None
    if len(hits) == 1:
        # A lone namesake still has to carry the player's own name (Codex 지적 N2).
        return ("matched", hits[0]) if name_confirmed(player, hits[0].names) else ("no_match", None)
    pictured = [c for c in hits if c.files]
    if len(pictured) == 1 and full_name_matches(player, pictured[0].names):
        return "matched", pictured[0]
    return "ambiguous", None


@dataclass(frozen=True)
class FileCredit:
    file: str
    source_page: str
    author: str
    uploader: str | None
    license_name: str
    license_version: str
    license_url: str
    thumb_url: str
    # A crop shown on its original's review: the original's page, kept as the evidence.
    original_page: str | None = None


def _text(value: str | None) -> str:
    plain = re.sub(r"<[^>]+>", " ", html.unescape(value or ""))
    return re.sub(r"\s+", " ", plain).strip()


def author_text(value: str | None) -> str:
    """The author as plain text, without a talk-page signature ('Steindy ( talk ) 19:34, 2
    June 2013 (UTC)' -> 'Steindy') or account prefix ('User:Zafer' -> 'Zafer')."""
    text = re.sub(r"\s*\(\s*talk\s*\).*$", "", _text(value), flags=re.IGNORECASE)
    return re.sub(r"^User:\s*", "", text, flags=re.IGNORECASE)[:300]


def _license(code: str, url: str) -> tuple[str, str, str] | None:
    code = code.strip().lower()
    if code in ("cc0", "cc-zero"):
        return "CC0", "1.0", url or CC0_URL
    match = _LICENSE_RE.fullmatch(code)
    if match is None or not url:
        return None
    return f"CC {match.group(1).upper()}", match.group(2), url


def judge_file(page: Mapping[str, Any], *, source_reviewed: bool = False) -> FileCredit | str:
    """The credit of a Commons file we may show, or the reason we may not (safe text).
    `source_reviewed`: only for a crop whose original passed (`judge_crop`)."""
    info = (page.get("imageinfo") or [{}])[0]
    meta = info.get("extmetadata") or {}

    def value(key: str) -> str:
        return str((meta.get(key) or {}).get("value") or "")

    if page.get("missing") or not info:
        return "file missing"
    if info.get("mime") not in PHOTO_MIMES:
        return f"not a photo ({info.get('mime')})"
    if value("NonFree").strip().lower() in ("true", "1", "yes"):
        return "non-free"
    license_ = _license(value("License"), value("LicenseUrl"))
    if license_ is None:
        return f"license not allowed ({value('LicenseShortName') or value('License') or '-'})"
    author = author_text(value("Artist"))
    if not author or _UNKNOWN_AUTHOR.match(author):
        return "no author"
    source_page = info.get("descriptionurl") or ""
    if not source_page.startswith(COMMONS_FILE_PAGE):
        return "no source page"
    categories = [c.lower() for c in page.get("categories_all", [])]
    doubts = [c for c in categories if any(mark in c for mark in DOUBT_MARKS)]
    # A review still to be done ('License review needed') is not a failed one: a crop whose
    # original passed its review is covered by it (`judge_crop`). Anything else stays refused.
    pending = [c for c in doubts if any(mark in c for mark in PENDING_MARKS)
               and not any(mark in c for mark in HARD_DOUBT_MARKS)]
    if len(pending) < len(doubts):
        return "license in doubt (category)"
    if pending and not source_reviewed:
        return REVIEW_PENDING
    # Own work only when the credit says so plainly ('Own work', 'Own work, …'), never a credit
    # that merely contains the words ('Not own work. Source: …', Codex 지적 N1). Commons's own-work
    # templates ({{Own}}, {{Self-photographed}}, any language) open the credit with an
    # `int-own-work` span: that counts too (2026-12-04 — Foden·Gnabry were refused before).
    credit = value("Credit").strip()
    own_work = bool(_OWN_WORK_SPAN.match(credit)) or _text(credit).lower().startswith("own work")
    reviewed = any(mark in c for c in categories for mark in REVIEWED_MARKS)
    if not (own_work or reviewed or source_reviewed):
        return OUTSIDE_UNREVIEWED
    thumb = info.get("thumburl") or ""
    parts = urlsplit(thumb)
    if parts.scheme != "https" or parts.hostname not in THUMB_HOSTS:
        return "no thumbnail"
    return FileCredit(
        file=page["title"].removeprefix("File:"),
        source_page=source_page,
        author=author,
        uploader=info.get("user"),
        license_name=license_[0],
        license_version=license_[1],
        license_url=license_[2],
        # Tracking parameters are dropped; the address itself is the standard thumbnail.
        thumb_url=urlunsplit((parts.scheme, parts.netloc, parts.path, "", "")),
    )


def extracted_from(wikitext: str) -> str | None:
    """The one original a crop names with {{Extracted from|…}} or an alias ('File:' and
    underscores dropped). None when there is none, it sits in a comment, or the page names
    more than one original (which of them was cropped is then unclear)."""
    shown = _HIDDEN.sub(" ", wikitext or "")
    found = set()
    for match in _EXTRACTED_FROM.finditer(shown):
        name = re.sub(r"^(?:file|image)\s*:\s*", "", match.group(1).strip(), flags=re.IGNORECASE)
        name = name.replace("_", " ").strip()
        if name:
            found.add(name[:1].upper() + name[1:])
    return found.pop() if len(found) == 1 else None


def _meta(page: Mapping[str, Any], key: str) -> str:
    info = (page.get("imageinfo") or [{}])[0]
    return str(((info.get("extmetadata") or {}).get(key) or {}).get("value") or "")


def judge_crop(crop: Mapping[str, Any], original: Mapping[str, Any]) -> FileCredit | str:
    """A crop of an outside-source photo: shown when its original passes every rule (license,
    author, passed review), the crop names the original's author and both carry the same full
    license (version and port: 'cc-by-sa-3.0-de' is not 'cc-by-sa-3.0'). The crop must pass
    every other rule itself; the credit is the crop's own, with the original's page kept."""
    source = judge_file(original)
    if not isinstance(source, FileCredit):
        return f"original refused ({source})"
    credit = judge_file(crop, source_reviewed=True)
    if not isinstance(credit, FileCredit):
        return credit
    if _meta(crop, "License").strip().lower() != _meta(original, "License").strip().lower():
        return "license differs from original"
    # The photographer must stay credited, not only the person who cropped the photo.
    if not _credits_author(source.author, credit.author):
        return "original author not credited"
    return replace(credit, original_page=source.source_page)


def _written_words(text: str | None) -> list[str]:
    """Words as written ('山田太郎', 'josé'): NFKC, case folded, split at anything not a letter
    or digit."""
    plain = unicodedata.normalize("NFKC", html.unescape(text or "")).casefold()
    return [w for w in re.split(r"[\W_]+", plain) if w]


def _other_script(word: str) -> bool:
    """The word has letters outside the Latin script ('山田太郎', 'Иванов')."""
    return any(ch.isalpha() and not unicodedata.name(ch, "").startswith("LATIN") for ch in word)


def _credits_author(original: str | None, crop: str | None) -> bool:
    """Every word of the original's author appears in the crop's author, initials included:
    Latin words with accents folded ('José' = 'Jose'), words in other scripts as written.
    Dropping one part of a mixed credit ('山田太郎 / John Smith' -> 'John Smith') or changing
    an initial ('A. Smith' -> 'B. Smith') fails (Codex 재검토 2026-12-04)."""
    words = _written_words(original)
    if not words:
        return False
    latin, written = name_tokens(crop), set(_written_words(crop))
    for word in words:
        if _other_script(word):
            if word not in written:
                return False
        elif not name_tokens(word) <= latin:
            return False
    return True


def depicted(entity: Mapping[str, Any]) -> set[str]:
    """Items a Commons file's structured data says it depicts (P180); empty when none."""
    statements = entity.get("statements")
    claims = statements.get("P180", []) if isinstance(statements, dict) else []
    found = set()
    for claim in claims:
        value = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value")
        if isinstance(value, dict) and value.get("id"):
            found.add(value["id"])
    return found


def _words_in(file: str) -> tuple[set[str], str]:
    words = _ordered_tokens(file.rsplit(".", 1)[0])
    return set(words), "".join(words)


def _named(label: str, words: set[str], compact: str, written: str) -> bool:
    """The file name carries this person's first and last name ('Chris Willock',
    'ChrisWillock'), or a one-word name of 4+ letters as a word. A name in another script
    ('山田太郎') is looked for as written, without spaces (`written`: the file name so)."""
    script = "".join(w for w in _written_words(label) if _other_script(w))
    if len(script) >= 2 and script in written:
        return True
    parts = _ordered_tokens(label)
    if not parts:  # nothing in Latin letters to compare
        return False
    if len(parts) == 1:
        return len(parts[0]) >= 4 and parts[0] in words
    first, last = parts[0], parts[-1]
    return len(first) >= 2 and len(last) >= 3 and first in compact and last in compact


def depicts_someone_else(depicts: set[str], people: Mapping[str, set[str]], qid: str,
                         file: str, player: PlayerNames) -> bool:
    """The file is another person's photo: Commons says it depicts another person and not our
    player, and its name carries that person's name while not carrying our player's first
    name and surname (Wikidata once gave Manolis Saliakas 'Chris Willock.jpg'; 'Tyler
    Fletcher.jpg' is not Jack Fletcher's photo). Generic depicts values (the club, 'association
    football player') and people in the background of a photo named after nobody are not
    reasons to refuse. A check for clear mistakes, not a proof the photo is right."""
    if qid in depicts or full_name_matches(player, [file.rsplit(".", 1)[0]]):
        return False
    words, compact = _words_in(file)
    written = "".join(_written_words(file.rsplit(".", 1)[0]))
    return any(_named(label, words, compact, written)
               for other in depicts - {qid} for label in people.get(other, ()))


@dataclass
class ItemNames:
    """Search names of one Wikidata item: its Korean label (shown) and aliases, its English
    label and aliases (the full name, 'Harry Kane', where API-Football gives 'H. Kane'), and its
    Korean Wikipedia article, whose redirects are other spellings ('엘링 홀란드')."""

    label: str | None = None
    names: set[str] = field(default_factory=set)
    article: str | None = None


def clean_alias(name: str) -> str:
    """A name without a bracketed note ('김민재 (축구 선수)' -> '김민재') and extra spaces."""
    return re.sub(r"\s+", " ", re.sub(r"\([^)]*\)", " ", name)).strip()


def names_sparql(qids: Iterable[str]) -> str:
    values = " ".join(f"wd:{qid}" for qid in sorted(set(qids)))
    return f"""SELECT ?p ?label ?alias ?en ?enAlias ?article WHERE {{
  VALUES ?p {{ {values} }}
  OPTIONAL {{ ?p rdfs:label ?label FILTER(LANG(?label) = "ko") }}
  OPTIONAL {{ ?p skos:altLabel ?alias FILTER(LANG(?alias) = "ko") }}
  OPTIONAL {{ ?p rdfs:label ?en FILTER(LANG(?en) = "en") }}
  OPTIONAL {{ ?p skos:altLabel ?enAlias FILTER(LANG(?enAlias) = "en") }}
  OPTIONAL {{ ?article schema:about ?p ; schema:isPartOf <{KOWIKI}> }}
}}"""


def parse_names(data: Mapping[str, Any]) -> dict[str, ItemNames]:
    found: dict[str, ItemNames] = {}
    for row in data["results"]["bindings"]:
        item = found.setdefault(row["p"]["value"].rsplit("/", 1)[-1], ItemNames())
        if "label" in row:
            item.label = row["label"]["value"]
            item.names.add(item.label)
        for key in ("alias", "en", "enAlias"):
            if key in row:
                item.names.add(row[key]["value"])
        if "article" in row:
            item.article = unquote(row["article"]["value"].split("/wiki/", 1)[-1]).replace("_", " ")
    return found


class Wikimedia:
    """Wikidata Query Service and Commons API client (one request at a time)."""

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self._client = httpx.Client(
            headers={"User-Agent": USER_AGENT}, timeout=60.0, transport=transport
        )
        self.requests = 0
        self.before_request: Callable[[], None] = lambda: None

    def close(self) -> None:
        self._client.close()

    def _send(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        self.before_request()
        self.requests += 1
        try:
            response = self._client.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            raise _CutOff(f"{urlsplit(url).hostname}: {type(exc).__name__}") from exc
        if response.status_code != 200:
            raise WikimediaError(f"{urlsplit(url).hostname}: HTTP {response.status_code}")
        return response

    def _json(self, method: str, url: str, **kwargs: Any) -> Any:
        """Send and read JSON. A broken connection or a body that is not JSON (WDQS answers a
        timed-out query with 200) is asked once more after a pause, then ends the run as a
        WikimediaError (progress kept). Refusals (HTTP status) are never asked again."""
        for attempt in range(2):
            try:
                response = self._send(method, url, **kwargs)
                try:
                    return response.json()
                except ValueError:
                    raise _CutOff(f"{urlsplit(url).hostname}: response is not JSON") from None
            except _CutOff:
                if attempt:
                    raise
                time.sleep(RETRY_PAUSE)
        raise AssertionError("unreachable")

    def candidates(self, dates: Iterable[date]) -> dict[date, dict[str, Candidate]]:
        return parse_candidates(self._json(
            "POST", SPARQL_URL, data={"query": sparql_for(dates)},
            headers={"Accept": "application/sparql-results+json"},
        ))

    def files(self, names: Iterable[str]) -> dict[str, dict[str, Any]]:
        """File name -> page (imageinfo + every category), following continuation and file
        redirects (a renamed file: the page is the file it now points to)."""
        requested = sorted(set(names))
        params: dict[str, str] = {
            "action": "query", "format": "json", "formatversion": "2", "maxlag": "5",
            "redirects": "1", "prop": "imageinfo|categories", "cllimit": "max",
            "iiprop": "url|user|extmetadata|mime", "iiurlwidth": str(THUMB_WIDTH),
            "iiextmetadatafilter": "License|LicenseShortName|LicenseUrl|Artist|Credit|NonFree",
            "titles": "|".join(f"File:{name}" for name in requested),
        }
        pages: dict[str, dict[str, Any]] = {}
        aliases: dict[str, str] = {}
        moved: dict[str, str] = {}
        cont: dict[str, str] = {}
        while True:
            data = self._json("GET", COMMONS_API, params={**params, **cont})
            if "error" in data:
                raise WikimediaError(f"commons: {data['error'].get('code', 'error')}")
            query = data.get("query", {})
            for item in query.get("normalized", []):
                aliases[item["from"]] = item["to"]
            for item in query.get("redirects", []):
                moved[item["from"]] = item["to"]
            for page in query.get("pages", []):
                kept = pages.setdefault(page["title"], {"title": page["title"],
                                                       "categories_all": []})
                kept.setdefault("missing", page.get("missing"))
                # Only the first answer: a continued one can carry an older revision.
                if page.get("imageinfo") and "imageinfo" not in kept:
                    kept["imageinfo"] = page["imageinfo"]
                kept["categories_all"] += [c["title"] for c in page.get("categories", [])]
            if "continue" not in data:
                break
            cont = data["continue"]
            time.sleep(CONTINUE_PAUSE)
        found = {}
        for name in requested:
            title = aliases.get(f"File:{name}", f"File:{name}")
            title = moved.get(title, title)
            if title in pages:
                found[name] = pages[title]
        return found

    def originals(self, names: Iterable[str]) -> dict[str, str]:
        """Crop file name -> the original its page names with {{Extracted from|…}} (at most
        FILES_PER_QUERY names per call)."""
        requested = sorted(set(names))
        data = self._json("GET", COMMONS_API, params={
            "action": "query", "format": "json", "formatversion": "2", "maxlag": "5",
            "prop": "revisions", "rvprop": "content", "rvslots": "main",
            "titles": "|".join(f"File:{name}" for name in requested),
        })
        if "error" in data:
            raise WikimediaError(f"commons: {data['error'].get('code', 'error')}")
        query = data.get("query", {})
        aliases = {item["to"]: item["from"] for item in query.get("normalized", [])}
        found = {}
        for page in query.get("pages", []):
            revisions = page.get("revisions") or [{}]
            text = ((revisions[0].get("slots") or {}).get("main") or {}).get("content", "")
            original = extracted_from(text)
            name = aliases.get(page["title"], page["title"]).removeprefix("File:")
            if original and name in requested:
                found[name] = original
        return found

    def depictions(self, names: Iterable[str]) -> dict[str, set[str]]:
        """File name -> items its structured data depicts (at most FILES_PER_QUERY names per
        call; a file without structured data is left out)."""
        requested = sorted(set(names))
        if not requested:
            return {}
        data = self._json("GET", COMMONS_API, params={
            "action": "wbgetentities", "format": "json", "maxlag": "5", "sites": "commonswiki",
            "titles": "|".join(f"File:{name}" for name in requested),
        })
        if "error" in data:
            raise WikimediaError(f"commons: {data['error'].get('code', 'error')}")
        wanted = {name.replace("_", " "): name for name in requested}
        found = {}
        for entity in (data.get("entities") or {}).values():
            title = str(entity.get("title") or "").removeprefix("File:").replace("_", " ")
            if title in wanted and "missing" not in entity:
                found[wanted[title]] = depicted(entity)
        return found

    def people(self, qids: Iterable[str]) -> dict[str, set[str]]:
        """Those of these Wikidata items that are people (P31 = Q5) -> their Latin-script
        labels, FILES_PER_QUERY at a time through the Wikidata API (lighter on the Query
        Service than another SPARQL query)."""
        found: dict[str, set[str]] = {}
        wanted = sorted({q for q in qids if _QID.fullmatch(q)})
        for start in range(0, len(wanted), FILES_PER_QUERY):
            data = self._json("GET", WIKIDATA_API, params={
                "action": "wbgetentities", "format": "json", "maxlag": "5",
                "props": "claims|labels", "languages": "|".join(NAME_LANGUAGES),
                "ids": "|".join(wanted[start:start + FILES_PER_QUERY]),
            })
            if "error" in data:
                raise WikimediaError(f"wikidata: {data['error'].get('code', 'error')}")
            for qid, entity in (data.get("entities") or {}).items():
                kinds = {
                    ((c.get("mainsnak") or {}).get("datavalue") or {}).get("value", {}).get("id")
                    for c in (entity.get("claims") or {}).get("P31", [])
                }
                if "Q5" in kinds:
                    found[qid] = {label["value"] for label in
                                  (entity.get("labels") or {}).values() if label.get("value")}
        return found

    def sparql(self, query: str) -> Any:
        return self._json(
            "POST", SPARQL_URL, data={"query": query},
            headers={"Accept": "application/sparql-results+json"},
        )

    def search_items(self, query: str) -> set[str]:
        """Wikidata items found by a search (at most 50)."""
        data = self._json("GET", WIKIDATA_API, params={
            "action": "query", "format": "json", "formatversion": "2", "maxlag": "5",
            "list": "search", "srnamespace": "0", "srlimit": "50", "srsearch": query,
        })
        if "query" not in data:
            code = (data.get("error") or {}).get("code")
            raise WikimediaError(f"www.wikidata.org: {code or 'no answer'}")
        return {hit["title"] for hit in data["query"]["search"]}

    def item_names(self, qids: Iterable[str]) -> dict[str, ItemNames]:
        """Korean and English labels and aliases and the Korean Wikipedia article (one query)."""
        data = self._json(
            "POST", SPARQL_URL, data={"query": names_sparql(qids)},
            headers={"Accept": "application/sparql-results+json"},
        )
        return parse_names(data)

    def redirects(self, titles: Iterable[str]) -> dict[str, list[str]]:
        """Korean Wikipedia article title -> titles that redirect to it, following continuation
        (at most TITLES_PER_QUERY titles per call)."""
        params = {
            "action": "query", "format": "json", "formatversion": "2", "maxlag": "5",
            "prop": "redirects", "rdlimit": "max", "rdnamespace": "0",
            "titles": "|".join(sorted(set(titles))),
        }
        found: dict[str, list[str]] = {}
        aliases: dict[str, str] = {}
        cont: dict[str, str] = {}
        while True:
            data = self._json("GET", KOWIKI_API, params={**params, **cont})
            if "error" in data:
                raise WikimediaError(f"kowiki: {data['error'].get('code', 'error')}")
            query = data.get("query", {})
            for item in query.get("normalized", []):
                aliases[item["to"]] = item["from"]
            for page in query.get("pages", []):
                title = aliases.get(page["title"], page["title"])
                found.setdefault(title, []).extend(r["title"] for r in page.get("redirects", []))
            if "continue" not in data:
                return found
            cont = data["continue"]
            time.sleep(CONTINUE_PAUSE)

    def thumbnail(self, url: str) -> tuple[bytes, str]:
        """The thumbnail file, read with the same type and size limits as every image
        (`fetch_image`). A refusal stops the run (WikimediaError); a file we do not keep is a
        ValueError for this player only."""
        if urlsplit(url).hostname not in THUMB_HOSTS:
            raise WikimediaError("not a Wikimedia thumbnail")
        self.requests += 1
        try:
            return fetch_image(self._client, url)
        except ImageRefused as exc:
            raise WikimediaError(f"{urlsplit(url).hostname}: HTTP {exc.status}") from None
        except httpx.HTTPError as exc:
            raise WikimediaError(f"{urlsplit(url).hostname}: {type(exc).__name__}") from exc
