"""Pydantic v2 schemas for the ClaimTwin read-only Digital Twin simulator."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Literal, Optional
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CENT = Decimal("0.01")

DecisionLiteral = Literal["approve", "reject", "needs_more_info"]
DbDecisionLiteral = Literal["approved", "rejected", "needs_more_info"]
RuleStatusLiteral = Literal["passed", "violated", "needs_verification", "info"]
DuplicateSeverityLiteral = Literal["exact", "near_duplicate"]
DuplicateSourceLiteral = Literal["active_bills", "candidate_submission", "claim_history"]


def quantize_money(value: Decimal | int | str) -> Decimal:
    """Quantize a monetary value to 2 decimal places using ROUND_HALF_UP."""
    dec = value if isinstance(value, Decimal) else Decimal(str(value))
    return dec.quantize(CENT, rounding=ROUND_HALF_UP)


class TwinBaseModel(BaseModel):
    """Shared Pydantic configuration for Digital Twin schemas."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        populate_by_name=True,
    )


class CandidateBillInput(TwinBaseModel):
    """Single candidate receipt/bill submitted for read-only simulation."""

    bill_code: Optional[str] = Field(
        default=None,
        description="Optional client or synthetic bill identifier (e.g., DEV-BILL-0001).",
    )
    vendor_name: Optional[str] = Field(default=None, max_length=255)
    vendor_normalized: Optional[str] = Field(default=None, max_length=255)
    bill_number: Optional[str] = Field(default=None, max_length=128)
    bill_date: Optional[date] = None
    bill_date_raw: Optional[str] = None
    amount: Optional[Decimal] = Field(default=None, ge=Decimal("0.00"))
    category: str = Field(min_length=1, max_length=64)
    gst_number: Optional[str] = Field(default=None, max_length=32)
    gst_itemized: Optional[bool] = None
    supporting_info: dict[str, Any] = Field(default_factory=dict)
    extraction_status: Optional[Literal["complete", "incomplete"]] = None
    missing_fields: list[str] = Field(default_factory=list)

    @field_validator("amount", mode="before")
    @classmethod
    def _coerce_amount(cls, value: Any) -> Optional[Decimal]:
        if value is None or value == "":
            return None
        return quantize_money(value)


class CandidateClaimInput(TwinBaseModel):
    """Candidate expense claim payload simulated against an employee's Digital Twin state."""

    employee_id: Optional[uuid.UUID] = None
    employee_code: Optional[str] = Field(default=None, max_length=64)
    policy_version: str = Field(default="v1", min_length=1, max_length=64)
    trip_purpose: Optional[str] = None
    travel_start_date: date
    travel_end_date: date
    submission_date: Optional[date] = None
    claimed_amount: Optional[Decimal] = Field(default=None, ge=Decimal("0.00"))
    category: Optional[str] = Field(default=None, max_length=64)
    currency: Optional[str] = Field(default=None, max_length=16)
    bills: list[CandidateBillInput] = Field(min_length=1)

    @field_validator("claimed_amount", mode="before")
    @classmethod
    def _coerce_claimed_amount(cls, value: Any) -> Optional[Decimal]:
        if value is None or value == "":
            return None
        return quantize_money(value)

    @model_validator(mode="after")
    def _validate_identifiers_and_dates(self) -> "CandidateClaimInput":
        if self.employee_id is None and not (self.employee_code and self.employee_code.strip()):
            raise ValueError("Either employee_id or employee_code must be provided.")
        if self.travel_end_date < self.travel_start_date:
            raise ValueError("travel_end_date must be greater than or equal to travel_start_date.")
        return self


class CategorySummary(TwinBaseModel):
    """Aggregated bill count and total amount for one normalized expense category."""

    category: str
    bill_count: int = Field(ge=0)
    total_amount: Decimal


class DailyExpenseSummary(TwinBaseModel):
    """Date-wise expenditure breakdown for an employee."""

    expense_date: date
    bill_count: int = Field(ge=0)
    total_amount: Decimal
    by_category: dict[str, Decimal] = Field(default_factory=dict)


class HistoricalBaselineSummary(TwinBaseModel):
    """Historical claim_history summary kept strictly separate from active claim limits."""

    record_count: int = Field(ge=0)
    total_amount: Decimal
    category_totals: dict[str, CategorySummary] = Field(default_factory=dict)
    date_range_start: Optional[date] = None
    date_range_end: Optional[date] = None


class PolicyLimitSummary(TwinBaseModel):
    """Applicable policy thresholds resolved dynamically from versioned policy_rules."""

    policy_version: str
    reference_date: date
    active_rule_numbers: list[str] = Field(default_factory=list)
    meal_daily_cap_inr: Optional[Decimal] = None
    meal_exclude_claim_statuses: list[str] = Field(default_factory=lambda: ["rejected"])
    hotel_nightly_cap_without_approval_inr: Optional[Decimal] = None
    cab_eligible_after_hour: Optional[int] = None
    cab_eligible_before_hour: Optional[int] = None
    cab_allow_airport_travel: Optional[bool] = None
    train_require_trip_purpose: Optional[bool] = None
    train_require_date_within_trip_window: Optional[bool] = None
    duplicate_fingerprint_fields: list[str] = Field(
        default_factory=lambda: ["vendor_normalized", "bill_number", "bill_date", "amount"]
    )
    rules_by_number: dict[str, dict[str, Any]] = Field(default_factory=dict)


class EmployeeExpenseState(TwinBaseModel):
    """Employee Digital Twin expense state separating active claims from historical baseline."""

    employee_id: uuid.UUID
    employee_code: str
    grade: str
    department: str
    policy_version: str
    as_of_date: date
    active_claim_count: int = Field(ge=0)
    active_bill_count: int = Field(ge=0)
    rejected_claim_count: int = Field(ge=0)
    claim_status_counts: dict[str, int] = Field(default_factory=dict)
    total_active_amount: Decimal
    category_totals: dict[str, CategorySummary] = Field(default_factory=dict)
    daily_totals: list[DailyExpenseSummary] = Field(default_factory=list)
    historical_baseline: HistoricalBaselineSummary
    policy_limits: PolicyLimitSummary


class ExpenseDelta(TwinBaseModel):
    """Monetary and count delta introduced by the candidate claim."""

    total_amount_delta: Decimal
    bill_count_delta: int = Field(ge=0)
    by_category: dict[str, Decimal] = Field(default_factory=dict)
    by_date: dict[str, Decimal] = Field(default_factory=dict)


class DailyMealAllowance(TwinBaseModel):
    """Remaining meal allowance and overage for a specific calendar bill_date."""

    bill_date: date
    daily_cap: Optional[Decimal] = None
    current_amount: Decimal
    candidate_amount: Decimal
    projected_amount: Decimal
    remaining_allowance: Optional[Decimal] = None
    overage: Decimal = Decimal("0.00")
    within_limit: Optional[bool] = None


class HotelNightlyCheck(TwinBaseModel):
    """Nightly cap evaluation for a candidate hotel bill."""

    bill_reference: str
    nightly_rate: Optional[Decimal] = None
    cap_without_approval: Optional[Decimal] = None
    remaining_without_approval: Optional[Decimal] = None
    overage: Decimal = Decimal("0.00")
    has_prior_approval_ref: bool = False
    prior_approval_status: Optional[str] = None


class RemainingAllowance(TwinBaseModel):
    """Remaining allowance and overage across applicable policy caps."""

    daily_meals: list[DailyMealAllowance] = Field(default_factory=list)
    hotel_stays: list[HotelNightlyCheck] = Field(default_factory=list)
    total_overage: Decimal = Decimal("0.00")


class DuplicateWarning(TwinBaseModel):
    """Duplicate or near-duplicate bill anomaly detected during read-only lookup."""

    severity: DuplicateSeverityLiteral
    source: DuplicateSourceLiteral
    rule_id: str = "GEN-01"
    bill_reference: str
    matched_reference: Optional[str] = None
    vendor_normalized: Optional[str] = None
    bill_number: Optional[str] = None
    bill_date: Optional[date] = None
    amount: Optional[Decimal] = None
    message: str


class EvidenceWarning(TwinBaseModel):
    """Missing, incomplete, or ambiguous bill/claim evidence warning."""

    rule_id: str
    bill_reference: Optional[str] = None
    missing_fields: list[str] = Field(default_factory=list)
    issue_type: Literal["missing_evidence", "ambiguous_evidence", "claim_bill_mismatch", "policy_missing"]
    message: str


class TriggeredRule(TwinBaseModel):
    """Policy rule outcome observed during simulation."""

    rule_number: str
    category: str
    status: RuleStatusLiteral
    message: str


class SimulationResult(TwinBaseModel):
    """Complete read-only Digital Twin simulation output."""

    employee_id: uuid.UUID
    employee_code: str
    policy_version: str
    reference_date: date
    current_state: EmployeeExpenseState
    projected_state: EmployeeExpenseState
    expense_delta: ExpenseDelta
    remaining_allowance: RemainingAllowance
    overage: Decimal
    triggered_rules: list[TriggeredRule] = Field(default_factory=list)
    duplicate_warnings: list[DuplicateWarning] = Field(default_factory=list)
    evidence_warnings: list[EvidenceWarning] = Field(default_factory=list)
    projected_decision: DecisionLiteral
    projected_db_status: DbDecisionLiteral
    rationale: str
    evaluation_source: Literal["milestone5_engine", "twin_preview_fallback"]
    is_authoritative_decision: bool
    requires_authoritative_engine: bool
    evaluation_disclaimer: str
