"""Kakao and Google sign-in requests (chat 02, docs/social-login-plan.md).

Only the provider's member number and email address leave this module; provider tokens live
in local variables while one request runs and are never stored or logged. Secrets go in
request bodies and headers, never in a URL (httpx logs URLs).

PKCE: Google and Kakao both get an S256 challenge. Kakao's documents do not mention PKCE, but
its token request refused a wrong verifier (KOE313, checked 2026-12-20).
"""

import base64
import hashlib
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlencode

import httpx
import jwt

from app.config import settings

logger = logging.getLogger(__name__)

Provider = Literal["kakao", "google"]

GOOGLE_AUTHORIZE = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
GOOGLE_KEYS = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")
KAKAO_AUTHORIZE = "https://kauth.kakao.com/oauth/authorize"
KAKAO_TOKEN = "https://kauth.kakao.com/oauth/token"
KAKAO_USER = "https://kapi.kakao.com/v2/user/me"
KAKAO_UNLINK = "https://kapi.kakao.com/v1/user/unlink"
KAKAO_NOT_REGISTERED = -101

TIMEOUT_SECONDS = 5.0
KEYS_TTL_SECONDS = 60 * 60
CLOCK_SKEW_SECONDS = 30


class SocialProviderError(Exception):
    """The provider refused, did not answer in time, or answered something unusable."""


@dataclass(frozen=True)
class SocialProfile:
    provider: Provider
    provider_user_id: str
    # None = the provider gave no address we may use.
    email: str | None
    # False = KickTab must confirm the address with its own code.
    email_trusted: bool


def http_client() -> httpx.Client:
    """One short-lived client per exchange (tests replace this with a mock transport)."""
    return httpx.Client(timeout=TIMEOUT_SECONDS, follow_redirects=False)


def _send(client: httpx.Client, method: str, url: str, **kwargs: Any) -> httpx.Response:
    try:
        return client.request(method, url, **kwargs)
    except httpx.HTTPError as exc:
        logger.warning("Social sign-in request failed: %s", type(exc).__name__)
        raise SocialProviderError("no answer") from None


def _json(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise SocialProviderError("unreadable answer")
    return body


def _ok(response: httpx.Response, what: str) -> dict[str, Any]:
    if response.status_code != 200:
        logger.warning("Social sign-in %s failed: HTTP %s", what, response.status_code)
        raise SocialProviderError(what)
    return _json(response)


# --- sign-in -----------------------------------------------------------------------------


def callback_url(provider: Provider) -> str:
    """Fixed by configuration, never built from the request's Host."""
    base = settings.social_redirect_base.rstrip("/")
    return f"{base}/api/v1/auth/{provider}/callback"


def _client_id(provider: Provider) -> str:
    return settings.google_client_id if provider == "google" else settings.kakao_rest_api_key


def _client_secret(provider: Provider) -> str:
    secret = settings.google_client_secret if provider == "google" else settings.kakao_client_secret
    return secret.get_secret_value()


def configured(provider: Provider) -> bool:
    return bool(_client_id(provider) and _client_secret(provider))


def authorize_url(provider: Provider, state: str, verifier: str, nonce: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    query = {
        "client_id": _client_id(provider),
        "redirect_uri": callback_url(provider),
        "response_type": "code",
        "state": state,
        "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
        "code_challenge_method": "S256",
    }
    if provider == "google":
        # Kakao asks for what its console lists (the email address); no scope is sent there.
        # The account chooser always shows: a browser signed in to Google would otherwise come
        # straight back, with no chance to pick another account (2026-12-30 user decision).
        query |= {"scope": "openid email", "nonce": nonce, "prompt": "select_account"}
        return f"{GOOGLE_AUTHORIZE}?{urlencode(query)}"
    return f"{KAKAO_AUTHORIZE}?{urlencode(query)}"


def fetch_profile(provider: Provider, code: str, verifier: str, nonce: str) -> SocialProfile:
    """Exchange the code once and read who signed in."""
    with http_client() as client:
        answer = _ok(
            _send(
                client,
                "POST",
                GOOGLE_TOKEN if provider == "google" else KAKAO_TOKEN,
                data={
                    "grant_type": "authorization_code",
                    "client_id": _client_id(provider),
                    "client_secret": _client_secret(provider),
                    "redirect_uri": callback_url(provider),
                    "code": code,
                    "code_verifier": verifier,
                },
            ),
            f"{provider} token exchange",
        )
        if provider == "google":
            return _google_profile(client, answer.get("id_token"), nonce)
        return _kakao_profile(client, answer.get("access_token"))


class _GoogleKeys:
    """Google's public signing keys, read again after an hour or for a key not seen yet."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._keys: dict[str, jwt.PyJWK] = {}
        self._read_at = float("-inf")

    def reset(self) -> None:
        with self._lock:
            self._keys, self._read_at = {}, float("-inf")

    def get(self, client: httpx.Client, kid: str) -> jwt.PyJWK:
        with self._lock:
            fresh = time.monotonic() - self._read_at < KEYS_TTL_SECONDS
            if not fresh or kid not in self._keys:
                body = _ok(_send(client, "GET", GOOGLE_KEYS), "google keys")
                try:
                    keys = jwt.PyJWKSet.from_dict(body).keys
                except jwt.PyJWTError:
                    raise SocialProviderError("google keys") from None
                self._keys = {key.key_id: key for key in keys if key.key_id}
                self._read_at = time.monotonic()
            if kid not in self._keys:
                raise SocialProviderError("unknown google key")
            return self._keys[kid]


google_keys = _GoogleKeys()


def _google_profile(client: httpx.Client, id_token: Any, nonce: str) -> SocialProfile:
    if not isinstance(id_token, str):
        raise SocialProviderError("no id token")
    client_id = settings.google_client_id
    try:
        kid = jwt.get_unverified_header(id_token).get("kid")
        if not isinstance(kid, str):
            raise SocialProviderError("id token key")
        claims = jwt.decode(
            id_token,
            google_keys.get(client, kid).key,
            algorithms=["RS256"],
            audience=client_id,
            issuer=list(GOOGLE_ISSUERS),
            leeway=CLOCK_SKEW_SECONDS,
            options={"require": ["iss", "aud", "exp", "iat", "sub"]},
        )
    except jwt.PyJWTError as exc:
        logger.warning("Google id token refused: %s", type(exc).__name__)
        raise SocialProviderError("id token") from None
    # Only us: not one of several audiences, not a token another client asked for.
    if claims["aud"] != client_id or claims.get("azp", client_id) != client_id:
        raise SocialProviderError("id token audience")
    if claims.get("nonce") != nonce:
        raise SocialProviderError("id token nonce")
    subject = claims["sub"]
    if not isinstance(subject, str) or not subject:
        raise SocialProviderError("id token subject")
    email = claims.get("email")
    if not isinstance(email, str) or not email.strip():
        return SocialProfile("google", subject, None, False)
    email = email.strip().lower()
    # Google speaks for the address only when it runs the mailbox: Gmail or a Workspace domain.
    trusted = claims.get("email_verified") is True and (
        email.endswith("@gmail.com") or bool(claims.get("hd"))
    )
    return SocialProfile("google", subject, email, trusted)


def _kakao_id(body: dict[str, Any]) -> str:
    member = body.get("id")
    if isinstance(member, bool) or not isinstance(member, int) or member <= 0:
        raise SocialProviderError("kakao member number")
    return str(member)


def _kakao_profile(client: httpx.Client, access_token: Any) -> SocialProfile:
    if not isinstance(access_token, str) or not access_token:
        raise SocialProviderError("no access token")
    body = _ok(
        _send(
            client,
            "POST",
            KAKAO_USER,
            headers={"Authorization": f"Bearer {access_token}"},
            data={"property_keys": '["kakao_account.email"]'},
        ),
        "kakao member",
    )
    member = _kakao_id(body)
    account = body.get("kakao_account")
    account = account if isinstance(account, dict) else {}
    email = account.get("email")
    usable = (
        isinstance(email, str)
        and bool(email.strip())
        and account.get("is_email_valid") is True
        and account.get("is_email_verified") is True
    )
    return SocialProfile("kakao", member, email.strip().lower() if usable else None, usable)


# --- Kakao, as the app itself (admin key) --------------------------------------------------


def _kakao_admin(url: str, member: str) -> dict[str, Any] | None:
    """The answer for this member, or None when Kakao says it is not linked to our app
    (HTTP 400 with code -101). Everything else is an error: nothing may be concluded."""
    key = settings.kakao_admin_key.get_secret_value()
    if not key:
        logger.error("Kakao admin key is not configured")
        raise SocialProviderError("no admin key")
    data = {"target_id_type": "user_id", "target_id": member}
    if url == KAKAO_USER:
        data["property_keys"] = '["kakao_account.email"]'
    with http_client() as client:
        response = _send(
            client, "POST", url, headers={"Authorization": f"KakaoAK {key}"}, data=data
        )
    if response.status_code == 400 and _json(response).get("code") == KAKAO_NOT_REGISTERED:
        return None
    body = _ok(response, "kakao admin request")
    if _kakao_id(body) != member:
        raise SocialProviderError("another member")
    return body


def kakao_unlink(member: str) -> None:
    """End the link. Returns normally when it is ended, also when there was none."""
    _kakao_admin(KAKAO_UNLINK, member)


def kakao_linked(member: str) -> bool:
    """Whether the member is linked to our app right now."""
    return _kakao_admin(KAKAO_USER, member) is not None
