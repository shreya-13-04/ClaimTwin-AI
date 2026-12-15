"""Pydantic v2 request and response schemas for Milestone 7 API endpoints."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal, Optional
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.twin.schemas import (
    CandidateBillInput,
    DecisionLiteral,
    quantize_money,
)


class ApiBaseModel(BaseModel):
    """Shared Pydantic configuration for API schemas."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class ClaimCreateRequest(ApiBaseModel):
    """Payload to submit a new expense claim and its initial bills."""

    employee_id: Optional[uuid.UUID] = None
    employee_code: Optional[str] = Field(default=None, max_length=64)
    policy_version: str = Field(default="v1", min_length=1, max_length=64)
    trip_purpose: str = Field(default="", max_length=2000)
    travel_start_date: date
    travel_end_date: date
    submission_date: Optional[date] = None
    claimed_amount: Optional[Decimal] = Field(default=None, ge=Decimal("0.00"))
    bills: list[CandidateBillInput] = Field(default_factory=list)

    @field_validator("claimed_amount", mode="before")
    @classmethod
    def _coerce_claimed_amount(cls, value: Any) -> Optional[Decimal]:
        if value is None or value == "":
            return None
        return quantize_money(value)

    @model_validator(mode="after")
    def _validate_request(self) -> "ClaimCreateRequest":
        if self.employee_id is None and not (self.employee_code and self.employee_code.strip()):
            raise ValueError("Either employee_id or employee_code must be provided.")
        if self.travel_end_date < self.travel_start_date:
            raise ValueError("travel_end_date must be >= travel_start_date.")
        return self


class EmployeeSummaryResponse(ApiBaseModel):
    """Compact employee profile embedded in claim and review responses."""

    employee_id: uuid.UUID
    employee_code: str
    grade: str
    department: str


class BillResponse(ApiBaseModel):
    """Persisted bill record attached to a claim."""

    bill_id: uuid.UUID
    claim_id: uuid.UUID
    vendor_name: str
    vendor_normalized: str
    bill_number: str
    bill_date: date
    amount: Decimal
    category: str
    gst_number: Optional[str] = None
    raw_extraction: dict[str, Any] = Field(default_factory=dict)


class DecisionRecordResponse(ApiBaseModel):
    """Persisted decision entry with explicit automated vs. human-review source."""

    decision_id: uuid.UUID
    claim_id: uuid.UUID
    decision: str
    api_decision: DecisionLiteral
    decision_source: Literal["automated", "human_review"]
    reviewer_name: Optional[str] = None
    reason: str
    rule_ids: list[str] = Field(default_factory=list)
    confidence: Optional[Decimal] = None
    created_at: datetime


class AuditEventResponse(ApiBaseModel):
    """Immutable audit trail event for a claim."""

    event_id: uuid.UUID
    claim_id: uuid.UUID
    event_type: str
    actor: str
    event_payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class UploadedDocumentResponse(ApiBaseModel):
    """Metadata for a validated uploaded supporting bill file."""

    claim_id: uuid.UUID
    original_filename: str
    stored_filename: str
    relative_path: str
    content_type: str
    size_bytes: int
    extension: str
    audit_event_id: uuid.UUID


class ClaimDetailResponse(ApiBaseModel):
    """Full claim representation including bills, decisions, evidence, and audit trail."""

    claim_id: uuid.UUID
    employee: EmployeeSummaryResponse
    trip_purpose: str
    travel_start_date: date
    travel_end_date: date
    submitted_at: datetime
    status: str
    policy_version: str
    total_bill_amount: Decimal
    bills: list[BillResponse] = Field(default_factory=list)
    uploaded_documents: list[dict[str, Any]] = Field(default_factory=list)
    original_automated_decision: Optional[DecisionRecordResponse] = None
    latest_decision: Optional[DecisionRecordResponse] = None
    decisions: list[DecisionRecordResponse] = Field(default_factory=list)
    audit_events: list[AuditEventResponse] = Field(default_factory=list)
    incomplete_bill_notices: list[dict[str, Any]] = Field(default_factory=list)


class DashboardClaimItem(ApiBaseModel):
    """Compact claim row returned in dashboard summaries."""

    claim_id: uuid.UUID
    employee_code: str
    department: str
    trip_purpose: str
    travel_start_date: date
    travel_end_date: date
    submitted_at: datetime
    status: str
    policy_version: str
    bill_count: int
    total_amount: Decimal
    categories: list[str] = Field(default_factory=list)


class DashboardSummaryResponse(ApiBaseModel):
    """Real aggregated claim statistics for the Dashboard view."""

    total_claims: int
    status_counts: dict[str, int] = Field(default_factory=dict)
    approved_count: int
    rejected_count: int
    pending_review_count: int
    category_bill_counts: dict[str, int] = Field(default_factory=dict)
    category_amounts: dict[str, Decimal] = Field(default_factory=dict)
    total_active_amount: Decimal
    recent_claims: list[DashboardClaimItem] = Field(default_factory=list)


class ReviewQueueItem(ApiBaseModel):
    """Claim entry requiring human verification or review."""

    claim_id: uuid.UUID
    employee_code: str
    employee_grade: str
    department: str
    trip_purpose: str
    travel_start_date: date
    travel_end_date: date
    submitted_at: datetime
    status: str
    policy_version: str
    bill_count: int
    total_amount: Decimal
    original_automated_decision: Optional[DecisionRecordResponse] = None
    latest_decision: Optional[DecisionRecordResponse] = None
    pending_reasons: list[str] = Field(default_factory=list)


class ReviewQueueResponse(ApiBaseModel):
    """Paginated human-review queue response."""

    total_count: int
    items: list[ReviewQueueItem] = Field(default_factory=list)


class HumanReviewRequest(ApiBaseModel):
    """Reviewer decision or override submission requiring rationale."""

    reviewer_name: str = Field(min_length=1, max_length=128)
    decision: DecisionLiteral
    rationale: str = Field(min_length=3, max_length=2000)
    rule_ids: list[str] = Field(default_factory=list)

    @field_validator("reviewer_name", "rationale")
    @classmethod
    def _strip_non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned


class HumanReviewResponse(ApiBaseModel):
    """Outcome of a human review action preserving the original automated decision."""

    claim_id: uuid.UUID
    updated_claim_status: str
    original_automated_decision: Optional[DecisionRecordResponse] = None
    previous_decision: Optional[DecisionRecordResponse] = None
    human_review_decision: DecisionRecordResponse
    is_override: bool
    audit_event_id: uuid.UUID
    reviewer_name: str
    rationale: str


class ClaimEvaluateRequest(ApiBaseModel):
    """Optional parameters for triggering Milestone 5 compliance evaluation."""

    policy_version: Optional[str] = Field(default=None, max_length=64)


class ClaimExtractionResponse(ApiBaseModel):
    """Response returned when Milestone 4 bill extraction executes."""

    claim_id: uuid.UUID
    extraction_status: Literal["complete", "incomplete"]
    extracted_bills: list[dict[str, Any]] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    updated_claim_status: str
    audit_event_id: uuid.UUID


class ClaimEvaluationResponse(ApiBaseModel):
    """Response returned when Milestone 5 deterministic evaluation executes."""

    claim_id: uuid.UUID
    decision: DecisionLiteral
    db_status: str
    rule_ids: list[str] = Field(default_factory=list)
    reason: str
    confidence: Optional[Decimal] = None
    decision_id: uuid.UUID
    audit_event_id: uuid.UUID
