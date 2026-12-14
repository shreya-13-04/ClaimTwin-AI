"""System and operational endpoints for ClaimTwin AI."""

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field

from backend.app.config import Settings, get_settings

router = APIRouter(tags=["System"])


class RootResponse(BaseModel):
    """Response schema for the root endpoint."""

    message: str
    service: str
    version: str
    docs_url: str
    redoc_url: str


class HealthResponse(BaseModel):
    """Response schema for the health check endpoint."""

    status: Literal["healthy"]
    service: str
    environment: str
    timestamp: datetime = Field(description="UTC timestamp of the health check.")


class VersionResponse(BaseModel):
    """Response schema for application and model version metadata."""

    app_name: str
    app_version: str
    git_commit_sha: str
    model_version: str


@router.get(
    "/",
    response_model=RootResponse,
    status_code=status.HTTP_200_OK,
    summary="API Root",
)
def read_root(settings: Settings = Depends(get_settings)) -> RootResponse:
    """Return a welcome message and links to interactive API documentation."""
    return RootResponse(
        message=f"Welcome to {settings.app_name} - Intelligent Expense Compliance & Digital Twin System.",
        service=settings.app_name,
        version=settings.app_version,
        docs_url=settings.docs_url,
        redoc_url=settings.redoc_url,
    )


@router.get(
    "/health",
    response_model=HealthResponse,
    status_code=status.HTTP_200_OK,
    summary="Health Check",
)
def health_check(settings: Settings = Depends(get_settings)) -> HealthResponse:
    """Return the current operational health status of the API service."""
    return HealthResponse(
        status="healthy",
        service=settings.app_name,
        environment=settings.environment,
        timestamp=datetime.now(timezone.utc),
    )


@router.get(
    "/version",
    response_model=VersionResponse,
    status_code=status.HTTP_200_OK,
    summary="Version Metadata",
)
def read_version(settings: Settings = Depends(get_settings)) -> VersionResponse:
    """Return application version, commit SHA, and configured model version."""
    return VersionResponse(
        app_name=settings.app_name,
        app_version=settings.app_version,
        git_commit_sha=settings.git_commit_sha,
        model_version=settings.model_version,
    )
