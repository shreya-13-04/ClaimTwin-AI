"""Central API router aggregating system and domain route modules."""

from fastapi import APIRouter

from backend.app.api.claims import router as claims_router
from backend.app.api.review import router as review_router
from backend.app.api.system import router as system_router
from backend.app.api.twin import router as twin_router
from backend.app.config import get_settings

api_router = APIRouter()
api_router.include_router(system_router)

# Register static Twin routes (/claims/simulate) BEFORE dynamic /claims/{claim_id}.
domain_router = APIRouter()
domain_router.include_router(twin_router)
domain_router.include_router(claims_router)
domain_router.include_router(review_router)

canonical_prefix = get_settings().api_v1_prefix.rstrip("/") or "/api/v1"
api_router.include_router(domain_router, prefix=canonical_prefix)
if canonical_prefix != "/api":
    api_router.include_router(domain_router, prefix="/api", include_in_schema=False)
