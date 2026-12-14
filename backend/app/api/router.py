"""Central API router aggregating system and future domain route modules."""

from fastapi import APIRouter

from backend.app.api.system import router as system_router

api_router = APIRouter()
api_router.include_router(system_router)

# Future domain routers (e.g., claims, policies, twin, audit) will be registered
# here under versioned prefixes without modifying the application entrypoint.
