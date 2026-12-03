"""Cloudflare Turnstile check before a verification mail is sent (10 deploy).

Mailing a code spends the provider's daily quota, so automated callers are stopped here:
the browser widget gives a single-use token (5 minutes) and the server confirms it with
Siteverify. Without a secret the check is skipped in local/test only; any other
environment refuses instead of silently mailing without it.
"""

import logging

import httpx

from app.api.errors import ApiError
from app.config import settings

logger = logging.getLogger(__name__)

SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
MAX_TOKEN_LENGTH = 2048
# Siteverify error codes that mean the visitor's token is bad (expired, reused, missing).
TOKEN_ERRORS = {"missing-input-response", "invalid-input-response", "timeout-or-duplicate"}
FAILED = "자동 입력 방지 확인에 실패했습니다. 확인을 다시 진행한 뒤 인증번호를 요청해 주세요."
UNAVAILABLE = (
    "자동 입력 방지 확인을 할 수 없어 인증번호를 보내지 못했습니다. 잠시 후 다시 시도해 주세요."
)


def code_action(purpose: str) -> str:
    """Widget action per purpose (letters, digits, '_' and '-' only)."""
    return f"code_{purpose}"


def verify_human(
    token: str | None,
    remote_ip: str,
    action: str,
    client: httpx.Client | None = None,
) -> None:
    """Raise ApiError unless Turnstile confirms the token (or the check is off locally)."""
    secret = settings.turnstile_secret_key.get_secret_value().strip()
    if not secret:
        if settings.secure_cookies:  # not local/development/test
            logger.error("Turnstile secret is not configured")
            raise ApiError(503, "UPSTREAM_UNAVAILABLE", UNAVAILABLE)
        return
    if not token or len(token) > MAX_TOKEN_LENGTH:
        raise ApiError(400, "HUMAN_CHECK_FAILED", FAILED)
    form = {"secret": secret, "response": token}
    if remote_ip and remote_ip != "unknown":
        form["remoteip"] = remote_ip
    try:
        if client is None:
            with httpx.Client(timeout=10.0) as owned:
                response = owned.post(SITEVERIFY_URL, data=form)
        else:
            response = client.post(SITEVERIFY_URL, data=form)
        result = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Turnstile check unavailable: %s", type(exc).__name__)
        raise ApiError(503, "UPSTREAM_UNAVAILABLE", UNAVAILABLE) from None
    # Provider trouble or our own configuration is not the visitor's fault (Codex 10 N3):
    # anything but a 200 JSON object, or an error code outside the token's own problems.
    if response.status_code != 200 or not isinstance(result, dict):
        logger.warning("Turnstile check unavailable: HTTP %s", response.status_code)
        raise ApiError(503, "UPSTREAM_UNAVAILABLE", UNAVAILABLE)
    codes = result.get("error-codes")
    codes = [str(code) for code in codes] if isinstance(codes, list) else []
    success = result.get("success")
    if not isinstance(success, bool) or (success is False and not codes):
        # `{}`, `{"success": "true"}` or a failure without a reason: a malformed answer.
        logger.warning("Turnstile check unavailable: malformed answer")
        raise ApiError(503, "UPSTREAM_UNAVAILABLE", UNAVAILABLE)
    if success is False:
        if any(code not in TOKEN_ERRORS for code in codes):
            logger.warning("Turnstile check unavailable: %s", ",".join(codes))
            raise ApiError(503, "UPSTREAM_UNAVAILABLE", UNAVAILABLE)
        logger.info("Turnstile rejected: %s", ",".join(codes) or "no error code")
        raise ApiError(400, "HUMAN_CHECK_FAILED", FAILED)
    # Real widgets echo the action they were given; only Cloudflare's test secrets (local
    # checks) answer without one, so a missing action is accepted outside production only.
    returned = result.get("action")
    if returned != action and not (returned is None and not settings.secure_cookies):
        logger.info("Turnstile rejected: action")
        raise ApiError(400, "HUMAN_CHECK_FAILED", FAILED)
