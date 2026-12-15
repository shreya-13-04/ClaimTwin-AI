
"""PostgreSQL decision integration tests."""

from pathlib import Path
from decimal import Decimal

from sqlalchemy import select, func

from backend.app.database import get_session_factory
from backend.app.models import Claim, Decision, AuditEvent

from backend.app.extraction.claim_service import extract_claim

from backend.app.rules.engine import evaluate_claim

from backend.app.rules.meals import (
    get_other_daily_meal_total,
)

from backend.app.services.decision_service import (
    persist_decision,
    get_decision_history,
)


ROOT = Path("data/synthetic")


def load_extraction(number):
    return extract_claim(
        ROOT / "claims/claim_forms"
        / f"DEV-CLM-{number:04d}.json",
        ROOT,
    )


def test_decision_transaction():
    extraction = load_extraction(2)

    with get_session_factory()() as db:
        try:
            result = evaluate_claim(db, extraction)

            decision = persist_decision(
                db, extraction, result
            )

            claim = db.get(
                Claim,
                extraction.claim_context.claim_uuid,
            )

            assert decision.decision_id is not None
            assert decision.rule_ids
            assert claim.status == result.database_status

            history = get_decision_history(
                db, claim.claim_id
            )

            assert history
            assert any(
                item["decision_id"]
                == str(decision.decision_id)
                for item in history
            )

        finally:
            db.rollback()


def test_exact_duplicate_rejection():
    extraction = load_extraction(64)

    with get_session_factory()() as db:
        result = evaluate_claim(db, extraction)

        assert result.decision == "reject"
        assert result.primary_rule_id == "GEN-01"


def test_missing_evidence_review():
    extraction = load_extraction(16)

    with get_session_factory()() as db:
        result = evaluate_claim(db, extraction)

        assert result.decision == "needs_more_info"
        assert result.requires_human_review



def test_sql_meal_aggregation():
    from uuid import uuid4
    from backend.app.models import Bill

    extraction = load_extraction(9)
    context = extraction.claim_context

    bill_date = (
        extraction.bills[0]
        .extraction.fields.bill_date.value
    )

    with get_session_factory()() as db:
        try:
            baseline = get_other_daily_meal_total(
                db,
                context.employee_uuid,
                bill_date,
                context.claim_uuid,
            )

            other_claim = Claim(
                claim_id=uuid4(),
                employee_id=context.employee_uuid,
                trip_purpose="SQL aggregation test",
                travel_start_date=bill_date,
                travel_end_date=bill_date,
                status="submitted",
                policy_version=context.policy_version,
            )

            db.add(other_claim)
            db.flush()

            bill = Bill(
                bill_id=uuid4(),
                claim_id=other_claim.claim_id,
                vendor_name="Test Meal Vendor",
                vendor_normalized="test meal vendor",
                bill_number=f"TEST-{uuid4()}",
                bill_date=bill_date,
                amount=Decimal("250.00"),
                category="meals",
                raw_extraction={},
            )

            db.add(bill)
            db.flush()

            total = get_other_daily_meal_total(
                db,
                context.employee_uuid,
                bill_date,
                context.claim_uuid,
            )

            assert isinstance(total, Decimal)
            assert total == baseline + Decimal("250.00")

            other_claim.status = "rejected"
            db.flush()

            total_after_rejection = (
                get_other_daily_meal_total(
                    db,
                    context.employee_uuid,
                    bill_date,
                    context.claim_uuid,
                )
            )

            assert total_after_rejection == baseline

            result = evaluate_claim(db, extraction)

            assert result.decision == "reject"
            assert result.primary_rule_id == "MEAL-04"

        finally:
            db.rollback()



def test_decision_rollback():
    extraction = load_extraction(2)

    with get_session_factory()() as db:
        before = db.scalar(
            select(func.count()).select_from(Decision)
        )

        claim = db.get(
            Claim,
            extraction.claim_context.claim_uuid,
        )

        original_status = claim.status

        try:
            result = evaluate_claim(db, extraction)
            persist_decision(db, extraction, result)

        finally:
            db.rollback()

        after = db.scalar(
            select(func.count()).select_from(Decision)
        )

        assert before == after
        assert claim.status == original_status
