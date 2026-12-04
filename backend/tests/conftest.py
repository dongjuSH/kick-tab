import httpx
import pytest
from pydantic import SecretStr

from app.config import settings


@pytest.fixture(autouse=True)
def block_real_http(monkeypatch):
    """Tests must never reach external APIs (chat 01: 0 real API-Football calls)."""

    def refuse(self, request):
        raise AssertionError(f"Real HTTP request attempted: {request.url.host}")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)


@pytest.fixture(autouse=True)
def no_feedback_webhook(monkeypatch):
    """Ignore a webhook configured in the local .env; tests pass one explicitly."""
    monkeypatch.setattr(settings, "feedback_discord_webhook_url", SecretStr(""))


@pytest.fixture(autouse=True)
def no_turnstile_secret(monkeypatch):
    """Ignore a Turnstile secret in the local .env (the human check is tested explicitly)."""
    monkeypatch.setattr(settings, "turnstile_secret_key", SecretStr(""))


@pytest.fixture(autouse=True)
def no_image_assets(monkeypatch):
    """API responses look images up in an in-memory index; tests start with none kept (no
    DB read). A test that needs some patches `images.assets` itself."""
    from app.services import images

    monkeypatch.setattr(images, "assets", images.AssetIndex(dict, ttl=3600))


@pytest.fixture(autouse=True)
def memory_quota(monkeypatch):
    """Every API-Football client in tests uses an in-memory budget, never the shared
    api_quota_days table (10 SEO A). A test that checks the budget passes its own."""
    from app.providers import api_quota

    quota = api_quota.MemoryQuota()
    monkeypatch.setattr(api_quota, "_default", quota)
    return quota
