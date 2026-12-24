"""Kakao and Google sign-in (chat 02, docs/social-login-plan.md §5).

`start` and `callback` are page moves, so they always answer with a redirect: failures go to
`/login?error=`. The signup page then uses `social/*` with the key cookie. With
`SOCIAL_LOGIN_ENABLED` off all of these are 404; Kakao's notice is taken either way.
"""

import hmac
import re
from typing import Annotated
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.api.auth import member_schema, set_session_cookies
from app.api.deps import KAKAO_NOTICE_PATH, RateLimit
from app.api.errors import ApiError
from app.api.routes.auth import (
    Db,
    Sender,
    account_limit,
    code_email_limiter,
    code_send_limit,
    hit,
    mail_with_quota,
)
from app.api.social_cookies import (
    SIGNUP_COOKIE,
    Transaction,
    clear_signup_key,
    clear_transaction,
    matching_transaction,
    set_signup_key,
    set_transaction,
)
from app.config import settings
from app.core.rate_limit import Limit, client_ip
from app.db.session import get_sessionmaker
from app.providers.social_login import (
    Provider,
    SocialProviderError,
    authorize_url,
    configured,
    fetch_profile,
)
from app.schemas.auth import (
    EmailCodeSent,
    MemberResponse,
    SocialCodeRequest,
    SocialOptions,
    SocialPending,
    SocialSignupRequest,
)
from app.schemas.common import DataResponse
from app.services import auth_security as sec
from app.services import social
from app.services.accounts import RESEND_WAIT, utcnow
from app.services.turnstile import code_action, verify_human

AUTH_PAGES = ("/login", "/signup", "/password-reset")
RETURN_TO_MAX = 512
NOTICE_MAX_BYTES = 4096
MEMBER_NUMBER = re.compile(r"[0-9]{1,20}")
# "." and ".." would be resolved by the browser into another path.
DOT_SEGMENT = re.compile(r"/\.{1,2}(/|$)")
BROKEN_ESCAPE = re.compile(r"%(?![0-9a-fA-F]{2})")

social_move_limit = RateLimit("auth-social", [Limit(40, 10 * 60)])


def require_social_login() -> None:
    if not settings.social_login_enabled:
        raise ApiError(404, "NOT_FOUND", "요청한 정보를 찾을 수 없습니다.")


router = APIRouter(prefix="/auth", tags=["auth"])
switched = APIRouter(dependencies=[Depends(require_social_login)])


def safe_return_to(value: str | None) -> str:
    """Same rule as the pages (`returnTo.ts`): an internal path, never an auth page."""
    if not value or len(value) > RETURN_TO_MAX or not value.startswith("/"):
        return "/"
    if value.startswith("//") or re.search(r"[\x00-\x20\x7f\\]", value):
        return "/"
    try:
        parts = urlsplit(value)
        # The page router also matches the decoded path ("/%6cogin"), so the rules look at it.
        path = unquote(parts.path, errors="strict")
    except ValueError:
        return "/"
    if parts.scheme or parts.netloc or path.startswith("//") or DOT_SEGMENT.search(path):
        return "/"
    if BROKEN_ESCAPE.search(parts.path):
        return "/"
    if any(path == page or path.startswith(f"{page}/") for page in AUTH_PAGES):
        return "/"
    return value


def _to(path: str) -> RedirectResponse:
    # Non-ASCII is encoded by RedirectResponse; `path` is one of ours or passed safe_return_to.
    return RedirectResponse(path, status_code=status.HTTP_302_FOUND)


def _to_login(error: str, return_to: str = "/") -> RedirectResponse:
    query = {"error": error}
    if return_to != "/":
        query["returnTo"] = return_to
    return _to(f"/login?{urlencode(query)}")


@router.get("/social/options")
def read_options() -> DataResponse[SocialOptions]:
    """Whether the login and signup pages show the Kakao and Google buttons."""
    return DataResponse(data=SocialOptions(enabled=settings.social_login_enabled))


@switched.get("/{provider}/start", response_class=RedirectResponse, status_code=302)
def start(provider: Provider, request: Request, returnTo: str | None = None) -> RedirectResponse:  # noqa: N803
    return_to = safe_return_to(returnTo)
    try:
        social_move_limit(request)
        if not configured(provider):
            return _to_login("provider", return_to)
        transaction = Transaction(
            provider=provider,
            state=sec.new_token(),
            verifier=sec.new_token(),
            nonce=sec.new_token(),
            return_to=return_to,
        )
        response = _to(
            authorize_url(provider, transaction.state, transaction.verifier, transaction.nonce)
        )
        set_transaction(response, transaction, utcnow())
    except (ApiError, sec.AuthNotConfigured):
        return _to_login("provider", return_to)
    return response


@switched.get("/{provider}/callback", response_class=RedirectResponse, status_code=302)
def callback(
    provider: Provider,
    request: Request,
    db: Db,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    try:
        social_move_limit(request)
        transaction = matching_transaction(request, provider, state)
    except (ApiError, sec.AuthNotConfigured):
        return _to_login("provider")
    if transaction is None:
        # An older tab, or too late: the cookie of a newer tab stays as it is (D-8).
        return _to_login("expired")
    response = _finish(db, transaction, code, error)
    clear_transaction(response)
    return response


def _finish(
    db: Session, transaction: Transaction, code: str | None, error: str | None
) -> RedirectResponse:
    if error or not code:
        reason = "cancelled" if error == "access_denied" else "provider"
        return _to_login(reason, transaction.return_to)
    try:
        profile = fetch_profile(transaction.provider, code, transaction.verifier, transaction.nonce)
        entered = social.enter(db, profile, transaction.return_to, utcnow())
    except SocialProviderError:
        return _to_login("provider", transaction.return_to)
    except social.SocialRefused as refused:
        return _to_login(refused.reason, transaction.return_to)
    if isinstance(entered, social.SignupStarted):
        response = _to("/signup/social")
        set_signup_key(response, entered.key)
        return response
    response = _to(transaction.return_to)
    set_session_cookies(response, entered.tokens)
    return response


def _signup_key(request: Request, signup_id: str) -> str:
    """The key cookie, when it still belongs to the sign-up the form was opened for."""
    key = request.cookies.get(SIGNUP_COOKIE)
    if not key or not hmac.compare_digest(social.signup_id(key).encode(), signup_id.encode()):
        raise social.expired_error()
    return key


@switched.get("/social/pending")
def read_pending(request: Request, db: Db) -> DataResponse[SocialPending]:
    key = request.cookies.get(SIGNUP_COOKIE) or ""
    row = social.pending(db, key, utcnow)
    return DataResponse(
        data=SocialPending(
            provider=row.provider,  # type: ignore[arg-type]
            email=row.email or "",
            signup_id=social.signup_id(key),
            code_required=social.code_needed(row),
            return_to=safe_return_to(row.return_to),
            expires_at=row.expires_at,
        )
    )


@switched.post("/social/code", dependencies=[Depends(code_send_limit)])
def send_code(
    payload: SocialCodeRequest, request: Request, db: Db, sender: Sender
) -> DataResponse[EmailCodeSent]:
    """Only to the address the provider gave for this browser's open sign-up."""
    key = _signup_key(request, payload.signup_id)
    address = social.pending(db, key, utcnow).email or ""
    verify_human(
        payload.turnstile_token,
        client_ip(request, settings.trusted_proxies),
        code_action("signup"),
    )
    hit(code_email_limiter, f"signup:{address}")
    sent_at, expires_at = mail_with_quota(
        sender, lambda tracked: social.request_code(db, key, tracked, utcnow)
    )
    return DataResponse(data=EmailCodeSent(expires_at=expires_at, resend_at=sent_at + RESEND_WAIT))


@switched.post(
    "/social/complete",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(account_limit)],
)
def complete(
    payload: SocialSignupRequest, request: Request, db: Db, response: Response
) -> MemberResponse:
    agreements = payload.agreements
    user, tokens = social.complete(
        db,
        _signup_key(request, payload.signup_id),
        payload.nickname,
        {
            "terms_of_service": agreements.terms_of_service,
            "privacy_collection": agreements.privacy_collection,
            "age_14_or_older": agreements.age_14_or_older,
        },
        payload.code,
        utcnow,
    )
    set_session_cookies(response, tokens)
    clear_signup_key(response)
    return MemberResponse(data=member_schema(user))


# --- Kakao's notice (D-7) ----------------------------------------------------------------


async def _notice_body(request: Request) -> bytes:
    """The body is read only for a caller with the admin key, and only up to the limit."""
    key = settings.kakao_admin_key.get_secret_value()
    sent = request.headers.get("authorization", "")
    if not key or not hmac.compare_digest(sent.encode(), f"KakaoAK {key}".encode()):
        raise ApiError(401, "AUTH_REQUIRED", "허용되지 않은 요청입니다.")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > NOTICE_MAX_BYTES:
            raise ApiError(413, "VALIDATION_ERROR", "요청이 너무 큽니다.")
    return bytes(body)


def process_in_background(notice_id: int) -> None:
    """After the answer: Kakao waits 3 seconds at most. What fails here stays stored for the
    daily clean-up."""
    with get_sessionmaker()() as db:
        social.process_notice(db, notice_id, utcnow())


@router.post(KAKAO_NOTICE_PATH.removeprefix("/api/v1/auth"), include_in_schema=False)
def kakao_unlinked(
    body: Annotated[bytes, Depends(_notice_body)],
    db: Db,
    tasks: BackgroundTasks,
) -> dict[str, bool]:
    form = parse_qs(body.decode("utf-8", "replace"))
    app_id, member, reason = (
        form.get(name, [""])[0] for name in ("app_id", "user_id", "referrer_type")
    )
    if not settings.kakao_app_id or app_id != settings.kakao_app_id:
        raise ApiError(403, "FORBIDDEN", "허용되지 않은 요청입니다.")
    if MEMBER_NUMBER.fullmatch(member):
        notice_id = social.store_notice(db, member, reason[:64], app_id, utcnow())
        tasks.add_task(process_in_background, notice_id)
    return {"received": True}


router.include_router(switched)
