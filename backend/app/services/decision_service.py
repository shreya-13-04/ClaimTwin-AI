
"""Transactional decision evaluation and persistence."""

from sqlalchemy import select

from backend.app.models import (
    Claim,
    Decision,
    AuditEvent,
)

from backend.app.rules.engine import evaluate_claim


DECISION_ENGINE_VERSION = "decision-engine-v1"


def persist_decision(db, extraction, result):
    """Persist a decision and its audit trail atomically."""

    context = extraction.claim_context

    claim = db.get(Claim, context.claim_uuid)

    if claim is None:
        raise ValueError("Claim does not exist")

    if result.claim_id != context.claim_id:
        raise ValueError("Decision claim identity mismatch")

    if claim.employee_id != context.employee_uuid:
        raise ValueError("Employee identity mismatch")

    if (
        claim.policy_version != result.policy_version
        or context.policy_version != result.policy_version
    ):
        raise ValueError("Policy version mismatch")

    previous_status = claim.status

    decision = Decision(
        claim_id=claim.claim_id,
        decision=result.database_status,
        reason=result.reason,
        rule_ids=result.rule_ids,
        confidence=None,
    )

    db.add(decision)
    db.flush()

    claim.status = result.database_status

    payload = result.model_dump(mode="json")

    payload.update({
        "decision_id": str(decision.decision_id),
        "claim_uuid": str(claim.claim_id),
        "rule_ids": result.rule_ids,
        "previous_status": previous_status,
        "new_status": claim.status,
        "decision_engine_version": DECISION_ENGINE_VERSION,
        "extraction_version": extraction.extraction_version,
    })

    db.add(
        AuditEvent(
            claim_id=claim.claim_id,
            event_type="compliance_decision_completed",
            actor="decision_engine",
            event_payload=payload,
        )
    )

    db.flush()

    return decision


def evaluate_and_persist(
    db,
    extraction,
    approval_statuses=None,
):
    """Evaluate and store within the caller's transaction."""

    result = evaluate_claim(
        db,
        extraction,
        approval_statuses=approval_statuses,
    )

    decision = persist_decision(
        db,
        extraction,
        result,
    )

    return result, decision


def get_decision_history(db, claim_uuid):
    """Retrieve auditable decision history."""

    statement = (
        select(AuditEvent)
        .where(
            AuditEvent.claim_id == claim_uuid,
            AuditEvent.event_type
            == "compliance_decision_completed",
        )
        .order_by(
            AuditEvent.created_at.desc(),
            AuditEvent.event_id.desc(),
        )
    )

    return [
        event.event_payload
        for event in db.scalars(statement).all()
    ]
