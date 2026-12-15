"""Human-review queue and reviewer override endpoints."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from backend.app.api.claims import classify_decisions
from backend.app.api.dependencies import db_unavailable_exception, get_api_db
from backend.app.api.schemas import (
    HumanReviewRequest,
    HumanReviewResponse,
    ReviewQueueItem,
    ReviewQueueResponse,
)
from backend.app.models import AuditEvent, Bill, Claim, Decision, Employee
from backend.app.twin import quantize_money, to_db_decision_status

router = APIRouter(tags=["Human Review"])

ZERO = Decimal("0.00")
DEFAULT_QUEUE_STATUSES = ("needs_more_info", "under_review", "submitted")


@router.get(
    "/review-queue",
    response_model=ReviewQueueResponse,
    status_code=status.HTTP_200_OK,
    summary="List Claims Pending Human Review",
)
def read_review_queue(
    status_filter: Optional[list[str]] = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_api_db),
) -> ReviewQueueResponse:
    """Return claims needing human verification or review alongside preserved automated decisions."""
    target_statuses = tuple(
        s.strip().lower() for s in (status_filter or DEFAULT_QUEUE_STATUSES) if s.strip()
    ) or DEFAULT_QUEUE_STATUSES

    try:
        total_count = int(
            db.execute(
                select(func.count(Claim.claim_id)).where(
                    func.lower(Claim.status).in_(target_statuses)
                )
            ).scalar_one()
        )

        rows = db.execute(
            select(Claim, Employee)
            .join(Employee, Employee.employee_id == Claim.employee_id)
            .where(func.lower(Claim.status).in_(target_statuses))
            .order_by(Claim.submitted_at.asc())
            .offset(offset)
            .limit(limit)
        ).all()

        claim_ids = [c.claim_id for c, _e in rows]
        bills_by_claim: dict[uuid.UUID, list[Bill]] = defaultdict(list)
        decisions_by_claim: dict[uuid.UUID, list[Decision]] = defaultdict(list)
        events_by_claim: dict[uuid.UUID, list[AuditEvent]] = defaultdict(list)

        if claim_ids:
            for b in db.execute(select(Bill).where(Bill.claim_id.in_(claim_ids))).scalars().all():
                bills_by_claim[b.claim_id].append(b)
            for d in db.execute(
                select(Decision)
                .where(Decision.claim_id.in_(claim_ids))
                .order_by(Decision.created_at.asc())
            ).scalars().all():
                decisions_by_claim[d.claim_id].append(d)
            for ev in db.execute(
                select(AuditEvent)
                .where(AuditEvent.claim_id.in_(claim_ids))
                .order_by(AuditEvent.created_at.asc())
            ).scalars().all():
                events_by_claim[ev.claim_id].append(ev)

        items: list[ReviewQueueItem] = []
        for claim_obj, emp_obj in rows:
            c_bills = bills_by_claim.get(claim_obj.claim_id, [])
            c_decisions = decisions_by_claim.get(claim_obj.claim_id, [])
            c_events = events_by_claim.get(claim_obj.claim_id, [])
            _, original_auto, latest_dec = classify_decisions(c_decisions, c_events)

            pending_reasons: list[str] = []
            if latest_dec is not None:
                pending_reasons.append(latest_dec.reason)
            for ev in c_events:
                if ev.event_type == "incomplete_bill_evidence":
                    missing = (ev.event_payload or {}).get("missing_fields", [])
                    pending_reasons.append(
                        f"Incomplete evidence: {', '.join(missing)}" if missing else "Incomplete bill evidence"
                    )

            total_amount = quantize_money(sum((Decimal(b.amount) for b in c_bills), ZERO))
            items.append(
                ReviewQueueItem(
                    claim_id=claim_obj.claim_id,
                    employee_code=emp_obj.employee_code,
                    employee_grade=emp_obj.grade,
                    department=emp_obj.department,
                    trip_purpose=claim_obj.trip_purpose,
                    travel_start_date=claim_obj.travel_start_date,
                    travel_end_date=claim_obj.travel_end_date,
                    submitted_at=claim_obj.submitted_at,
                    status=claim_obj.status,
                    policy_version=claim_obj.policy_version,
                    bill_count=len(c_bills),
                    total_amount=total_amount,
                    original_automated_decision=original_auto,
                    latest_decision=latest_dec,
                    pending_reasons=list(dict.fromkeys(pending_reasons)),
                )
            )

        return ReviewQueueResponse(total_count=total_count, items=items)
    except OperationalError as exc:
        raise db_unavailable_exception(f"Database unavailable: {exc}") from exc


@router.post(
    "/claims/{claim_id}/review",
    response_model=HumanReviewResponse,
    status_code=status.HTTP_200_OK,
    summary="Submit Human Review Decision or Override",
)
def submit_human_review(
    claim_id: uuid.UUID,
    payload: HumanReviewRequest,
    db: Session = Depends(get_api_db),
) -> HumanReviewResponse:
    """Record a human review decision atomically while preserving the original automated decision."""
    claim = db.execute(select(Claim).where(Claim.claim_id == claim_id)).scalar_one_or_none()
    if claim is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Claim {claim_id} not found.",
        )

    existing_decisions = list(
        db.execute(
            select(Decision)
            .where(Decision.claim_id == claim.claim_id)
            .order_by(Decision.created_at.asc())
        )
        .scalars()
        .all()
    )
    existing_events = list(
        db.execute(
            select(AuditEvent)
            .where(AuditEvent.claim_id == claim.claim_id)
            .order_by(AuditEvent.created_at.asc())
        )
        .scalars()
        .all()
    )
    _, original_automated, previous_decision = classify_decisions(
        existing_decisions,
        existing_events,
    )

    is_override = (
        original_automated is not None and payload.decision != original_automated.api_decision
    ) or (
        previous_decision is not None and payload.decision != previous_decision.api_decision
    )

    db_status = to_db_decision_status(payload.decision)
    cited_rules = [r.strip() for r in payload.rule_ids if r.strip()] or ["GEN-04"]

    new_decision_id = uuid.uuid4()
    new_event_id = uuid.uuid4()

    try:
        # Append a new human-review Decision row without modifying or deleting existing rows.
        human_decision = Decision(
            decision_id=new_decision_id,
            claim_id=claim.claim_id,
            decision=db_status,
            reason=f"[HUMAN_REVIEW:{payload.reviewer_name}] {payload.rationale}",
            rule_ids=cited_rules,
            confidence=None,
        )
        db.add(human_decision)
        db.flush()

        audit_event = AuditEvent(
            event_id=new_event_id,
            claim_id=claim.claim_id,
            event_type="human_review_override" if is_override else "human_review_confirmed",
            actor=f"reviewer:{payload.reviewer_name}",
            event_payload={
                "reviewer_name": payload.reviewer_name,
                "decision_id": str(human_decision.decision_id),
                "human_decision": payload.decision,
                "updated_claim_status": db_status,
                "is_override": is_override,
                "original_automated_decision_id": (
                    str(original_automated.decision_id) if original_automated else None
                ),
                "original_automated_decision": (
                    original_automated.api_decision if original_automated else None
                ),
                "previous_decision_id": (
                    str(previous_decision.decision_id) if previous_decision else None
                ),
                "previous_decision": (
                    previous_decision.api_decision if previous_decision else None
                ),
                "rationale": payload.rationale,
                "rule_ids": cited_rules,
            },
        )
        db.add(audit_event)
        claim.status = db_status
        db.commit()
        db.refresh(human_decision)
    except OperationalError as exc:
        db.rollback()
        raise db_unavailable_exception(f"Database unavailable during review save: {exc}") from exc
    except Exception:
        db.rollback()
        raise

    _, original_after, latest_after = classify_decisions(
        [*existing_decisions, human_decision],
        [*existing_events, audit_event],
    )
    assert latest_after is not None

    return HumanReviewResponse(
        claim_id=claim.claim_id,
        updated_claim_status=claim.status,
        original_automated_decision=original_after,
        previous_decision=previous_decision,
        human_review_decision=latest_after,
        is_override=is_override,
        audit_event_id=audit_event.event_id,
        reviewer_name=payload.reviewer_name,
        rationale=payload.rationale,
    )
