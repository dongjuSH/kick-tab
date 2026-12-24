"""Kakao and Google as the tests see them: no request ever leaves the process."""

import json
import time
from urllib.parse import parse_qs

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import SecretStr

KID = "test-key"
PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
GOOGLE_CLIENT = "google-client"
KAKAO_KEY = "kakao-rest-key"
ADMIN_KEY = "kakao-admin-key"
APP_ID = "123456"


def configure(monkeypatch, *, enabled=True):
    from app.config import settings

    for name, value in {
        "social_login_enabled": enabled,
        "social_redirect_base": "http://localhost:3000",
        "google_client_id": GOOGLE_CLIENT,
        "google_client_secret": SecretStr("google-secret"),
        "kakao_rest_api_key": KAKAO_KEY,
        "kakao_client_secret": SecretStr("kakao-secret"),
        "kakao_admin_key": SecretStr(ADMIN_KEY),
        "kakao_app_id": APP_ID,
        "auth_jwt_secret": SecretStr("db-test-secret-" + "y" * 64),
    }.items():
        monkeypatch.setattr(settings, name, value)


class Providers:
    """Answers like the providers do; `requests` keeps everything that was sent."""

    def __init__(self, monkeypatch):
        from app.providers import social_login

        self.requests: list[tuple[str, dict[str, str], dict[str, str]]] = []
        self.google = {"sub": "g-1", "email": "someone@gmail.com", "email_verified": True}
        self.google_signer = PRIVATE_KEY
        self.google_header = {"kid": KID}
        self.nonce: str | None = None  # None = the one this sign-in asked for
        self.asked_nonce = ""
        self.kakao_member = 4001
        self.kakao_account = {
            "email": "someone@kakao.example",
            "is_email_valid": True,
            "is_email_verified": True,
        }
        self.linked: set[str] = set()
        # (status, body) for the unlink / member look-up by admin key, or an exception.
        self.unlink_answer = None
        self.lookup_answer = None
        self.token_status = 200
        social_login.google_keys.reset()
        monkeypatch.setattr(
            social_login,
            "http_client",
            lambda: httpx.Client(transport=httpx.MockTransport(self._answer)),
        )

    def sent(self, path):
        return [item for item in self.requests if item[0].endswith(path)]

    def unlinked(self):
        return [form["target_id"] for _, form, _ in self.sent("/v1/user/unlink")]

    def id_token(self):
        now = int(time.time())
        claims = {
            "iss": "https://accounts.google.com",
            "aud": GOOGLE_CLIENT,
            "iat": now,
            "exp": now + 3600,
            "nonce": self.asked_nonce if self.nonce is None else self.nonce,
        } | self.google
        claims = {key: value for key, value in claims.items() if value is not None}
        return jwt.encode(claims, self.google_signer, algorithm="RS256", headers=self.google_header)

    def _answer(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        url = f"{request.url.host}{request.url.path}"
        self.requests.append((url, form, dict(request.headers)))
        if url == "oauth2.googleapis.com/token":
            return httpx.Response(self.token_status, json={"id_token": self.id_token()})
        if url == "www.googleapis.com/oauth2/v3/certs":
            key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(PRIVATE_KEY.public_key()))
            return httpx.Response(200, json={"keys": [key | {"kid": KID, "alg": "RS256"}]})
        if url == "kauth.kakao.com/oauth/token":
            self.linked.add(str(self.kakao_member))
            return httpx.Response(self.token_status, json={"access_token": "kakao-token"})
        if url == "kapi.kakao.com/v2/user/me" and "target_id" not in form:
            return httpx.Response(
                200, json={"id": self.kakao_member, "kakao_account": self.kakao_account}
            )
        member = form.get("target_id", "")
        assert request.headers["authorization"] == f"KakaoAK {ADMIN_KEY}"
        unlink = url == "kapi.kakao.com/v1/user/unlink"
        answer = self.unlink_answer if unlink else self.lookup_answer
        if isinstance(answer, Exception):
            raise answer
        if answer is not None:
            return httpx.Response(answer[0], json=answer[1])
        if member not in self.linked:
            return httpx.Response(400, json={"code": -101, "msg": "NotRegisteredUserException"})
        if unlink:
            self.linked.discard(member)
        return httpx.Response(200, json={"id": int(member)})
