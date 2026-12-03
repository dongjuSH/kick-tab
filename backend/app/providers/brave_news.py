"""Brave Search API news search client (chat 03, P-08 2026-12-01).

- GET https://api.search.brave.com/res/v1/news/search, key in X-Subscription-Token. The key
  is read from SecretStr only when building the request; it is never logged or raised.
- Error bodies ({"type": "ErrorResponse", "error": {...}}), non-2xx and non-JSON bodies are
  failures, never an empty result. A refused key or plan (400·401·403·404·422) and limits
  (429) stop further calls of the run. A timeout, a broken connection or a 5xx is
  BraveNewsTransient: the news job retries that query once (2026-12-03); nothing is retried
  here, so every request sent is counted by the caller.
- Only title, url, description (memory only, for classification), publish time and the
  source host are read; thumbnails and extra snippets are not requested or kept.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
from pydantic import SecretStr

from app.config import settings

logger = logging.getLogger(__name__)
BASE_URL = "https://api.search.brave.com"
SEARCH_PATH = "/res/v1/news/search"
STOP_STATUSES = frozenset({400, 401, 403, 404, 422, 429})
# Sources (2026-12-03, Goggles test: 0 results outside the list, all kept results football):
# sports-dedicated outlets with football desks and the wire services. Everything else is
# discarded by Brave itself, so general sites, blogs and search-summary pages never arrive.
NEWS_SOURCES = (
    "spotvnews.co.kr", "sports.khan.co.kr", "sportschosun.com", "sports.chosun.com",
    "mydaily.co.kr", "xportsnews.com", "interfootball.co.kr", "besteleven.com",
    "fourfourtwo.co.kr", "isplus.com", "starnewskorea.com", "osen.co.kr", "sportsseoul.com",
    "sports.donga.com", "sports.hankooki.com", "mksports.co.kr", "sportalkorea.com",
    "footballist.co.kr", "sportsworldi.com", "stoo.com", "sportsq.co.kr", "joynews24.com",
    "yna.co.kr", "yonhapnewstv.co.kr", "news1.kr", "newsis.com",
)
# Inline Goggle (Search plan feature): drop every result, then keep the listed sites.
SOURCES_GOGGLE = "\n".join(["$discard", *(f"$boost,site={site}" for site in NEWS_SOURCES)])


def listed_source(host: str) -> bool:
    """The host is one of NEWS_SOURCES or a subdomain of one (www., m.)."""
    host = host.lower().rstrip(".")
    return any(host == site or host.endswith(f".{site}") for site in NEWS_SOURCES)


# One request per query per run (documentation 2026-12-02): up to 50 results (the maximum),
# published in the last 24 hours (`pd`), Korean news for Korea, the query taken as written.
SEARCH_PARAMS = {
    "country": "KR",
    "search_lang": "ko",
    "ui_lang": "ko-KR",
    "count": 50,
    "freshness": "pd",
    "spellcheck": "false",
    "extra_snippets": "false",
    "goggles": SOURCES_GOGGLE,
}


class BraveNewsError(Exception):
    """Messages carry the HTTP status / error code only."""


class BraveNewsConfigError(BraveNewsError):
    pass


class BraveNewsStopped(BraveNewsError):
    pass


class BraveNewsTransient(BraveNewsError):
    """Timeout, connection failure or a 5xx: worth one more try."""


@dataclass(frozen=True)
class BraveNewsItem:
    title: str
    url: str
    # Used for classification in memory only; never stored or sent to the browser.
    description: str
    published_at: datetime | None


class BraveNewsClient:
    def __init__(
        self,
        api_key: SecretStr | None = None,
        *,
        base_url: str = BASE_URL,
        transport: httpx.BaseTransport | None = None,
        timeout_seconds: float = 10.0,
        min_interval_seconds: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._key = api_key if api_key is not None else settings.brave_search_api_key
        self._http = httpx.Client(
            base_url=base_url,
            timeout=httpx.Timeout(timeout_seconds),
            transport=transport,
            follow_redirects=False,
        )
        self._interval = min_interval_seconds
        self._sleep = sleep
        self._last: float | None = None
        self.request_count = 0
        self._stop_reason: str | None = None

    def __enter__(self) -> "BraveNewsClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    @property
    def configured(self) -> bool:
        return bool(self._key.get_secret_value())

    def pace(self) -> None:
        """Wait out the minimum interval since the previous request. The news job calls it
        before taking the request's time and checking its limits, so the time it records is
        the time the request is sent (Codex 2026-12-03); `search` calls it too."""
        if self._last is not None:
            wait = self._interval - (time.monotonic() - self._last)
            if wait > 0:
                self._sleep(wait)

    def search(self, query: str) -> list[BraveNewsItem]:
        key = self._key.get_secret_value()
        if not key:
            raise BraveNewsConfigError("BRAVE_SEARCH_API_KEY is not configured")
        if self._stop_reason:
            raise BraveNewsStopped(self._stop_reason)
        self.pace()
        self.request_count += 1
        self._last = time.monotonic()
        try:
            response = self._http.get(
                SEARCH_PATH,
                params={"q": query, **SEARCH_PARAMS},
                headers={"X-Subscription-Token": key, "Accept": "application/json"},
            )
        except httpx.HTTPError as exc:
            raise BraveNewsTransient(f"Brave news unreachable ({type(exc).__name__})") from None
        logger.info("Brave news search -> HTTP %s", response.status_code)
        return self._parse(response)

    def _parse(self, response: httpx.Response) -> list[BraveNewsItem]:
        status = response.status_code
        try:
            body = response.json()
        except ValueError:
            body = None
        error = body.get("error") if isinstance(body, dict) else None
        # Only short codes are kept; free-form details could echo request data.
        code = str(error.get("code") or "")[:30] if isinstance(error, dict) else ""
        if status in STOP_STATUSES:
            self._stop_reason = f"Brave news stopped after HTTP {status} ({code or 'error'})"
            raise BraveNewsStopped(self._stop_reason)
        if status >= 500:
            raise BraveNewsTransient(f"Brave news error HTTP {status} ({code or 'http-error'})")
        if not isinstance(body, dict):
            raise BraveNewsError(f"Brave news returned a non-JSON body (HTTP {status})")
        if not 200 <= status < 300 or error:
            raise BraveNewsError(f"Brave news error HTTP {status} ({code or 'http-error'})")
        results = body.get("results")
        if not isinstance(results, list):
            raise BraveNewsError("Brave news response has no results array")
        return [_item(row) for row in results if isinstance(row, dict)]


def _published(value: Any) -> datetime | None:
    """`page_age` is an ISO date-time without a zone in the documentation: read as UTC."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _item(row: dict[str, Any]) -> BraveNewsItem:
    return BraveNewsItem(
        title=str(row.get("title") or ""),
        url=str(row.get("url") or ""),
        description=str(row.get("description") or ""),
        published_at=_published(row.get("page_age")),
    )
