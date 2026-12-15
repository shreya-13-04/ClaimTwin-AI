"""Read-only Digital Twin FastAPI endpoints."""

from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from backend.app.api.dependencies import (
    db_unavailable_exception,
    get_readonly_twin_session,
    get_twin_simulator,
)
from backend.app.twin import (
    CandidateClaimInput,
    ClaimTwinSimulator,
    EmployeeExpenseState,
    EmployeeNotFoundError,
    ReadOnlySimulationError,
    SimulationResult,
    ensure_readonly_session,
    get_employee_expense_state,
)

router = APIRouter(tags=["Digital Twin"])


@router.post(
    "/claims/simulate",
    response_model=SimulationResult,
    status_code=status.HTTP_200_OK,
    summary="Simulate Candidate Claim (Read-Only Digital Twin)",
)
def simulate_claim(
    payload: CandidateClaimInput,
    reference_date: Optional[date] = Query(
        default=None,
        description="Optional override for policy effective date evaluation.",
    ),
    ro_db: Session = Depends(get_readonly_twin_session),
    simulator: ClaimTwinSimulator = Depends(get_twin_simulator),
) -> SimulationResult:
    """Simulate a candidate expense claim against employee state in strictly read-only mode."""
    try:
        return simulator.simulate(ro_db, payload, reference_date=reference_date)
    except EmployeeNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except ReadOnlySimulationError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
    except OperationalError as exc:
        raise db_unavailable_exception(f"Database unavailable during simulation: {exc}") from exc


@router.get(
    "/employees/{code}/expense-state",
    response_model=EmployeeExpenseState,
    status_code=status.HTTP_200_OK,
    summary="Get Employee Expense State (Read-Only)",
)
def read_employee_expense_state(
    code: str,
    policy_version: str = Query(default="v1", min_length=1, max_length=64),
    as_of_date: Optional[date] = Query(default=None),
    ro_db: Session = Depends(get_readonly_twin_session),
) -> EmployeeExpenseState:
    """Retrieve an employee's current active totals, daily/category breakdown, and policy limits."""
    try:
        with ensure_readonly_session(ro_db) as guarded_db:
            return get_employee_expense_state(
                guarded_db,
                employee_code=code,
                policy_version=policy_version,
                as_of_date=as_of_date,
            )
    except EmployeeNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except ReadOnlySimulationError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
    except OperationalError as exc:
        raise db_unavailable_exception(f"Database unavailable while loading state: {exc}") from exc
