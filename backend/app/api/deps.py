"""Shared FastAPI dependencies: CSRF header check and per-client request limits."""

import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from fastapi import Request

from app.api.errors import ApiError
from app.config import settings
from app.core.rate_limit import Limit, RateLimiter, client_ip, rate_key, retry_after_header

CSRF_HEADER = "X-KickTab-Client"
CSRF_HEADER_VALUE = "web"
# Kakao's server calls this one path; it proves itself with the admin key instead (§6.2).
KAKAO_NOTICE_PATH = "/api/v1/auth/kakao/unlinked"
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
# Server rendering asks for stored data only (10 SEO B): a crawler opening pages must not
# start provider supplements. Sent by a browser it only skips the supplement (no access change).
STORED_ONLY_HEADER = "X-KickTab-Stored-Only"


def stored_only(request: Request) -> bool:
    return request.headers.get(STORED_ONLY_HEADER) == "1"


def require_csrf(request: Request) -> None:
    """Changing requests must carry X-KickTab-Client: web and an allowed Origin (§6.2).

    A missing Origin is accepted (non-browser clients); the custom header already forces a
    CORS preflight for cross-site browser requests.
    """
    if request.method not in UNSAFE_METHODS or request.url.path == KAKAO_NOTICE_PATH:
        return
    if request.headers.get(CSRF_HEADER) != CSRF_HEADER_VALUE:
        raise ApiError(403, "FORBIDDEN", "허용되지 않은 요청입니다.", details={"reason": "csrf"})
    origin = request.headers.get("origin")
    if origin is not None and origin not in settings.cors_origins:
        raise ApiError(403, "FORBIDDEN", "허용되지 않은 요청입니다.", details={"reason": "origin"})


@dataclass(frozen=True)
class SharedCounter:
    """A scope-wide counter several `RateLimit`s count against together. Its lock is the
    one every sharing limit takes, so checking and recording stay one step across them
    (Codex R2: two limits each checking before either recorded let one extra through)."""

    key: str
    limiter: RateLimiter
    lock: threading.Lock = field(default_factory=threading.Lock)


class RateLimit:
    """Per-client limits plus optional scope-wide limits (key = scope + client IP).

    Replace `key_func` to key by user etc. `global_limits` cap the whole scope regardless
    of client: the safety net for a forged X-Forwarded-For (guide §10.2 C-08). A request is
    counted only when both pass, so rejected requests never create client state.

    `shared_global` lets several limits (e.g. members and guests of one form) count against
    one scope-wide counter (and share its lock) instead of each getting its own.

    Call the instance (e.g. as a dependency).
    """

    def __init__(
        self,
        scope: str,
        limits: Sequence[Limit],
        key_func: Callable[[Request], str] | None = None,
        global_limits: Sequence[Limit] = (),
        shared_global: SharedCounter | None = None,
    ) -> None:
        self.scope = scope
        self.limiter = RateLimiter(limits)
        if shared_global is not None:
            self.global_key = shared_global.key
            self.global_limiter: RateLimiter | None = shared_global.limiter
            self._lock = shared_global.lock
        else:
            self.global_key = scope
            self.global_limiter = RateLimiter(global_limits) if global_limits else None
            self._lock = threading.Lock()
        self.key_func = key_func or (
            lambda request: rate_key(client_ip(request, settings.trusted_proxies))
        )

    def reset(self) -> None:
        self.limiter.reset()
        if self.global_limiter:
            self.global_limiter.reset()

    def __call__(self, request: Request) -> None:
        key = f"{self.scope}:{self.key_func(request)}"
        with self._lock:
            waits = [self.limiter.check(key)]
            if self.global_limiter:
                waits.append(self.global_limiter.check(self.global_key))
            blocked = [wait for wait in waits if wait is not None]
            if not blocked:
                self.limiter.record(key)
                if self.global_limiter:
                    self.global_limiter.record(self.global_key)
                return
        raise ApiError(
            429,
            "RATE_LIMITED",
            "요청이 너무 많습니다. 잠시 후 다시 시도해 주세요.",
            headers={"Retry-After": retry_after_header(max(blocked))},
        )
