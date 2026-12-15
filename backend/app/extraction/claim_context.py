
"""Claim-form context for evidence-aware extraction."""

import json
from datetime import date
from pathlib import Path
from uuid import UUID
from decimal import Decimal

from pydantic import BaseModel, Field, field_validator

from .fields import normalize_category
from .schemas import ExpenseCategory


class ClaimBillContext(BaseModel):
    """Declared bill identity and category."""

    bill_id: str
    bill_uuid: UUID
    category: ExpenseCategory
    source_document: str

    @field_validator("category", mode="before")
    @classmethod
    def normalize_bill_category(cls, value):
        """Normalize dataset category aliases."""

        if not isinstance(value, str):
            raise ValueError("Bill category must be a string")

        return normalize_category(value)


class ClaimContext(BaseModel):
    """Claim declarations kept separate from receipt evidence."""

    claim_id: str
    claim_uuid: UUID
    employee_uuid: UUID

    policy_version: str
    category: ExpenseCategory

    trip_purpose: str | None = None

    travel_start_date: date
    travel_end_date: date
    submission_date: date

    currency: str | None = None
    claimed_amount: Decimal | None = Field(
        default=None,
        ge=0,
    )

    bills: list[ClaimBillContext] = Field(
        min_length=1
    )

    source_file: str

    @field_validator("category", mode="before")
    @classmethod
    def normalize_claim_category(cls, value):
        """Normalize dataset category aliases."""

        if not isinstance(value, str):
            raise ValueError("Claim category must be a string")

        return normalize_category(value)


def load_claim_context(
    file_path: str | Path,
) -> ClaimContext:
    """Read claim declarations without copying receipt fields."""

    path = Path(file_path)

    payload = json.loads(
        path.read_text(encoding="utf-8-sig"),
        parse_float=Decimal,
    )

    context = ClaimContext.model_validate(
        {
            **payload,
            "source_file": path.name,
        }
    )

    if context.travel_end_date < context.travel_start_date:
        raise ValueError(
            "Claim travel end date precedes start date"
        )

    bill_ids = [
        bill.bill_id
        for bill in context.bills
    ]

    if len(bill_ids) != len(set(bill_ids)):
        raise ValueError(
            "Duplicate bill identifiers within claim form"
        )

    return context


def get_bill_context(
    claim: ClaimContext,
    bill_code: str,
) -> ClaimBillContext:
    """Find the declared bill belonging to a claim."""

    for bill in claim.bills:
        if bill.bill_id == bill_code:
            return bill

    raise ValueError(
        f"Bill {bill_code} does not belong "
        f"to claim {claim.claim_id}"
    )
