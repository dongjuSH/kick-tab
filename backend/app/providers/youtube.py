"""YouTube Data API v3 client for official match videos (chat 04, 2026-12-14).

Only three list calls, each 1 quota unit (YouTube quota table): `channels.list` (a channel's
uploads playlist, from its handle or id), `playlistItems.list` (newest uploads, one page) and
`videos.list` (state of up to 50 videos). `search.list` (100 units) is never used.

- The key is read from SecretStr only when building the request; it is never logged or put in
  an error message.
- `before_request` runs before every send (the runner's ownership check, OwnershipLost) and
  `before_spend` before every unit (the job's daily cap); both may raise to stop the run.
- A refused key or project (400, 401, 403 other than quota) and quota exhaustion stop every
  further call of the run. Timeouts, connection failures and 5xx are YouTubeTransient: the
  caller decides; nothing is retried here, so every request sent is counted.
"""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx
from pydantic import SecretStr

from app.config import settings

BASE_URL = "https://www.googleapis.com/youtube/v3"
QUOTA_REASONS = frozenset({"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded"})
VIDEOS_PER_CALL = 50


class YouTubeError(Exception):
    """Messages carry the HTTP status and the provider's reason only."""


class YouTubeStopped(YouTubeError):
    """No further calls this run: refused key / project, or quota exhausted."""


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
        self.before_request()
        self.before_spend(1)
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
            raise YouTubeError(f"HTTP {response.status_code} non-JSON body") from None
        if response.status_code != 200 or not isinstance(body, dict) or "error" in body:
            error = body.get("error") if isinstance(body, dict) else None
            reasons = [
                e.get("reason") for e in (error or {}).get("errors", []) if isinstance(e, dict)
            ]
            reason = next((r for r in reasons if r), None) or str(response.status_code)
            message = f"HTTP {response.status_code} {reason}"
            if response.status_code in (400, 401, 403) or reason in QUOTA_REASONS:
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
        items = self._get("/channels", params).get("items") or []
        if not items:
            return None
        item = items[0]
        uploads = (item.get("contentDetails") or {}).get("relatedPlaylists", {}).get("uploads")
        if not isinstance(uploads, str):
            return None
        snippet = item.get("snippet") or {}
        return Channel(
            item["id"], str(snippet.get("title") or ""), uploads, snippet.get("customUrl")
        )

    def uploads(
        self, playlist_id: str, page_token: str | None = None
    ) -> tuple[list[Upload], str | None]:
        """One page (newest first, up to 50) of a channel's uploads and the next page token."""
        params: dict[str, Any] = {
            "part": "contentDetails",
            "playlistId": playlist_id,
            "maxResults": 50,
        }
        if page_token:
            params["pageToken"] = page_token
        body = self._get("/playlistItems", params)
        uploads = []
        for item in body.get("items") or []:
            details = item.get("contentDetails") or {}
            video_id = details.get("videoId")
            if isinstance(video_id, str):
                uploads.append(Upload(video_id, _time(details.get("videoPublishedAt"))))
        token = body.get("nextPageToken")
        return uploads, token if isinstance(token, str) else None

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
        for item in body.get("items") or []:
            snippet = item.get("snippet") or {}
            status = item.get("status") or {}
            details = item.get("contentDetails") or {}
            states[item["id"]] = VideoState(
                video_id=item["id"],
                channel_id=str(snippet.get("channelId") or ""),
                title=str(snippet.get("title") or ""),
                description=str(snippet.get("description") or ""),
                published_at=_time(snippet.get("publishedAt")),
                privacy=str(status.get("privacyStatus") or ""),
                # Made-for-kids videos are never embedded here (policy III.E.4 item 10: tracking
                # off and COPPA duties): they get the official link like a blocked embed.
                embeddable=status.get("embeddable") is True
                and status.get("madeForKids") is not True,
                plays_in_korea=plays_in(details.get("regionRestriction")),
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
