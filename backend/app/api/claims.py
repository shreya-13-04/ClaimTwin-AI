"""Claims intake, inspection, evidence upload, and Milestone 4/5 ports."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from backend.app.api.dependencies import (
    BillExtractorProtocol,
    ClaimDecisionEngineProtocol,
    db_unavailable_exception,
    get_api_db,
    get_bill_extractor,
    get_claim_decision_engine,
)
from backend.app.api.schemas import (
    AuditEventResponse,
    BillResponse,
    ClaimCreateRequest,
    ClaimDetailResponse,
    ClaimEvaluateRequest,
    ClaimEvaluationResponse,
    ClaimExtractionResponse,
    DashboardClaimItem,
    DashboardSummaryResponse,
    DecisionRecordResponse,
    EmployeeSummaryResponse,
    UploadedDocumentResponse,
)
from backend.app.api.uploads import (
    DEFAULT_UPLOAD_DIR,
    EvidenceUploadError,
    MAX_UPLOAD_SIZE_BYTES,
    save_claim_evidence_file,
)
from backend.app.database import DuplicateBillError, persist_bill
from backend.app.models import AuditEvent, Bill, Claim, Decision, Employee
from backend.app.twin import (
    EmployeeNotFoundError,
    ensure_readonly_session,
    get_employee_expense_state,
    get_employee_profile,
    normalize_category,
    normalize_vendor,
    quantize_money,
    to_api_decision,
    to_db_decision_status,
)

router = APIRouter(tags=["Claims"])

ZERO = Decimal("0.00")
HUMAN_REVIEW_EVENT_TYPES = ("human_review_override", "human_review_confirmed")


def classify_decisions(
    decisions: list[Decision],
    audit_events: list[AuditEvent],
) -> tuple[
    list[DecisionRecordResponse],
    Optional[DecisionRecordResponse],
    Optional[DecisionRecordResponse],
]:
    """Separate preserved automated decisions from human-review decisions."""
    human_review_map: dict[str, str] = {}
    for ev in audit_events:
        if ev.event_type in HUMAN_REVIEW_EVENT_TYPES:
            payload = ev.event_payload or {}
            dec_id = payload.get("decision_id")
            rev_name = payload.get("reviewer_name")
            if isinstance(dec_id, str) and dec_id:
                human_review_map[dec_id] = str(rev_name or ev.actor or "reviewer")

    records: list[DecisionRecordResponse] = []
    original_automated: Optional[DecisionRecordResponse] = None

    for dec in sorted(decisions, key=lambda d: d.created_at):
        dec_id_str = str(dec.decision_id)
        is_human = dec_id_str in human_review_map or dec.reason.startswith("[HUMAN_REVIEW:")
        reviewer_name: Optional[str] = human_review_map.get(dec_id_str)
        if is_human and reviewer_name is None and dec.reason.startswith("[HUMAN_REVIEW:"):
            end_idx = dec.reason.find("]")
            if end_idx > 14:
                reviewer_name = dec.reason[14:end_idx]

        record = DecisionRecordResponse(
            decision_id=dec.decision_id,
            claim_id=dec.claim_id,
            decision=dec.decision,
            api_decision=to_api_decision(dec.decision),
            decision_source="human_review" if is_human else "automated",
            reviewer_name=reviewer_name if is_human else None,
            reason=dec.reason,
            rule_ids=list(dec.rule_ids or []),
            confidence=dec.confidence,
            created_at=dec.created_at,
        )
        records.append(record)
        if not is_human and original_automated is None:
            original_automated = record

    latest_decision = records[-1] if records else None
    return records, original_automated, latest_decision


def build_claim_detail_response(db: Session, claim: Claim) -> ClaimDetailResponse:
    """Assemble full ClaimDetailResponse including bills, decisions, evidence, and audit trail."""
    employee = db.execute(
        select(Employee).where(Employee.employee_id == claim.employee_id)
    ).scalar_one()

    bills = list(
        db.execute(
            select(Bill).where(Bill.claim_id == claim.claim_id).order_by(Bill.bill_date.asc(), Bill.bill_id.asc())
        )
        .scalars()
        .all()
    )
    decisions = list(
        db.execute(
            select(Decision)
            .where(Decision.claim_id == claim.claim_id)
            .order_by(Decision.created_at.asc())
        )
        .scalars()
        .all()
    )
    audit_events = list(
        db.execute(
            select(AuditEvent)
            .where(AuditEvent.claim_id == claim.claim_id)
            .order_by(AuditEvent.created_at.asc())
        )
        .scalars()
        .all()
    )

    decision_records, original_automated, latest_decision = classify_decisions(
        decisions,
        audit_events,
    )

    uploaded_documents: list[dict[str, Any]] = []
    incomplete_notices: list[dict[str, Any]] = []
    for ev in audit_events:
        if ev.event_type == "evidence_uploaded":
            uploaded_documents.append(
                {
                    "event_id": str(ev.event_id),
                    "created_at": ev.created_at.isoformat(),
                    **(ev.event_payload or {}),
                }
            )
        elif ev.event_type == "incomplete_bill_evidence":
            incomplete_notices.append(
                {
                    "event_id": str(ev.event_id),
                    "created_at": ev.created_at.isoformat(),
                    **(ev.event_payload or {}),
                }
            )

    total_bill_amount = quantize_money(sum((Decimal(b.amount) for b in bills), ZERO))

    return ClaimDetailResponse(
        claim_id=claim.claim_id,
        employee=EmployeeSummaryResponse(
            employee_id=employee.employee_id,
            employee_code=employee.employee_code,
            grade=employee.grade,
            department=employee.department,
        ),
        trip_purpose=claim.trip_purpose,
        travel_start_date=claim.travel_start_date,
        travel_end_date=claim.travel_end_date,
        submitted_at=claim.submitted_at,
        status=claim.status,
        policy_version=claim.policy_version,
        total_bill_amount=total_bill_amount,
        bills=[
            BillResponse(
                bill_id=b.bill_id,
                claim_id=b.claim_id,
                vendor_name=b.vendor_name,
                vendor_normalized=b.vendor_normalized,
                bill_number=b.bill_number,
                bill_date=b.bill_date,
                amount=quantize_money(b.amount),
                category=b.category,
                gst_number=b.gst_number,
                raw_extraction=dict(b.raw_extraction or {}),
            )
            for b in bills
        ],
        uploaded_documents=uploaded_documents,
        original_automated_decision=original_automated,
        latest_decision=latest_decision,
        decisions=decision_records,
        audit_events=[
            AuditEventResponse(
                event_id=ev.event_id,
                claim_id=ev.claim_id,
                event_type=ev.event_type,
                actor=ev.actor,
                event_payload=dict(ev.event_payload or {}),
                created_at=ev.created_at,
            )
            for ev in audit_events
        ],
        incomplete_bill_notices=incomplete_notices,
    )


def _get_claim_or_404(db: Session, claim_id: uuid.UUID) -> Claim:
    claim = db.execute(select(Claim).where(Claim.claim_id == claim_id)).scalar_one_or_none()
    if claim is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Claim {claim_id} not found.",
        )
    return claim


@router.get(
    "/claims",
    response_model=DashboardSummaryResponse,
    status_code=status.HTTP_200_OK,
    summary="List Claims and Dashboard Statistics",
)
def read_dashboard_summary(
    status_filter: Optional[str] = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1, le=200),
    db: Session = Depends(get_api_db),
) -> DashboardSummaryResponse:
    """Return real PostgreSQL claim statistics and recent claims for the dashboard."""
    try:
        status_rows = db.execute(
            select(func.lower(Claim.status).label("status"), func.count(Claim.claim_id).label("cnt"))
            .group_by(func.lower(Claim.status))
        ).all()

        status_counts: dict[str, int] = {str(r.status): int(r.cnt) for r in status_rows}
        total_claims = sum(status_counts.values())
        approved_count = status_counts.get("approved", 0)
        rejected_count = status_counts.get("rejected", 0)
        pending_review_count = (
            status_counts.get("submitted", 0)
            + status_counts.get("under_review", 0)
            + status_counts.get("needs_more_info", 0)
        )

        cat_rows = db.execute(
            select(
                func.lower(Bill.category).label("raw_category"),
                func.count(Bill.bill_id).label("bill_count"),
                func.coalesce(func.sum(Bill.amount), ZERO).label("total_amount"),
            )
            .join(Claim, Claim.claim_id == Bill.claim_id)
            .where(func.lower(Claim.status) != "rejected")
            .group_by(func.lower(Bill.category))
        ).all()

        cat_counts: dict[str, int] = defaultdict(int)
        cat_amounts: dict[str, Decimal] = defaultdict(lambda: ZERO)
        total_active_amount = ZERO
        for row in cat_rows:
            canon = normalize_category(row.raw_category)
            amt = quantize_money(row.total_amount or ZERO)
            cat_counts[canon] += int(row.bill_count)
            cat_amounts[canon] = quantize_money(cat_amounts[canon] + amt)
            total_active_amount = quantize_money(total_active_amount + amt)

        recent_stmt = (
            select(Claim, Employee)
            .join(Employee, Employee.employee_id == Claim.employee_id)
            .order_by(Claim.submitted_at.desc())
            .limit(limit)
        )
        if status_filter and status_filter.strip():
            recent_stmt = recent_stmt.where(
                func.lower(Claim.status) == status_filter.strip().lower()
            )
        recent_pairs = db.execute(recent_stmt).all()

        recent_claim_ids = [pair[0].claim_id for pair in recent_pairs]
        bills_by_claim: dict[uuid.UUID, list[Bill]] = defaultdict(list)
        if recent_claim_ids:
            recent_bills = (
                db.execute(select(Bill).where(Bill.claim_id.in_(recent_claim_ids)))
                .scalars()
                .all()
            )
            for b in recent_bills:
                bills_by_claim[b.claim_id].append(b)

        recent_items: list[DashboardClaimItem] = []
        for claim_obj, emp_obj in recent_pairs:
            c_bills = bills_by_claim.get(claim_obj.claim_id, [])
            c_total = quantize_money(sum((Decimal(b.amount) for b in c_bills), ZERO))
            c_cats = sorted({normalize_category(b.category) for b in c_bills})
            recent_items.append(
                DashboardClaimItem(
                    claim_id=claim_obj.claim_id,
                    employee_code=emp_obj.employee_code,
                    department=emp_obj.department,
                    trip_purpose=claim_obj.trip_purpose,
                    travel_start_date=claim_obj.travel_start_date,
                    travel_end_date=claim_obj.travel_end_date,
                    submitted_at=claim_obj.submitted_at,
                    status=claim_obj.status,
                    policy_version=claim_obj.policy_version,
                    bill_count=len(c_bills),
                    total_amount=c_total,
                    categories=c_cats,
                )
            )

        return DashboardSummaryResponse(
            total_claims=total_claims,
            status_counts=dict(sorted(status_counts.items())),
            approved_count=approved_count,
            rejected_count=rejected_count,
            pending_review_count=pending_review_count,
            category_bill_counts=dict(sorted(cat_counts.items())),
            category_amounts={k: quantize_money(v) for k, v in sorted(cat_amounts.items())},
            total_active_amount=quantize_money(total_active_amount),
            recent_claims=recent_items,
        )
    except OperationalError as exc:
        raise db_unavailable_exception(f"Database unavailable: {exc}") from exc


@router.post(
    "/claims",
    response_model=ClaimDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Submit Expense Claim",
)
def submit_claim(
    payload: ClaimCreateRequest,
    db: Session = Depends(get_api_db),
) -> ClaimDetailResponse:
    """Create a new claim and persist complete bills in a single atomic transaction.

    Incomplete bills missing NOT NULL columns (vendor_name, bill_date, amount)
    are never fabricated; instead, the claim is marked needs_more_info with an audit notice.
    """
    try:
        employee = get_employee_profile(
            db,
            employee_id=payload.employee_id,
            employee_code=payload.employee_code,
        )
    except EmployeeNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    has_incomplete_bill = any(
        not (b.vendor_name and b.vendor_name.strip())
        or b.bill_date is None
        or b.amount is None
        or b.extraction_status == "incomplete"
        or bool(b.missing_fields)
        for b in payload.bills
    )

    submitted_dt = (
        datetime(
            payload.submission_date.year,
            payload.submission_date.month,
            payload.submission_date.day,
            9,
            0,
            0,
            tzinfo=timezone.utc,
        )
        if payload.submission_date
        else datetime.now(timezone.utc)
    )

    claim = Claim(
        claim_id=uuid.uuid4(),
        employee_id=employee.employee_id,
        trip_purpose=payload.trip_purpose.strip(),
        travel_start_date=payload.travel_start_date,
        travel_end_date=payload.travel_end_date,
        submitted_at=submitted_dt,
        status="needs_more_info" if has_incomplete_bill else "submitted",
        policy_version=payload.policy_version,
    )

    try:
        db.add(claim)
        db.flush()

        for idx, bill_in in enumerate(payload.bills):
            if (
                not (bill_in.vendor_name and bill_in.vendor_name.strip())
                or bill_in.bill_date is None
                or bill_in.amount is None
            ):
                missing_fields = list(bill_in.missing_fields)
                if not (bill_in.vendor_name and bill_in.vendor_name.strip()) and "vendor_name" not in missing_fields:
                    missing_fields.append("vendor_name")
                if bill_in.bill_date is None and "bill_date" not in missing_fields:
                    missing_fields.append("bill_date")
                if bill_in.amount is None and "amount" not in missing_fields:
                    missing_fields.append("amount")
                db.add(
                    AuditEvent(
                        claim_id=claim.claim_id,
                        event_type="incomplete_bill_evidence",
                        actor=f"employee:{employee.employee_code}",
                        event_payload={
                            "bill_index": idx,
                            "bill_code": bill_in.bill_code,
                            "category": normalize_category(bill_in.category),
                            "missing_fields": missing_fields,
                        },
                    )
                )
                continue

            vendor_clean = bill_in.vendor_name.strip()
            vendor_norm = normalize_vendor(bill_in.vendor_normalized or vendor_clean) or vendor_clean.lower()
            bill_num = (
                bill_in.bill_number.strip()
                if bill_in.bill_number and bill_in.bill_number.strip()
                else f"UNSPEC-{uuid.uuid4().hex[:8].upper()}"
            )

            bill_obj = Bill(
                bill_id=uuid.uuid4(),
                claim_id=claim.claim_id,
                vendor_name=vendor_clean,
                vendor_normalized=vendor_norm,
                bill_number=bill_num,
                bill_date=bill_in.bill_date,
                amount=quantize_money(bill_in.amount),
                category=normalize_category(bill_in.category),
                gst_number=bill_in.gst_number.strip() if bill_in.gst_number else None,
                raw_extraction={
                    "bill_code": bill_in.bill_code,
                    "supporting_info": dict(bill_in.supporting_info),
                    "extraction_status": bill_in.extraction_status or "manual_submission",
                    "missing_fields": list(bill_in.missing_fields),
                    "gst_itemized": bill_in.gst_itemized,
                },
            )
            persist_bill(db, bill_obj, commit=False)

        db.add(
            AuditEvent(
                claim_id=claim.claim_id,
                event_type="claim_submitted",
                actor=f"employee:{employee.employee_code}",
                event_payload={
                    "employee_code": employee.employee_code,
                    "policy_version": claim.policy_version,
                    "bill_count_submitted": len(payload.bills),
                    "claimed_amount": str(payload.claimed_amount) if payload.claimed_amount is not None else None,
                    "initial_status": claim.status,
                },
            )
        )
        db.commit()
    except DuplicateBillError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "detail": str(exc),
                "rule_id": "GEN-01",
                "vendor_normalized": exc.vendor_normalized,
                "bill_number": exc.bill_number,
                "bill_date": exc.bill_date.isoformat(),
                "amount": str(exc.amount),
            },
        ) from exc
    except IntegrityError as exc:
        db.rollback()
        err_text = str(exc.orig or exc)
        if "bills.vendor_normalized, bills.bill_number, bills.bill_date, bills.amount" in err_text:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "detail": f"Duplicate bill detected: {err_text}",
                    "rule_id": "GEN-01",
                },
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Database integrity constraint violation: {exc.orig}",
        ) from exc
    except OperationalError as exc:
        db.rollback()
        raise db_unavailable_exception(f"Database unavailable during claim submission: {exc}") from exc

    return build_claim_detail_response(db, claim)


@router.get(
    "/claims/{claim_id}",
    response_model=ClaimDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Get Claim Details, Decisions, and Audit Trail",
)
def read_claim_detail(
    claim_id: uuid.UUID,
    db: Session = Depends(get_api_db),
) -> ClaimDetailResponse:
    """Return claim metadata, bills, extracted evidence, decisions, and audit history."""
    try:
        claim = _get_claim_or_404(db, claim_id)
        return build_claim_detail_response(db, claim)
    except OperationalError as exc:
        raise db_unavailable_exception(f"Database unavailable: {exc}") from exc


@router.post(
    "/claims/{claim_id}/documents",
    response_model=UploadedDocumentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload and Associate Supporting Bill Evidence",
)
async def upload_claim_document(
    claim_id: uuid.UUID,
    file: UploadFile = File(...),
    db: Session = Depends(get_api_db),
) -> UploadedDocumentResponse:
    """Validate, persist locally, and link an uploaded bill file (TXT/PDF/image) to a claim."""
    claim = _get_claim_or_404(db, claim_id)
    raw_bytes = await file.read(MAX_UPLOAD_SIZE_BYTES + 1)
    try:
        stored = save_claim_evidence_file(
            claim_id=claim.claim_id,
            filename=file.filename,
            content_type=file.content_type,
            raw_bytes=raw_bytes,
            upload_dir=DEFAULT_UPLOAD_DIR,
        )
    except EvidenceUploadError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    ev = AuditEvent(
        event_id=uuid.uuid4(),
        claim_id=claim.claim_id,
        event_type="evidence_uploaded",
        actor="api_upload",
        event_payload={
            "original_filename": stored.original_filename,
            "stored_filename": stored.stored_filename,
            "relative_path": stored.relative_path,
            "content_type": stored.content_type,
            "size_bytes": stored.size_bytes,
            "extension": stored.extension,
        },
    )
    try:
        db.add(ev)
        db.commit()
    except OperationalError as exc:
        db.rollback()
        raise db_unavailable_exception(f"Database unavailable while saving upload record: {exc}") from exc

    return UploadedDocumentResponse(
        claim_id=claim.claim_id,
        original_filename=stored.original_filename,
        stored_filename=stored.stored_filename,
        relative_path=stored.relative_path,
        content_type=stored.content_type,
        size_bytes=stored.size_bytes,
        extension=stored.extension,
        audit_event_id=ev.event_id,
    )


@router.post(
    "/claims/{claim_id}/extract",
    response_model=ClaimExtractionResponse,
    status_code=status.HTTP_200_OK,
    summary="Extract Bill Evidence (Milestone 4 Port)",
)
async def extract_claim_evidence(
    claim_id: uuid.UUID,
    file: Optional[UploadFile] = File(default=None),
    db: Session = Depends(get_api_db),
    extractor: Optional[BillExtractorProtocol] = Depends(get_bill_extractor),
) -> ClaimExtractionResponse:
    """Invoke the Milestone 4 extractor on uploaded/attached claim documents.

    If an optional file is included, it is validated and preserved first so evidence
    is never lost. Returns HTTP 503 if Milestone 4 extraction is not yet configured.
    """
    claim = _get_claim_or_404(db, claim_id)
    preserved_relative_path: Optional[str] = None

    if file is not None:
        raw_bytes = await file.read(MAX_UPLOAD_SIZE_BYTES + 1)
        try:
            stored = save_claim_evidence_file(
                claim_id=claim.claim_id,
                filename=file.filename,
                content_type=file.content_type,
                raw_bytes=raw_bytes,
                upload_dir=DEFAULT_UPLOAD_DIR,
            )
        except EvidenceUploadError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

        upload_ev = AuditEvent(
            event_id=uuid.uuid4(),
            claim_id=claim.claim_id,
            event_type="evidence_uploaded",
            actor="api_extract_upload",
            event_payload={
                "original_filename": stored.original_filename,
                "stored_filename": stored.stored_filename,
                "relative_path": stored.relative_path,
                "content_type": stored.content_type,
                "size_bytes": stored.size_bytes,
                "extension": stored.extension,
            },
        )
        db.add(upload_ev)
        db.commit()
        preserved_relative_path = stored.relative_path

    if extractor is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "detail": "Document extraction service (Milestone 4) is not yet configured.",
                "dependency": "milestone4_extractor",
                "available": False,
                "evidence_preserved": preserved_relative_path is not None,
                "preserved_relative_path": preserved_relative_path,
            },
        )

    evidence_events = list(
        db.execute(
            select(AuditEvent)
            .where(
                AuditEvent.claim_id == claim.claim_id,
                AuditEvent.event_type == "evidence_uploaded",
            )
            .order_by(AuditEvent.created_at.asc())
        )
        .scalars()
        .all()
    )
    documents = [dict(ev.event_payload or {}) for ev in evidence_events]
    if not documents:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No uploaded evidence documents are associated with this claim.",
        )

    extraction = extractor.extract(claim_id=claim.claim_id, documents=documents)
    extracted_payloads: list[dict[str, Any]] = []

    try:
        for rec in extraction.bills:
            extracted_payloads.append(
                {
                    "vendor_name": rec.vendor_name,
                    "bill_number": rec.bill_number,
                    "bill_date": rec.bill_date.isoformat() if rec.bill_date else None,
                    "amount": str(quantize_money(rec.amount)) if rec.amount is not None else None,
                    "category": normalize_category(rec.category),
                    "gst_number": rec.gst_number,
                    "missing_fields": list(rec.missing_fields),
                }
            )
            if (
                not (rec.vendor_name and rec.vendor_name.strip())
                or rec.bill_date is None
                or rec.amount is None
            ):
                db.add(
                    AuditEvent(
                        claim_id=claim.claim_id,
                        event_type="incomplete_bill_evidence",
                        actor="milestone4_extractor",
                        event_payload={
                            "missing_fields": list(rec.missing_fields),
                            "raw_extraction": dict(rec.raw_extraction),
                        },
                    )
                )
                continue

            vendor_clean = rec.vendor_name.strip()
            bill_obj = Bill(
                bill_id=uuid.uuid4(),
                claim_id=claim.claim_id,
                vendor_name=vendor_clean,
                vendor_normalized=normalize_vendor(rec.vendor_normalized or vendor_clean) or vendor_clean.lower(),
                bill_number=(rec.bill_number or f"EXT-{uuid.uuid4().hex[:8].upper()}").strip(),
                bill_date=rec.bill_date,
                amount=quantize_money(rec.amount),
                category=normalize_category(rec.category),
                gst_number=rec.gst_number,
                raw_extraction=dict(rec.raw_extraction),
            )
            persist_bill(db, bill_obj, commit=False)

        if extraction.extraction_status == "incomplete":
            claim.status = "needs_more_info"

        extract_ev = AuditEvent(
            event_id=uuid.uuid4(),
            claim_id=claim.claim_id,
            event_type="bill_extracted",
            actor="milestone4_extractor",
            event_payload={
                "extraction_status": extraction.extraction_status,
                "missing_fields": list(extraction.missing_fields),
                "extracted_bill_count": len(extraction.bills),
            },
        )
        db.add(extract_ev)
        db.commit()
    except DuplicateBillError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    return ClaimExtractionResponse(
        claim_id=claim.claim_id,
        extraction_status=extraction.extraction_status,
        extracted_bills=extracted_payloads,
        missing_fields=list(extraction.missing_fields),
        updated_claim_status=claim.status,
        audit_event_id=extract_ev.event_id,
    )


@router.post(
    "/claims/{claim_id}/evaluate",
    response_model=ClaimEvaluationResponse,
    status_code=status.HTTP_200_OK,
    summary="Evaluate Claim Compliance (Milestone 5 Port)",
)
def evaluate_claim(
    claim_id: uuid.UUID,
    payload: Optional[ClaimEvaluateRequest] = None,
    db: Session = Depends(get_api_db),
    engine: Optional[ClaimDecisionEngineProtocol] = Depends(get_claim_decision_engine),
) -> ClaimEvaluationResponse:
    """Invoke the Milestone 5 deterministic rule engine and persist decision + audit event.

    Returns HTTP 503 explicitly if Milestone 5 is not yet configured.
    """
    claim = _get_claim_or_404(db, claim_id)
    if engine is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "detail": "Deterministic compliance decision engine (Milestone 5) is not yet configured.",
                "dependency": "milestone5_decision_engine",
                "available": False,
            },
        )

    policy_version = (payload.policy_version if payload and payload.policy_version else claim.policy_version)
    with ensure_readonly_session(db) as ro_db:
        emp = ro_db.execute(
            select(Employee).where(Employee.employee_id == claim.employee_id)
        ).scalar_one()
        bills = list(
            ro_db.execute(select(Bill).where(Bill.claim_id == claim.claim_id)).scalars().all()
        )
        current_state = get_employee_expense_state(
            ro_db,
            employee_id=claim.employee_id,
            policy_version=policy_version,
            as_of_date=claim.submitted_at.date(),
        )

    eval_result = engine.evaluate_claim(
        claim_id=claim.claim_id,
        employee_id=claim.employee_id,
        employee_code=emp.employee_code,
        policy_version=policy_version,
        trip_purpose=claim.trip_purpose,
        travel_start_date=claim.travel_start_date,
        travel_end_date=claim.travel_end_date,
        bills=[
            {
                "bill_id": str(b.bill_id),
                "vendor_name": b.vendor_name,
                "vendor_normalized": b.vendor_normalized,
                "bill_number": b.bill_number,
                "bill_date": b.bill_date,
                "amount": quantize_money(b.amount),
                "category": normalize_category(b.category),
                "gst_number": b.gst_number,
                "raw_extraction": dict(b.raw_extraction or {}),
            }
            for b in bills
        ],
        policy_limits=current_state.policy_limits.model_dump(mode="json"),
        current_state=current_state,
    )

    db_status = to_db_decision_status(eval_result.decision)
    rule_ids = list(eval_result.rule_ids) or ["GEN-04"]

    try:
        dec = Decision(
            decision_id=uuid.uuid4(),
            claim_id=claim.claim_id,
            decision=db_status,
            reason=eval_result.reason,
            rule_ids=rule_ids,
            confidence=eval_result.confidence,
        )
        db.add(dec)
        claim.status = db_status
        ev = AuditEvent(
            event_id=uuid.uuid4(),
            claim_id=claim.claim_id,
            event_type="compliance_evaluated",
            actor="milestone5_decision_engine",
            event_payload={
                "decision_id": str(dec.decision_id),
                "decision": eval_result.decision,
                "db_status": db_status,
                "rule_ids": rule_ids,
                "policy_version": policy_version,
            },
        )
        db.add(ev)
        db.commit()
    except OperationalError as exc:
        db.rollback()
        raise db_unavailable_exception(f"Database unavailable while saving decision: {exc}") from exc

    return ClaimEvaluationResponse(
        claim_id=claim.claim_id,
        decision=eval_result.decision,
        db_status=db_status,
        rule_ids=rule_ids,
        reason=eval_result.reason,
        confidence=eval_result.confidence,
        decision_id=dec.decision_id,
        audit_event_id=ev.event_id,
    )
