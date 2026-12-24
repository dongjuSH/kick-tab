"""Uvicorn's access log without the query of the auth API: a provider's callback carries the
sign-in code and `state` there (docs/social-login-plan.md §5)."""

import logging

AUTH_PREFIX = "/api/v1/auth/"


class _HideAuthQuery(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # uvicorn: (client, method, path with query, http version, status)
        args = record.args
        if isinstance(args, tuple) and len(args) == 5:
            path = str(args[2])
            if path.startswith(AUTH_PREFIX) and "?" in path:
                record.args = (*args[:2], path.partition("?")[0], *args[3:])
        return True


def hide_auth_queries() -> None:
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, _HideAuthQuery) for item in access.filters):
        access.addFilter(_HideAuthQuery())
