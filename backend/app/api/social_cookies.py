"""The two cookies of a Kakao/Google sign-in (docs/social-login-plan.md §5), both HttpOnly and
sent to the auth API only.

- `kt_social_tx`: the trip to the provider (10 minutes), signed. One per browser: a second tab
  replaces it, and only the callback that carries its `state` uses it up (D-8).
- `kt_social_signup`: the key of the sign-up row (15 minutes); the table has only its hash.
"""

import hmac
from dataclasses import dataclass
from datetime import datetime, timedelta

import jwt
from fastapi import Request, Response

from app.api.auth import REFRESH_PATH
from app.config import settings
from app.providers.social_login import Provider
from app.services import auth_security as sec
from app.services.social import SIGNUP_TTL

TRANSACTION_COOKIE = "kt_social_tx"
SIGNUP_COOKIE = "kt_social_signup"
TRANSACTION_TTL = timedelta(minutes=10)


@dataclass(frozen=True)
class Transaction:
    provider: Provider
    state: str
    verifier: str
    nonce: str
    return_to: str


def _options() -> dict:
    return {
        "httponly": True,
        "samesite": "lax",
        "secure": settings.secure_cookies,
        "path": REFRESH_PATH,
    }


def set_transaction(response: Response, transaction: Transaction, now: datetime) -> None:
    claims = {
        "typ": "social_tx",
        "provider": transaction.provider,
        "state": transaction.state,
        "verifier": transaction.verifier,
        "nonce": transaction.nonce,
        "returnTo": transaction.return_to,
        "exp": int((now + TRANSACTION_TTL).timestamp()),
    }
    value = jwt.encode(claims, sec._secret(), algorithm=sec.JWT_ALGORITHM)
    response.set_cookie(
        TRANSACTION_COOKIE, value, max_age=int(TRANSACTION_TTL.total_seconds()), **_options()
    )


def matching_transaction(
    request: Request, provider: Provider, state: str | None
) -> Transaction | None:
    """The browser's transaction when this callback belongs to it, otherwise None."""
    try:
        claims = jwt.decode(
            request.cookies.get(TRANSACTION_COOKIE) or "",
            sec._secret(),
            algorithms=[sec.JWT_ALGORITHM],
            options={"require": ["exp"]},
        )
    except jwt.PyJWTError:
        return None
    if claims.get("typ") != "social_tx" or claims.get("provider") != provider:
        return None
    if not state or not hmac.compare_digest(claims["state"].encode(), state.encode()):
        return None
    return Transaction(
        provider, claims["state"], claims["verifier"], claims["nonce"], claims["returnTo"]
    )


def clear_transaction(response: Response) -> None:
    response.delete_cookie(TRANSACTION_COOKIE, **_options())


def set_signup_key(response: Response, key: str) -> None:
    response.set_cookie(SIGNUP_COOKIE, key, max_age=int(SIGNUP_TTL.total_seconds()), **_options())


def clear_signup_key(response: Response) -> None:
    response.delete_cookie(SIGNUP_COOKIE, **_options())
