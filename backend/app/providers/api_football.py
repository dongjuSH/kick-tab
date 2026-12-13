"""API-Football client skeleton (chat 01). Chat 03 adds endpoint-specific helpers.

Safety rules (guide §6.5):
- The key is read from SecretStr only when building a request and never logged or raised.
- Every network attempt, retries included, first takes a send slot and reserves one unit of
  the day's budget in the budget every process shares (`api_quota`, 10 SEO A 2026-12-04):
  at most 250/min spread evenly, 7,000/day, lower priorities stopping earlier.
- HTTP 200 with a non-empty `errors` body is a failure (COM-004), never an empty result.
- Network errors and 5xx are retried at most twice with exponential backoff, then stop.
  401/403/429 and quota errors stop further calls for this client; no polling, no loops.
"""

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx
from pydantic import SecretStr

from app.config import settings
from app.providers.api_quota import (
    BUCKETS,
    Quota,
    QuotaDenied,
    QuotaUnavailable,
    default_quota,
)

logger = logging.getLogger(__name__)

QUOTA_HEADERS = (
    "x-ratelimit-requests-limit",
    "x-ratelimit-requests-remaining",
    "x-ratelimit-limit",
    "x-ratelimit-remaining",
)
_STOP_WORDS = ("rate limit", "ratelimit", "request limit", "too many", "quota", "suspended")
STOP_STATUSES = frozenset({401, 403, 429})


class ApiFootballError(Exception):
    """Base error. Messages never include the API key or raw response bodies."""


class ApiFootballConfigError(ApiFootballError):
    pass


class ApiFootballBudgetExceeded(ApiFootballError):
    """The shared budget or send pace does not allow this request now (not a provider
    answer: nothing is stored as 'not provided')."""


class ApiFootballBudgetUnavailable(ApiFootballError):
    """The shared budget could not be checked, so nothing was sent."""


class ApiFootballStopped(ApiFootballError):
    """Auth/quota failure earlier in this run; further calls are refused."""


class ApiFootballResponseError(ApiFootballError):
    """HTTP 200 (or 4xx) with an `errors` body. Must not be stored as empty data."""

    def __init__(self, message: str, *, status_code: int, error_keys: list[str]) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_keys = error_keys


class ApiFootballUnavailable(ApiFootballError):
    """Network error or 5xx after the retry limit."""


@dataclass(frozen=True)
class ApiFootballResult:
    endpoint: str
    params: Mapping[str, Any]
    status_code: int
    response: Any
    results: int | None
    paging: Mapping[str, Any]
    quota: Mapping[str, str]


class ApiFootballClient:
    def __init__(
        self,
        api_key: SecretStr | None = None,
        *,
        base_url: str | None = None,
        quota: Quota | None = None,
        bucket: str = "scheduled",
        max_wait: float | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout_seconds: float = 10.0,
        max_retries: int = 2,
        backoff_seconds: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._api_key = api_key if api_key is not None else settings.api_football_key
        if bucket not in BUCKETS:
            raise ValueError(f"Unknown API-Football budget bucket: {bucket}")
        self.quota = quota or default_quota()
        self.bucket = bucket
        self.max_wait = max_wait  # longest wait for a send slot (pages); None = jobs wait
        # Checked before reserving and again right before sending (TOP 5: its deadline or
        # cancellation). True stops this client like an auth failure, nothing is sent.
        self.should_stop: Callable[[], bool] = lambda: False
        # Raises to refuse a send (a sync run that lost its row: runner ownership). Checked
        # before reserving and again right before sending; nothing is sent when it raises.
        self.before_request: Callable[[], None] = lambda: None
        self.max_retries = max_retries
        self.backoff_seconds = backoff_seconds
        self._sleep = sleep
        self._http = httpx.Client(
            base_url=base_url or settings.api_football_base_url,
            timeout=httpx.Timeout(timeout_seconds),
            transport=transport,
            follow_redirects=False,
        )
        self.request_count = 0  # network attempts in this client's lifetime (sync_runs)
        self.last_quota: dict[str, str] = {}
        self._stop_reason: str | None = None

    def __enter__(self) -> "ApiFootballClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    def get(self, endpoint: str, params: Mapping[str, Any] | None = None) -> ApiFootballResult:
        params = dict(params or {})
        key = self._api_key.get_secret_value()
        if not key:
            raise ApiFootballConfigError("API_FOOTBALL_KEY is not configured")
        attempt = 0
        while True:
            if self._stop_reason:
                raise ApiFootballStopped(self._stop_reason)
            self.before_request()
            self._reserve()
            self.before_request()
            self.request_count += 1
            try:
                response = self._http.get(
                    endpoint, params=params, headers={"x-apisports-key": key}
                )
            except httpx.HTTPError as exc:
                logger.warning("API-Football %s network error: %s", endpoint, type(exc).__name__)
                if attempt >= self.max_retries:
                    raise ApiFootballUnavailable(
                        f"API-Football {endpoint} unreachable after {attempt + 1} attempts"
                    ) from None
                self._backoff(attempt)
                attempt += 1
                continue

            self._record_quota(response)
            logger.info("API-Football %s -> HTTP %s", endpoint, response.status_code)
            if response.status_code >= 500:
                if attempt >= self.max_retries:
                    raise ApiFootballUnavailable(
                        f"API-Football {endpoint} returned HTTP {response.status_code}"
                    )
                self._backoff(attempt)
                attempt += 1
                continue
            return self._parse(endpoint, params, response)

    def _parse(
        self, endpoint: str, params: dict[str, Any], response: httpx.Response
    ) -> ApiFootballResult:
        status = response.status_code
        try:
            body = response.json()
        except ValueError:
            body = None
        errors = body.get("errors") if isinstance(body, dict) else None
        error_keys = _error_keys(errors)

        # Auth/rate-limit statuses stop this client whatever the body looks like (HTML or
        # text bodies included), before any other check can raise first.
        if status in STOP_STATUSES:
            self._stop_reason = (
                f"API-Football stopped after HTTP {status} ({', '.join(error_keys) or 'auth'})"
            )
            raise ApiFootballResponseError(
                f"API-Football {endpoint} returned HTTP {status}",
                status_code=status,
                error_keys=error_keys,
            )
        if not isinstance(body, dict):
            raise ApiFootballResponseError(
                f"API-Football {endpoint} returned a non-JSON body",
                status_code=status,
                error_keys=["decode"],
            )
        if errors not in (None, [], {}):
            text = str(errors).lower()  # only matched against keywords, never logged
            if any(word in text for word in _STOP_WORDS):
                self._stop_reason = (
                    f"API-Football stopped after quota errors ({', '.join(error_keys)})"
                )
            raise ApiFootballResponseError(
                f"API-Football {endpoint} returned errors: {', '.join(error_keys)}",
                status_code=status,
                error_keys=error_keys,
            )
        if status >= 400:
            raise ApiFootballResponseError(
                f"API-Football {endpoint} returned HTTP {status}",
                status_code=status,
                error_keys=[],
            )
        return ApiFootballResult(
            endpoint=endpoint,
            params=params,
            status_code=status,
            response=body.get("response"),
            results=body.get("results"),
            paging=body.get("paging") or {},
            quota=dict(self.last_quota),
        )

    def _reserve(self) -> date:
        """One unit of the day's budget, then a send slot, then the request leaves at once.

        The slot comes last so nothing (no budget lock, no DB round trip) stands between the
        slot and the send (Codex 검증 2026-12-04 N1). Days are compared on the database clock
        only (N5): when the slot falls on a later UTC day than the reservation, that day's
        budget is reserved once the slot has passed (the earlier unit stays spent,
        conservatively) and a new slot is taken."""
        try:
            self._check_stop()
            day = self.quota.reserve(self.bucket)
            for _ in range(3):
                if self.quota.take_slot(self.max_wait) == day:
                    break
                day = self.quota.reserve(self.bucket)
            else:
                raise QuotaUnavailable("API-Football budget day kept changing")
            self._check_stop()
            return day
        except QuotaDenied as exc:
            raise ApiFootballBudgetExceeded(str(exc)) from None
        except QuotaUnavailable as exc:
            raise ApiFootballBudgetUnavailable(str(exc)) from None

    def _check_stop(self) -> None:
        if self.should_stop():
            self._stop_reason = "API-Football client stopped by its caller (deadline)"
            raise ApiFootballStopped(self._stop_reason)

    def _record_quota(self, response: httpx.Response) -> None:
        """Keep the provider's quota headers for diagnosis only. They neither count toward nor
        stop the budget: right after 00:00 UTC they were seen still carrying the previous day's
        count (2026-12-05). Our reservations count; /status is reconciled hourly."""
        quota = {name: response.headers[name] for name in QUOTA_HEADERS if name in response.headers}
        if quota:
            self.last_quota = quota

    def provider_usage(self) -> tuple[int, int]:
        """(requests used today, daily limit) from /status, which the provider does not count
        against the quota (api_quota_seed: at the switch and hourly). Takes a send slot but
        no budget."""
        key = self._api_key.get_secret_value()
        if not key:
            raise ApiFootballConfigError("API_FOOTBALL_KEY is not configured")
        self.before_request()
        try:
            self.quota.take_slot(None)
        except QuotaUnavailable as exc:
            raise ApiFootballBudgetUnavailable(str(exc)) from None
        self.before_request()
        response = self._http.get("/status", headers={"x-apisports-key": key})
        result = self._parse("/status", {}, response)
        body = result.response if isinstance(result.response, dict) else {}
        requests = body.get("requests")
        requests = requests if isinstance(requests, dict) else {}
        current, limit = requests.get("current"), requests.get("limit_day")
        # Plain integers only (not bool, float or text), within the plan's limit.
        if not (type(current) is int and type(limit) is int and 0 <= current <= limit
                and limit > 0):
            raise ApiFootballResponseError(
                "API-Football /status has no valid request counts", status_code=200,
                error_keys=["requests"],
            )
        return current, limit

    def _backoff(self, attempt: int) -> None:
        self._sleep(self.backoff_seconds * (2**attempt))


def _error_keys(errors: Any) -> list[str]:
    # Keep only keys/short labels; provider messages may echo request details.
    if isinstance(errors, dict):
        return sorted(str(name) for name in errors)
    if isinstance(errors, list):
        return [f"error[{index}]" for index, _ in enumerate(errors)]
    return ["errors"] if errors else []


def view_client() -> ApiFootballClient:
    """A client for supplements fetched while a page is open (person or crawler): the 'view'
    budget, and the page gives up waiting for a send slot after a few seconds."""
    return ApiFootballClient(bucket="view", max_wait=settings.api_quota_view_max_wait)
