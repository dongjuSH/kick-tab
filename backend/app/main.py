from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.api.auth import ACCESS_COOKIE, REFRESH_COOKIE, REFRESH_PATH
from app.api.errors import register_exception_handlers
from app.api.router import api_router
from app.config import settings
from app.core.access_log import hide_auth_queries
from app.sync.scheduler import start_scheduler


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    scheduler = start_scheduler()
    try:
        yield
    finally:
        if scheduler is not None:
            scheduler.shutdown(wait=False)


hide_auth_queries()
app = FastAPI(title="KickTab API", version="0.1.0", lifespan=lifespan)

# Error handling first so CORS (added after) wraps even the unhandled-error response.
register_exception_handlers(app)


@app.middleware("http")
async def keep_member_answers_private(request: Request, call_next):
    """What a signed-in browser gets may hold its own hidden review or the operator's list:
    no cache keeps it. Nor any answer about signing in."""
    response = await call_next(request)
    if request.url.path.startswith(f"{REFRESH_PATH}/"):
        response.headers["Cache-Control"] = "private, no-store"
    if ACCESS_COOKIE in request.cookies or REFRESH_COOKIE in request.cookies:
        response.headers.setdefault("Cache-Control", "private, no-store")
    return response


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(api_router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
