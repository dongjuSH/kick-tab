"""YouTube Data API v3 client for official match videos (chat 04, 2026-12-14).

Only three list calls, each 1 quota unit (YouTube quota table): `channels.list` (a channel's
uploads playlist, from its handle or id), `playlistItems.list` (newest uploads, one page) and
`videos.list` (state of up to 50 videos). `search.list` (100 units) is never used.

- The key is read from SecretStr only when building the request; it is never logged or put in
  an error message.
- `before_request` runs before every send (the runner's ownership check, OwnershipLost) and
  `before_spend` before every unit (the job's daily cap); both may raise to stop the run.
- A refused key or project (400, 401, 403), rate limiting (429) and quota exhaustion stop
  every further call of the run, whatever the body (JSON or not). Timeouts, connection
  failures and 5xx are YouTubeTransient: the caller decides; nothing is retried here, so every
  request sent is counted.
- A 200 answer is used only when it has the list `kind` and an `items` list (Codex N5), and
  every item is well formed for its call: an id of the right type that was asked for (by id
  calls), no id twice, and the fields we read (Codex R5). One broken item fails the whole
  answer, so the caller keeps what it had; only an id missing from a valid answer means
  "gone".
"""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
from pydantic import SecretStr

from app.config import settings

BASE_URL = "https://www.googleapis.com/youtube/v3"
QUOTA_REASONS = frozenset({"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded"})
VIDEOS_PER_CALL = 50
STOP_STATUSES = frozenset({400, 401, 403, 429})


PRIVACY = frozenset({"public", "unlisted", "private"})


def _items(
    body: dict[str, Any], kind: str, asked: Sequence[str] | None = None
) -> list[dict[str, Any]]:
    """The items of a well-formed list answer; anything else is an error, not "none". With
    `asked`, every id must be one of them, and none twice."""
    items = body.get("items")
    if body.get("kind") != f"youtube#{kind}ListResponse" or not isinstance(items, list):
        raise YouTubeError(f"malformed {kind} answer")
    ids = [item.get("id") if isinstance(item, dict) else None for item in items]
    if not all(isinstance(i, str) and i for i in ids):
        raise YouTubeError(f"malformed {kind} item")
    if len(set(ids)) != len(ids) or (asked is not None and not set(ids) <= set(asked)):
        raise YouTubeError(f"unexpected {kind} ids")
    return items


def _text(value: Any, what: str) -> str:
    if not isinstance(value, str):
        raise YouTubeError(f"malformed {what}")
    return value


def _timestamp(value: Any, what: str) -> datetime | None:
    """A time the API may leave out (None) or must give with its zone (Codex S5): a value that
    is there but unreadable or without a zone fails the answer. Returned in UTC."""
    if value is None:
        return None
    parsed = _time(value)
    if parsed is None or parsed.tzinfo is None:
        raise YouTubeError(f"malformed {what}")
    return parsed.astimezone(UTC)


def _region(value: Any) -> dict[str, Any] | None:
    """regionRestriction: absent, or `allowed` / `blocked` lists of country codes (S5)."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise YouTubeError("malformed video region")
    for key in ("allowed", "blocked"):
        codes = value.get(key)
        if codes is not None and not (
            isinstance(codes, list) and all(isinstance(c, str) for c in codes)
        ):
            raise YouTubeError("malformed video region")
    return value


class YouTubeError(Exception):
    """Messages carry the HTTP status and the provider's reason only."""


class YouTubeStopped(YouTubeError):
    """No further calls this run: refused key / project, or quota exhausted."""


class YouTubePageTokenInvalid(YouTubeError):
    """A saved page token the API no longer takes (400 invalidPageToken): only that scan
    starts again, the run goes on (Codex A2)."""


class YouTubeTransient(YouTubeError):
    """Timeout, connection failure or a 5xx."""


@dataclass(frozen=True)
class Channel:
    channel_id: str
    title: str
    uploads_playlist_id: str
    handle: str | None


@dataclass(frozen=True)
class Upload:
    video_id: str
    published_at: datetime | None
    # Only when asked for (`uploads(titles=True)`); same cost.
    title: str | None = None


@dataclass(frozen=True)
class VideoState:
    video_id: str
    channel_id: str
    title: str
    # Used for matching in memory only; never stored or sent to the browser.
    description: str
    published_at: datetime | None
    privacy: str  # public / unlisted / private
    embeddable: bool
    # contentDetails.regionRestriction: allowed list without KR, or blocked list with KR.
    plays_in_korea: bool
    duration: str | None  # ISO 8601, e.g. PT3M12S


def _time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def plays_in(region: dict[str, Any] | None, country: str = "KR") -> bool:
    if not region:
        return True
    allowed = region.get("allowed")
    if isinstance(allowed, list):
        return country in allowed
    blocked = region.get("blocked")
    return not (isinstance(blocked, list) and country in blocked)


def _noop() -> None:
    return None


def _channel(item: dict[str, Any]) -> Channel:
    details, snippet = item.get("contentDetails"), item.get("snippet")
    if not isinstance(details, dict) or not isinstance(snippet, dict):
        raise YouTubeError("malformed channel item")
    playlists = details.get("relatedPlaylists")
    uploads = playlists.get("uploads") if isinstance(playlists, dict) else None
    handle = snippet.get("customUrl")
    return Channel(
        item["id"],
        _text(snippet.get("title"), "channel title"),
        _text(uploads, "channel uploads"),
        handle if isinstance(handle, str) else None,
    )


class YouTubeClient:
    def __init__(
        self,
        api_key: SecretStr | None = None,
        *,
        base_url: str = BASE_URL,
        transport: httpx.BaseTransport | None = None,
        timeout_seconds: float = 15.0,
    ) -> None:
        self._key = api_key if api_key is not None else settings.youtube_api_key
        self._http = httpx.Client(
            base_url=base_url,
            timeout=httpx.Timeout(timeout_seconds),
            transport=transport,
            follow_redirects=False,
        )
        # Network attempts sent (each costs one unit, whatever the answer).
        self.request_count = 0
        self.before_request: Callable[[], None] = _noop
        self.before_spend: Callable[[int], None] = lambda _units: None
        # Last check right before the send (the shared count's day, Codex S6).
        self.before_send: Callable[[], None] = _noop
        self._stop_reason: str | None = None

    def __enter__(self) -> "YouTubeClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    @property
    def stopped(self) -> str | None:
        return self._stop_reason

    def _get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        if self._stop_reason:
            raise YouTubeStopped(self._stop_reason)
        key = self._key.get_secret_value()
        if not key:
            self._stop_reason = "missing YOUTUBE_API_KEY"
            raise YouTubeStopped(self._stop_reason)
        # The unit first (it may wait on the shared count), then the ownership check right
        # before sending (Codex R4): a run that lost its lock in the wait sends nothing.
        self.before_spend(1)
        self.before_request()
        self.before_send()
        self.request_count += 1
        try:
            response = self._http.get(path, params={**params, "key": key})
        except httpx.HTTPError as exc:
            raise YouTubeTransient(type(exc).__name__) from None
        if response.status_code >= 500:
            raise YouTubeTransient(f"HTTP {response.status_code}")
        try:
            body = response.json()
        except ValueError:
            body = None
        if response.status_code in STOP_STATUSES and not isinstance(body, dict):
            self._stop_reason = f"HTTP {response.status_code}"
            raise YouTubeStopped(self._stop_reason)
        if body is None:
            raise YouTubeError(f"HTTP {response.status_code} non-JSON body")
        if response.status_code != 200 or not isinstance(body, dict) or "error" in body:
            error = body.get("error") if isinstance(body, dict) else None
            reasons = [
                e.get("reason") for e in (error or {}).get("errors", []) if isinstance(e, dict)
            ]
            reason = next((r for r in reasons if r), None) or str(response.status_code)
            message = f"HTTP {response.status_code} {reason}"
            if reason == "invalidPageToken":
                raise YouTubePageTokenInvalid(message)
            if response.status_code in STOP_STATUSES or reason in QUOTA_REASONS:
                self._stop_reason = message
                raise YouTubeStopped(message)
            raise YouTubeError(message)
        return body

    def channel(
        self, *, handle: str | None = None, channel_id: str | None = None
    ) -> Channel | None:
        params: dict[str, Any] = {"part": "snippet,contentDetails"}
        if channel_id:
            params["id"] = channel_id
        elif handle:
            params["forHandle"] = handle
        else:
            raise ValueError("handle or channel_id")
        items = _items(self._get("/channels", params), "channel")
        if len(items) > 1 or (channel_id and items and items[0]["id"] != channel_id):
            raise YouTubeError("unexpected channel ids")
        return _channel(items[0]) if items else None

    def channels(self, channel_ids: Sequence[str]) -> dict[str, Channel]:
        """Up to 50 channels by id (1 unit); a channel missing from the answer is gone."""
        if not channel_ids:
            return {}
        body = self._get(
            "/channels",
            {"part": "snippet,contentDetails", "id": ",".join(channel_ids), "maxResults": 50},
        )
        found = [_channel(item) for item in _items(body, "channel", channel_ids)]
        return {c.channel_id: c for c in found}

    def uploads(
        self, playlist_id: str, page_token: str | None = None, *, titles: bool = False
    ) -> tuple[list[Upload], str | None]:
        """One page (newest first, up to 50) of a channel's uploads and the next page token."""
        params: dict[str, Any] = {
            "part": "snippet,contentDetails" if titles else "contentDetails",
            "playlistId": playlist_id,
            "maxResults": 50,
        }
        if page_token:
            params["pageToken"] = page_token
        body = self._get("/playlistItems", params)
        uploads = []
        for item in _items(body, "playlistItem"):
            details = item.get("contentDetails")
            if not isinstance(details, dict):
                raise YouTubeError("malformed playlistItem item")
            video_id = _text(details.get("videoId"), "playlistItem video id")
            # videoPublishedAt is left out for private or deleted videos (documented).
            published = _timestamp(details.get("videoPublishedAt"), "playlistItem time")
            title = None
            if titles:
                snippet = item.get("snippet")
                if not isinstance(snippet, dict):
                    raise YouTubeError("malformed playlistItem item")
                title = _text(snippet.get("title"), "playlistItem title")
            uploads.append(Upload(video_id, published, title))
        token = body.get("nextPageToken")
        if token is not None and not (isinstance(token, str) and token):
            raise YouTubeError("malformed page token")
        return uploads, token

    def videos(self, video_ids: Sequence[str]) -> dict[str, VideoState]:
        """States of up to 50 videos. A video missing from the answer is deleted or private."""
        if len(video_ids) > VIDEOS_PER_CALL:
            raise ValueError("at most 50 videos per call")
        if not video_ids:
            return {}
        body = self._get(
            "/videos",
            {
                "part": "snippet,status,contentDetails",
                "id": ",".join(video_ids),
                "maxResults": VIDEOS_PER_CALL,
            },
        )
        states = {}
        for item in _items(body, "video", video_ids):
            snippet, status = item.get("snippet"), item.get("status")
            details = item.get("contentDetails")
            if not all(isinstance(part, dict) for part in (snippet, status, details)):
                raise YouTubeError("malformed video item")
            privacy = status.get("privacyStatus")
            if privacy not in PRIVACY or not isinstance(status.get("embeddable"), bool):
                raise YouTubeError("malformed video status")
            region = _region(details.get("regionRestriction"))
            states[item["id"]] = VideoState(
                video_id=item["id"],
                channel_id=_text(snippet.get("channelId"), "video channel"),
                title=_text(snippet.get("title"), "video title"),
                description=str(snippet.get("description") or ""),
                published_at=_timestamp(snippet.get("publishedAt"), "video time"),
                privacy=privacy,
                # Made-for-kids videos are never embedded here (policy III.E.4 item 10: tracking
                # off and COPPA duties): they get the official link like a blocked embed.
                # An answer without the made-for-kids flag gets the link only (Codex N5).
                embeddable=status.get("embeddable") is True and status.get("madeForKids") is False,
                plays_in_korea=plays_in(region),
                duration=details.get("duration")
                if isinstance(details.get("duration"), str)
                else None,
            )
        return states

    def videos_in_batches(self, video_ids: Iterable[str]) -> dict[str, VideoState]:
        ids = list(dict.fromkeys(video_ids))
        states: dict[str, VideoState] = {}
        for start in range(0, len(ids), VIDEOS_PER_CALL):
            states.update(self.videos(ids[start : start + VIDEOS_PER_CALL]))
        return states
