from fastapi import APIRouter, Depends

from app.api.deps import require_csrf
from app.api.routes import (
    admin,
    auth,
    feedback,
    image_credits,
    images,
    matches,
    me,
    page_status,
    results,
    reviews,
    schedule,
    sitemap,
    social,
    standings,
    teams,
    top_matches,
)
from app.schemas.common import ErrorResponse

# Every /api/v1 route documents the shared error envelope and checks CSRF on changes.
api_router = APIRouter(
    prefix="/api/v1",
    dependencies=[Depends(require_csrf)],
    responses={
        "4XX": {"model": ErrorResponse, "description": "Client error"},
        "5XX": {"model": ErrorResponse, "description": "Server error"},
    },
)
api_router.include_router(auth.router)
api_router.include_router(social.router)
api_router.include_router(me.router)
api_router.include_router(reviews.router)
api_router.include_router(admin.router)
api_router.include_router(feedback.router)
api_router.include_router(top_matches.router)
api_router.include_router(schedule.router)
api_router.include_router(results.router)
api_router.include_router(standings.router)
api_router.include_router(teams.router)
api_router.include_router(images.router)
api_router.include_router(image_credits.router)
api_router.include_router(page_status.router)
api_router.include_router(sitemap.router)
# After schedule: /fixtures/next and /fixtures/team must not be read as a match id.
api_router.include_router(matches.router)
