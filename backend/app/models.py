"""SQLAlchemy 2.x declarative ORM models for ClaimTwin AI."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Optional
import uuid

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.database import Base, DUPLICATE_BILL_CONSTRAINT_NAME


class Employee(Base):
    """Employee master record storing grade and department used for policy limits."""

    __tablename__ = "employees"

    employee_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    employee_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    grade: Mapped[str] = mapped_column(String(32), nullable=False)
    department: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    claims: Mapped[list["Claim"]] = relationship(
        back_populates="employee",
        cascade="save-update, merge",
    )
    history_records: Mapped[list["ClaimHistory"]] = relationship(
        back_populates="employee",
        cascade="save-update, merge",
    )


class Claim(Base):
    """Expense reimbursement claim submitted by an employee under a policy version."""

    __tablename__ = "claims"
    __table_args__ = (
        CheckConstraint(
            "travel_end_date >= travel_start_date",
            name="ck_claims_travel_dates",
        ),
        CheckConstraint(
            "status IN ('draft', 'submitted', 'under_review', 'approved', 'rejected', 'needs_more_info')",
            name="ck_claims_valid_status",
        ),
        Index("idx_claims_employee_submitted_at", "employee_id", "submitted_at"),
        Index(
            "idx_claims_employee_travel_dates",
            "employee_id",
            "travel_start_date",
            "travel_end_date",
        ),
        Index("idx_claims_status", "status"),
    )

    claim_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    employee_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("employees.employee_id", ondelete="RESTRICT"),
        nullable=False,
    )
    trip_purpose: Mapped[str] = mapped_column(Text, nullable=False)
    travel_start_date: Mapped[date] = mapped_column(Date, nullable=False)
    travel_end_date: Mapped[date] = mapped_column(Date, nullable=False)
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="submitted",
        server_default=text("'submitted'"),
    )
    policy_version: Mapped[str] = mapped_column(String(64), nullable=False)

    employee: Mapped["Employee"] = relationship(back_populates="claims")
    bills: Mapped[list["Bill"]] = relationship(
        back_populates="claim",
        cascade="all, delete-orphan",
    )
    decisions: Mapped[list["Decision"]] = relationship(
        back_populates="claim",
        cascade="all, delete-orphan",
    )
    audit_events: Mapped[list["AuditEvent"]] = relationship(
        back_populates="claim",
        cascade="all, delete-orphan",
    )


class Bill(Base):
    """Individual expense receipt/invoice attached to a claim."""

    __tablename__ = "bills"
    __table_args__ = (
        UniqueConstraint(
            "vendor_normalized",
            "bill_number",
            "bill_date",
            "amount",
            name=DUPLICATE_BILL_CONSTRAINT_NAME,
        ),
        CheckConstraint("amount >= 0", name="ck_bills_non_negative_amount"),
        Index("idx_bills_vendor_bill_number", "vendor_normalized", "bill_number"),
        Index("idx_bills_claim_id", "claim_id"),
        Index("idx_bills_category_bill_date", "category", "bill_date"),
    )

    bill_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    claim_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("claims.claim_id", ondelete="CASCADE"),
        nullable=False,
    )
    vendor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    vendor_normalized: Mapped[str] = mapped_column(String(255), nullable=False)
    bill_number: Mapped[str] = mapped_column(String(128), nullable=False)
    bill_date: Mapped[date] = mapped_column(Date, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    gst_number: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    raw_extraction: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )

    claim: Mapped["Claim"] = relationship(back_populates="bills")


class PolicyRule(Base):
    """Versioned reimbursement policy clause with structured deterministic conditions."""

    __tablename__ = "policy_rules"
    __table_args__ = (
        UniqueConstraint(
            "policy_version",
            "rule_number",
            name="uq_policy_rules_version_number",
        ),
        CheckConstraint(
            "effective_to IS NULL OR effective_to >= effective_from",
            name="ck_policy_rules_effective_dates",
        ),
        Index("idx_policy_rules_version_category", "policy_version", "category"),
        Index(
            "idx_policy_rules_effective_dates",
            "policy_version",
            "effective_from",
            "effective_to",
        ),
    )

    rule_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    policy_version: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_number: Mapped[str] = mapped_column(String(64), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    rule_text: Mapped[str] = mapped_column(Text, nullable=False)
    structured_conditions: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[Optional[date]] = mapped_column(Date, nullable=True)


class Decision(Base):
    """Auditable compliance decision linked to a claim and evaluated policy rules."""

    __tablename__ = "decisions"
    __table_args__ = (
        CheckConstraint(
            "decision IN ('approved', 'rejected', 'needs_more_info')",
            name="ck_decisions_valid_decision",
        ),
        CheckConstraint(
            "jsonb_typeof(rule_ids) = 'array'",
            name="ck_decisions_rule_ids_array",
        ),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="ck_decisions_confidence_range",
        ),
        Index("idx_decisions_claim_created_at", "claim_id", "created_at"),
    )

    decision_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    claim_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("claims.claim_id", ondelete="CASCADE"),
        nullable=False,
    )
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    rule_ids: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    confidence: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 4), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    claim: Mapped["Claim"] = relationship(back_populates="decisions")


class AuditEvent(Base):
    """Immutable audit log entry capturing claim lifecycle and compliance events."""

    __tablename__ = "audit_events"
    __table_args__ = (
        Index("idx_audit_events_claim_created_at", "claim_id", "created_at"),
        Index("idx_audit_events_event_type", "event_type"),
    )

    event_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    claim_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("claims.claim_id", ondelete="CASCADE"),
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    event_payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    claim: Mapped["Claim"] = relationship(back_populates="audit_events")


class ClaimHistory(Base):
    """Historical expense ledger used for digital-twin baselines and analytical workloads."""

    __tablename__ = "claim_history"
    __table_args__ = (
        CheckConstraint("amount >= 0", name="ck_claim_history_non_negative_amount"),
        Index("idx_claim_history_employee_date", "employee_id", "expense_date"),
        Index(
            "idx_claim_history_bill_lookup",
            "vendor_normalized",
            "bill_number",
            "expense_date",
            "amount",
        ),
        Index("idx_claim_history_category_date", "category", "expense_date"),
    )

    history_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    employee_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("employees.employee_id", ondelete="RESTRICT"),
        nullable=False,
    )
    expense_date: Mapped[date] = mapped_column(Date, nullable=False)
    vendor: Mapped[str] = mapped_column(String(255), nullable=False)
    vendor_normalized: Mapped[str] = mapped_column(String(255), nullable=False)
    bill_number: Mapped[str] = mapped_column(String(128), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    source_claim_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("claims.claim_id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    employee: Mapped["Employee"] = relationship(back_populates="history_records")

