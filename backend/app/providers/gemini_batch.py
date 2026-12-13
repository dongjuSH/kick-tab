"""Gemini Batch API (google-genai SDK) for the Korean player names (chat 01, ⑥ 2026-12-12).

Half the price of standard requests; answers usually arrive within minutes, at the latest in
24 hours. Submitting is not idempotent (Codex 검토 2026-12-12): `create` is sent once and never
retried, so a timeout can leave a job we did not record — callers find their jobs again by
display name (`jobs`). Status reads may be repeated. The key is passed straight to the client
and never logged.
"""

from collections.abc import Iterator

from google import genai
from google.genai import types
from pydantic import SecretStr

TERMINAL_STATES = frozenset({
    "JOB_STATE_SUCCEEDED", "JOB_STATE_PARTIALLY_SUCCEEDED", "JOB_STATE_FAILED",
    "JOB_STATE_CANCELLED", "JOB_STATE_EXPIRED",
})
ANSWERED_STATES = frozenset({"JOB_STATE_SUCCEEDED", "JOB_STATE_PARTIALLY_SUCCEEDED"})


def state_of(job: types.BatchJob) -> str:
    state = job.state
    return getattr(state, "value", None) or str(state)


class GeminiBatches:
    def __init__(self, api_key: SecretStr) -> None:
        key = api_key.get_secret_value()
        if not key:
            raise RuntimeError("GEMINI_API_KEY is not configured")
        self._client = genai.Client(api_key=key, http_options=types.HttpOptions(
            timeout=120_000, retry_options=types.HttpRetryOptions(attempts=1),
        ))

    def create(self, model: str, requests: list[types.InlinedRequest],
               display_name: str) -> types.BatchJob:
        return self._client.batches.create(
            model=model, src=requests, config={"display_name": display_name},
        )

    def get(self, name: str) -> types.BatchJob:
        return self._client.batches.get(name=name)

    def jobs(self, prefix: str) -> Iterator[types.BatchJob]:
        """Every batch job of the project whose display name starts with `prefix`."""
        for job in self._client.batches.list():
            if (job.display_name or "").startswith(prefix):
                yield job

    def close(self) -> None:
        self._client.close()
