
"""Transactional storage of versioned extraction evidence."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import AuditEvent, Bill, Claim

from .claim_service import ClaimExtractionResult


EVENT_TYPE = "document_extraction_completed"


def persist_claim_extraction(
    db: Session,
    result: ClaimExtractionResult,
) -> dict:
    """Store extraction evidence without modifying ledger values.

    The caller controls the transaction.
    """

    claim_id = result.claim_context.claim_uuid

    claim = db.get(Claim, claim_id)

    if claim is None:
        raise ValueError(f"Unknown claim: {claim_id}")

    if claim.employee_id != result.claim_context.employee_uuid:
        raise ValueError("Claim employee identity mismatch")

    if claim.policy_version != result.claim_context.policy_version:
        raise ValueError("Claim policy version mismatch")

    linked = 0
    audit_only = 0

    for item in result.bills:

        bill_id = item.bill_context.bill_uuid

        bill = db.get(Bill, bill_id)

        payload = item.model_dump(mode="json")

        payload["needs_more_info"] = item.needs_more_info

        payload["extraction"]["needs_more_info"] = (
            item.extraction.needs_more_info
        )

        payload["claim_code"] = (
            result.claim_context.claim_id
        )

        payload["bill_code"] = (
            item.bill_context.bill_id
        )

        payload["bill_uuid"] = str(bill_id)

        payload["extraction_version"] = (
            item.extraction.extraction_version
        )

        payload["claim_extraction_version"] = (
            result.extraction_version
        )

        if bill is not None:

            if bill.claim_id != claim_id:
                raise ValueError(
                    "Bill belongs to another claim"
                )

            # Preserve original loader metadata.
            bill.raw_extraction = {
                **(bill.raw_extraction or {}),
                "latest_extraction": payload,
            }

            payload["storage_status"] = "bill_linked"
            linked += 1

        else:

            # Missing and duplicate bills may not have
            # a database row. Preserve their evidence
            # without bypassing database constraints.

            payload["storage_status"] = "audit_only"
            audit_only += 1

        db.add(
            AuditEvent(
                claim_id=claim_id,
                event_type=EVENT_TYPE,
                actor="document_extractor",
                event_payload=payload,
            )
        )

    summary = {
        "claim_code": result.claim_context.claim_id,
        "claim_uuid": str(claim_id),
        "extraction_version": result.extraction_version,
        "needs_more_info": result.needs_more_info,
        "extracted_total": (
            str(result.extracted_total)
            if result.extracted_total is not None
            else None
        ),
        "missing_fields": result.missing_fields,
        "ambiguities": result.ambiguities,
        "linked_bills": linked,
        "audit_only_bills": audit_only,
        "total_bills": len(result.bills),
        "claim_context": result.claim_context.model_dump(
            mode="json"
        ),
    }

    db.add(
        AuditEvent(
            claim_id=claim_id,
            event_type="claim_extraction_completed",
            actor="document_extractor",
            event_payload=summary,
        )
    )

    db.flush()

    return summary


def get_bill_extraction_history(
    db: Session,
    claim_id: UUID,
    bill_code: str,
) -> list[dict]:
    """Retrieve stored extraction versions for a bill."""

    statement = (
        select(AuditEvent)
        .where(
            AuditEvent.claim_id == claim_id,
            AuditEvent.event_type == EVENT_TYPE,
            AuditEvent.event_payload["bill_code"].astext
            == bill_code,
        )
        .order_by(
            AuditEvent.created_at.desc(),
            AuditEvent.event_id.desc(),
        )
    )

    events = db.scalars(statement).all()

    return [
        {
            "event_id": str(event.event_id),
            "created_at": event.created_at.isoformat(),
            "evidence": event.event_payload,
        }
        for event in events
    ]
