"""Centralized application configuration loaded from environment variables."""

from functools import lru_cache
from typing import Optional

from dotenv import load_dotenv
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# Load .env into process environment without overriding already-set OS variables.
load_dotenv(override=False)


class Settings(BaseSettings):
    """Application settings sourced from environment variables and optional .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "ClaimTwin AI"
    app_description: str = (
        "Intelligent Expense Compliance & Digital Twin System for auditable, "
        "policy-driven expense claim verification."
    )
    app_version: str = "0.1.0"
    environment: str = "development"
    debug: bool = False

    git_commit_sha: str = "unknown"
    model_version: str = "unconfigured"

    docs_url: str = "/docs"
    redoc_url: str = "/redoc"
    openapi_url: str = "/openapi.json"
    api_v1_prefix: str = "/api/v1"

    # Optional external service configuration (must be provided via environment).
    database_url: Optional[SecretStr] = None
    llm_api_key: Optional[SecretStr] = None


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()
