"""Player photos from Wikimedia Commons (chat 01, image decision 2026-12-01, guide §6 '이미지').

API-Football player -> Wikidata footballer with the same birth date (day precision) and a
matching name -> the item's image (P18) -> the Commons file, used only when its own page shows
an allowed license, an author and, for files from outside sources (Flickr, YouTube...), a
passed license review. Wikidata having an image is never taken as permission by itself.

Allowed (user decision 2026-12-01): CC BY, CC BY-SA (any version, ported versions too) and
CC0. Plain "public domain" claims, missing authors and outside-source files whose review is
needed, failed or missing are left out; the player keeps the placeholder.

Wikimedia etiquette: one request at a time with a descriptive User-Agent (site address, no
personal contact), paced by the caller; thumbnails only at a standard width.
"""

import html
import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from urllib.parse import unquote, urlsplit, urlunsplit

import httpx

from app.services.images import ImageRefused, fetch_image

USER_AGENT = "KickTab (https://kicktab.app)"
SPARQL_URL = "https://query.wikidata.org/sparql"
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
KOWIKI_API = "https://ko.wikipedia.org/w/api.php"
KOWIKI = "https://ko.wikipedia.org/"
QIDS_PER_QUERY = 100
TITLES_PER_QUERY = 50
# Wikimedia serves thumbnails from either host.
THUMB_HOSTS = frozenset({"thumb.wikimedia.org", "upload.wikimedia.org"})
# A standard Wikimedia thumbnail width (other widths are throttled since 2026); shown at
# 20-48px, so 120px also covers high-density screens.
THUMB_WIDTH = 120
DATES_PER_QUERY = 100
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
_LICENSE_RE = re.compile(r"cc-(by|by-sa)-(\d(?:\.\d)?)(?:-[a-z]{2,})?")
_LETTERS = str.maketrans({"ø": "o", "đ": "d", "ł": "l", "ß": "ss", "æ": "ae", "œ": "oe",
                          "ı": "i", "þ": "th", "ð": "d"})


class WikimediaError(Exception):
    """Wikidata or Commons refused or failed; the job stops and keeps what it saved."""


def name_tokens(text: str | None) -> set[str]:
    """Lower-case words without accents: 'Kovačić' -> {'kovacic'}."""
    if not text:
        return set()
    plain = unicodedata.normalize("NFKD", html.unescape(text).casefold().translate(_LETTERS))
    plain = "".join(ch for ch in plain if not unicodedata.combining(ch))
    return {t for t in re.split(r"[^a-z0-9]+", plain) if t}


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


def judge_file(page: Mapping[str, Any]) -> FileCredit | str:
    """The credit of a Commons file we may show, or the reason we may not (safe text)."""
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
    if any(mark in c for c in categories for mark in DOUBT_MARKS):
        return "license in doubt (category)"
    # Own work only when the credit says so plainly ('Own work', 'Own work, …'), never a credit
    # that merely contains the words ('Not own work. Source: …', Codex 지적 N1).
    own_work = _text(value("Credit")).lower().startswith("own work")
    if not own_work and not any(mark in c for c in categories for mark in REVIEWED_MARKS):
        return "outside source without license review"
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

    def close(self) -> None:
        self._client.close()

    def _send(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        self.requests += 1
        try:
            response = self._client.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            raise WikimediaError(f"{urlsplit(url).hostname}: {type(exc).__name__}") from exc
        if response.status_code != 200:
            raise WikimediaError(f"{urlsplit(url).hostname}: HTTP {response.status_code}")
        return response

    def candidates(self, dates: Iterable[date]) -> dict[date, dict[str, Candidate]]:
        response = self._send(
            "POST", SPARQL_URL, data={"query": sparql_for(dates)},
            headers={"Accept": "application/sparql-results+json"},
        )
        return parse_candidates(response.json())

    def files(self, names: Iterable[str]) -> dict[str, dict[str, Any]]:
        """File name -> page (imageinfo + every category), following continuation."""
        requested = sorted(set(names))
        params: dict[str, str] = {
            "action": "query", "format": "json", "formatversion": "2", "maxlag": "5",
            "prop": "imageinfo|categories", "cllimit": "max",
            "iiprop": "url|user|extmetadata|mime", "iiurlwidth": str(THUMB_WIDTH),
            "iiextmetadatafilter": "License|LicenseShortName|LicenseUrl|Artist|Credit|NonFree",
            "titles": "|".join(f"File:{name}" for name in requested),
        }
        pages: dict[str, dict[str, Any]] = {}
        aliases: dict[str, str] = {}
        cont: dict[str, str] = {}
        while True:
            data = self._send("GET", COMMONS_API, params={**params, **cont}).json()
            if "error" in data:
                raise WikimediaError(f"commons: {data['error'].get('code', 'error')}")
            query = data.get("query", {})
            for item in query.get("normalized", []):
                aliases[item["from"]] = item["to"]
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
        found = {}
        for name in requested:
            title = aliases.get(f"File:{name}", f"File:{name}")
            if title in pages:
                found[name] = pages[title]
        return found

    def item_names(self, qids: Iterable[str]) -> dict[str, ItemNames]:
        """Korean and English labels and aliases and the Korean Wikipedia article (one query)."""
        response = self._send(
            "POST", SPARQL_URL, data={"query": names_sparql(qids)},
            headers={"Accept": "application/sparql-results+json"},
        )
        return parse_names(response.json())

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
            data = self._send("GET", KOWIKI_API, params={**params, **cont}).json()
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
