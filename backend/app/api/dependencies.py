"""FastAPI dependencies and Milestone 4/5 integration interfaces.

Teammate Integration Instructions
---------------------------------
1. Milestone 4 (Document Extraction):
   Implement `BillExtractorProtocol` (see `extract(...)` signature below) and
   register it by returning an instance from `get_bill_extractor()` (or overriding
   `get_bill_extractor` in FastAPI `app.dependency_overrides` / settings wiring).

2. Milestone 5 (Deterministic Decision Engine):
   - For claim persistence (`POST /api/v1/claims/{id}/evaluate`), implement
     `ClaimDecisionEngineProtocol` and return it from `get_claim_decision_engine()`.
   - For read-only Digital Twin simulations (`POST /api/v1/claims/simulate`),
     implement `backend.app.twin.ComplianceEvaluatorProtocol` and return it from
     `get_twin_compliance_evaluator()`.
"""

from __future__ import annotations

from collections.abc import Generator
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, Optional, Protocol, runtime_checkable
import uuid

from fastapi import Depends, HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from backend.app.database import get_session_factory
from backend.app.twin import (
    ClaimTwinSimulator,
    ComplianceEvaluatorProtocol,
    EmployeeExpenseState,
    open_readonly_session,
)
from backend.app.twin.schemas import DecisionLiteral


@dataclass(frozen=True)
class ExtractedBillRecord:
    """Structured extraction output returned by a Milestone 4 extractor adapter."""

    vendor_name: Optional[str] = None
    vendor_normalized: Optional[str] = None
    bill_number: Optional[str] = None
    bill_date: Optional[date] = None
    amount: Optional[Decimal] = None
    category: str = "meals"
    gst_number: Optional[str] = None
    missing_fields: list[str] = field(default_factory=list)
    raw_extraction: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ExtractedClaimResult:
    """Aggregate extraction result for a claim document."""

    extraction_status: Literal["complete", "incomplete"]
    bills: list[ExtractedBillRecord] = field(default_factory=list)
    missing_fields: list[str] = field(default_factory=list)


@runtime_checkable
class BillExtractorProtocol(Protocol):
    """Integration port for Milestone 4 document OCR/extraction service."""

    def extract(
        self,
        *,
        claim_id: uuid.UUID,
        documents: list[dict[str, Any]],
    ) -> ExtractedClaimResult:
        """Extract structured bill fields from stored/uploaded evidence without fabricating."""
        ...


@dataclass(frozen=True)
class ClaimEvaluationResult:
    """Deterministic compliance evaluation output returned by Milestone 5."""

    decision: DecisionLiteral
    reason: str
    rule_ids: list[str]
    confidence: Optional[Decimal] = None


@runtime_checkable
class ClaimDecisionEngineProtocol(Protocol):
    """Integration port for Milestone 5 deterministic compliance decision engine."""

    def evaluate_claim(
        self,
        *,
        claim_id: uuid.UUID,
        employee_id: uuid.UUID,
        employee_code: str,
        policy_version: str,
        trip_purpose: str,
        travel_start_date: date,
        travel_end_date: date,
        bills: list[dict[str, Any]],
        policy_limits: dict[str, Any],
        current_state: EmployeeExpenseState,
    ) -> ClaimEvaluationResult:
        """Evaluate an existing claim deterministically without mutating the database."""
        ...


def db_unavailable_exception(detail: str = "Database is unavailable or not configured.") -> HTTPException:
    """Build a consistent HTTP 503 exception when PostgreSQL cannot be reached."""
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail={
            "detail": detail,
            "dependency": "postgresql",
            "available": False,
        },
    )


def get_api_db() -> Generator[Session, None, None]:
    """Yield a writable SQLAlchemy session, returning HTTP 503 if DB is unavailable."""
    try:
        session_factory = get_session_factory()
        db = session_factory()
        db.execute(text("SELECT 1"))
    except (RuntimeError, OperationalError, SQLAlchemyError) as exc:
        raise db_unavailable_exception(f"Database connection unavailable: {exc}") from exc

    try:
        yield db
    except OperationalError as exc:
        db.rollback()
        raise db_unavailable_exception(f"Database operation failed: {exc}") from exc
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def get_readonly_twin_session() -> Generator[Session, None, None]:
    """Yield a dedicated clean read-only session for Digital Twin queries."""
    try:
        with open_readonly_session() as ro_db:
            ro_db.execute(text("SELECT 1"))
            yield ro_db
    except (RuntimeError, OperationalError, SQLAlchemyError) as exc:
        raise db_unavailable_exception(f"Database connection unavailable: {exc}") from exc


def get_bill_extractor() -> Optional[BillExtractorProtocol]:
    """Return the Milestone 4 bill extractor implementation, or None if unavailable."""
    from backend.app.api.integration import Milestone4Extractor

    return Milestone4Extractor()


def get_claim_decision_engine() -> Optional[ClaimDecisionEngineProtocol]:
    """Return the Milestone 5 deterministic decision engine, or None if unavailable."""
    from backend.app.api.integration import Milestone5Engine

    return Milestone5Engine()


def get_twin_compliance_evaluator() -> Optional[ComplianceEvaluatorProtocol]:
    """Provide the deterministic M5 evaluator for Twin simulations."""

    from backend.app.twin.milestone5_adapter import (
        Milestone5TwinEvaluator,
    )

    return Milestone5TwinEvaluator()


def get_twin_simulator(
    evaluator: Optional[ComplianceEvaluatorProtocol] = Depends(get_twin_compliance_evaluator),
) -> ClaimTwinSimulator:
    """Provide a ClaimTwinSimulator configured with the active evaluator (or preview fallback)."""
    return ClaimTwinSimulator(evaluator=evaluator)
