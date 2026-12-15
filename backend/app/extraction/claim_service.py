
"""Claim-aware extraction and evidence reconciliation."""

from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from .claim_context import (
    ClaimContext,
    ClaimBillContext,
    load_claim_context,
)

from .fields import validate_category_evidence

from .schemas import (
    ExpenseCategory,
    ExtractionResult,
    ExtractedField,
)

from .service import extract_bill


class ClaimAwareBillResult(BaseModel):
    """Receipt evidence reconciled with claim declarations."""

    bill_context: ClaimBillContext
    extraction: ExtractionResult

    effective_category: ExpenseCategory | None = None

    category_source: Literal[
        "receipt",
        "claim_form",
        "unresolved",
    ] = "unresolved"

    category_source_file: str | None = None

    missing_fields: list[str] = Field(
        default_factory=list
    )

    ambiguities: list[str] = Field(
        default_factory=list
    )

    @property
    def needs_more_info(self) -> bool:
        return bool(
            self.missing_fields
            or self.ambiguities
        )


class ClaimExtractionResult(BaseModel):
    """Combined extraction result for an entire claim."""

    claim_context: ClaimContext

    bills: list[ClaimAwareBillResult]

    extracted_total: Decimal | None = None

    missing_fields: list[str] = Field(
        default_factory=list
    )

    ambiguities: list[str] = Field(
        default_factory=list
    )

    extraction_version: str = "claim-extractor-v2"

    @property
    def needs_more_info(self) -> bool:
        return bool(
            self.missing_fields
            or self.ambiguities
            or any(
                bill.needs_more_info
                for bill in self.bills
            )
        )


def reconcile_bill(
    claim: ClaimContext,
    bill_context: ClaimBillContext,
    extraction: ExtractionResult,
) -> ClaimAwareBillResult:
    """Reconcile categories without altering receipt evidence."""

    if extraction.claim_code != claim.claim_id:
        raise ValueError("Extraction claim identity mismatch")

    if extraction.bill_code != bill_context.bill_id:
        raise ValueError("Extraction bill identity mismatch")

    missing_fields = list(extraction.missing_fields)
    ambiguities = list(extraction.ambiguities)

    receipt_category = extraction.fields.category.value
    declared_category = bill_context.category

    effective_category = None
    category_source = "unresolved"
    category_source_file = None

    category_conflict = any(
        "category" in message.lower()
        for message in ambiguities
    )

    if claim.category != declared_category:
        ambiguities.append(
            "Claim category conflicts with declared bill category"
        )
        category_conflict = True

    if (
        receipt_category is not None
        and receipt_category != declared_category
    ):
        ambiguities.append(
            f"Receipt category {receipt_category} "
            f"conflicts with declared category "
            f"{declared_category}"
        )
        category_conflict = True

    if not category_conflict:

        if receipt_category is not None:
            effective_category = receipt_category
            category_source = "receipt"
            category_source_file = (
                extraction.fields.category.source_file
            )

        else:
            effective_category = declared_category
            category_source = "claim_form"
            category_source_file = claim.source_file

            missing_fields = [
                name
                for name in missing_fields
                if name != "category"
            ]

            # Validate a temporary copy only.
            # Original receipt evidence remains unchanged.
            validation_fields = (
                extraction.fields.model_copy(deep=True)
            )

            validation_fields.category = (
                ExtractedField[ExpenseCategory](
                    value=effective_category
                )
            )

            validate_category_evidence(
                validation_fields,
                missing_fields,
                ambiguities,
            )

    return ClaimAwareBillResult(
        bill_context=bill_context,
        extraction=extraction,
        effective_category=effective_category,
        category_source=category_source,
        category_source_file=category_source_file,
        missing_fields=list(
            dict.fromkeys(missing_fields)
        ),
        ambiguities=list(
            dict.fromkeys(ambiguities)
        ),
    )


def extract_claim(
    claim_file: str | Path,
    documents_root: str | Path,
) -> ClaimExtractionResult:
    """Extract all receipt documents belonging to a claim."""

    claim = load_claim_context(claim_file)
    root = Path(documents_root).resolve()

    results = []

    for bill_context in claim.bills:

        document_path = (
            root / bill_context.source_document
        ).resolve()

        if not document_path.is_relative_to(root):
            raise ValueError(
                "Document path escapes documents root"
            )

        extraction = extract_bill(
            document_path,
            claim_code=claim.claim_id,
            bill_code=bill_context.bill_id,
        )

        results.append(
            reconcile_bill(
                claim,
                bill_context,
                extraction,
            )
        )

    missing_fields = []
    ambiguities = []

    if not claim.trip_purpose or not claim.trip_purpose.strip():
        missing_fields.append("trip_purpose")


    amounts = [
        result.extraction.fields.amount.value
        for result in results
    ]

    receipt_currencies = [
        result.extraction.fields.currency.value
        for result in results
    ]

    declared_currency = (
        claim.currency.strip().upper()
        if claim.currency
        else None
    )

    known_currencies = {
        currency
        for currency in receipt_currencies
        if currency is not None
    }

    currency_conflict = False

    if declared_currency is None:
        missing_fields.append("currency")

    if any(
        currency is None
        for currency in receipt_currencies
    ):
        ambiguities.append(
            "One or more receipt currencies "
            "could not be established"
        )
        currency_conflict = True

    if len(known_currencies) > 1:
        ambiguities.append(
            "Multiple receipt currencies detected: "
            + ", ".join(sorted(known_currencies))
        )
        currency_conflict = True

    if declared_currency is not None:
        for currency in sorted(known_currencies):
            if currency != declared_currency:
                ambiguities.append(
                    f"Receipt currency {currency} "
                    f"conflicts with claim currency "
                    f"{declared_currency}"
                )
                currency_conflict = True

    extracted_total = None

    if (
        not currency_conflict
        and all(
            amount is not None
            for amount in amounts
        )
    ):
        extracted_total = sum(
            amounts,
            Decimal("0.00"),
        )

    if claim.claimed_amount is None:
        missing_fields.append("claimed_amount")

    elif (
        extracted_total is not None
        and declared_currency is not None
    ):

        if abs(
            claim.claimed_amount - extracted_total
        ) > Decimal("0.01"):

            ambiguities.append(
                f"Claimed amount {claim.claimed_amount} "
                f"does not match extracted receipt "
                f"total {extracted_total}"
            )



    return ClaimExtractionResult(
        claim_context=claim,
        bills=results,
        extracted_total=extracted_total,
        missing_fields=missing_fields,
        ambiguities=ambiguities,
    )
