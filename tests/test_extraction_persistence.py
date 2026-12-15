
"""PostgreSQL integration tests for extraction persistence."""

from pathlib import Path

from sqlalchemy import select, func

from backend.app.database import get_session_factory
from backend.app.models import AuditEvent, Bill, Claim

from backend.app.extraction.claim_service import extract_claim

from backend.app.extraction.persistence import (
    persist_claim_extraction,
    get_bill_extraction_history,
)


def test_extraction_persistence_transaction():

    root = Path("data/synthetic")

    result = extract_claim(
        root / "claims/claim_forms/DEV-CLM-0001.json",
        root,
    )

    factory = get_session_factory()

    with factory() as db:

        try:

            claim_id = result.claim_context.claim_uuid
            bill_id = result.bills[0].bill_context.bill_uuid

            bill = db.get(Bill, bill_id)

            assert bill is not None

            original_amount = bill.amount

            summary = persist_claim_extraction(
                db,
                result,
            )

            assert summary["linked_bills"] == 1

            assert bill.amount == original_amount

            latest = bill.raw_extraction[
                "latest_extraction"
            ]

            assert latest["bill_code"] == "DEV-BILL-0001"

            assert latest["extraction_version"] == "extractor-v4"

            history = get_bill_extraction_history(
                db,
                claim_id,
                "DEV-BILL-0001",
            )

            assert history

            assert any(
                entry["evidence"]["extraction_version"]
                == "extractor-v4"
                for entry in history
            )

        finally:
            db.rollback()


def test_audit_only_bill_persistence():

    root = Path("data/synthetic")

    result = extract_claim(
        root / "claims/claim_forms/DEV-CLM-0016.json",
        root,
    )

    factory = get_session_factory()

    with factory() as db:

        try:

            summary = persist_claim_extraction(
                db,
                result,
            )

            assert summary["audit_only_bills"] == 1
            assert summary["needs_more_info"] is True

            history = get_bill_extraction_history(
                db,
                result.claim_context.claim_uuid,
                result.bills[0].bill_context.bill_id,
            )

            assert history

            assert any(
                entry["evidence"]["storage_status"]
                == "audit_only"
                for entry in history
            )

        finally:
            db.rollback()
