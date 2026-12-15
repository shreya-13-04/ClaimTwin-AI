"""Automated tests for Milestone 6 ClaimTwin read-only Digital Twin simulator."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock
import uuid

import pytest
from sqlalchemy import CheckConstraint, MetaData, create_engine, event, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, sessionmaker

from backend.app import database as db_module
from backend.app.config import get_settings
from backend.app.database import Base, normalize_database_url
from backend.app.models import (
    AuditEvent,
    Bill,
    Claim,
    ClaimHistory,
    Decision,
    Employee,
    PolicyRule,
)
from backend.app.twin import (
    CandidateBillInput,
    CandidateClaimInput,
    ClaimTwinSimulator,
    ComplianceEvaluatorProtocol,
    DecisionEngineInput,
    DecisionEngineOutput,
    EmployeeNotFoundError,
    ReadOnlySimulationError,
    TriggeredRule,
    ensure_readonly_session,
    get_employee_expense_state,
    normalize_category,
    normalize_vendor,
    open_readonly_session,
    to_api_decision,
    to_db_decision_status,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
POLICY_V1_PATH = REPO_ROOT / "data" / "policies" / "reimbursement_policy_v1.json"


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type: JSONB, _compiler: Any, **_kw: Any) -> str:
    """Allow JSONB columns from PostgreSQL ORM models to compile in SQLite unit tests."""
    return "JSON"


def _create_sqlite_test_engine():
    """Create an in-memory SQLite engine with ClaimTwin tables adapted for unit testing."""
    engine = create_engine("sqlite:///:memory:", future=True)

    @event.listens_for(engine, "connect")
    def _register_sqlite_pg_shims(dbapi_conn: Any, _conn_rec: Any) -> None:
        dbapi_conn.create_function("gen_random_uuid", 0, lambda: str(uuid.uuid4()))
        dbapi_conn.create_function(
            "jsonb_typeof",
            1,
            lambda val: "array" if isinstance(json.loads(val), list) else "object",
        )

    sqlite_meta = MetaData()
    for table in Base.metadata.sorted_tables:
        copied = table.to_metadata(sqlite_meta)
        for col in copied.columns:
            if col.server_default is not None:
                default_text = str(getattr(col.server_default, "arg", ""))
                if "::" in default_text:
                    col.server_default = None
        # Replace PG-only jsonb_typeof check constraint for SQLite DDL compatibility.
        copied.constraints = {
            c
            for c in copied.constraints
            if not (isinstance(c, CheckConstraint) and "jsonb_typeof" in str(c.sqltext))
        }

    sqlite_meta.create_all(bind=engine)
    return engine


def _seed_v1_policy_rules(session: Session) -> None:
    """Seed v1 policy rules from data/policies/reimbursement_policy_v1.json."""
    policy = json.loads(POLICY_V1_PATH.read_text(encoding="utf-8"))
    eff_from = date.fromisoformat(policy["effective_from"])
    eff_to = date.fromisoformat(policy["effective_to"]) if policy["effective_to"] else None
    for rule in policy["rules"]:
        session.add(
            PolicyRule(
                rule_id=uuid.uuid4(),
                policy_version=policy["policy_version"],
                rule_number=rule["rule_number"],
                category=rule["category"],
                description=rule["description"],
                rule_text=rule["rule_text"],
                structured_conditions=rule["structured_conditions"],
                effective_from=eff_from,
                effective_to=eff_to,
            )
        )
    session.commit()


def _snapshot_all_tables(session: Session) -> dict[str, list[tuple[Any, ...]]]:
    """Capture complete table contents (every column of every row) to verify zero mutations."""
    return {
        "employees": [
            (r.employee_id, r.employee_code, r.grade, r.department)
            for r in session.scalars(select(Employee).order_by(Employee.employee_id)).all()
        ],
        "claims": [
            (
                r.claim_id,
                r.employee_id,
                r.trip_purpose,
                r.travel_start_date,
                r.travel_end_date,
                r.status,
                r.policy_version,
            )
            for r in session.scalars(select(Claim).order_by(Claim.claim_id)).all()
        ],
        "bills": [
            (
                r.bill_id,
                r.claim_id,
                r.vendor_name,
                r.vendor_normalized,
                r.bill_number,
                r.bill_date,
                Decimal(r.amount),
                r.category,
                r.gst_number,
            )
            for r in session.scalars(select(Bill).order_by(Bill.bill_id)).all()
        ],
        "policy_rules": [
            (r.rule_id, r.policy_version, r.rule_number, r.category, r.effective_from, r.effective_to)
            for r in session.scalars(select(PolicyRule).order_by(PolicyRule.rule_id)).all()
        ],
        "decisions": [
            (r.decision_id, r.claim_id, r.decision, r.reason, tuple(r.rule_ids), r.confidence)
            for r in session.scalars(select(Decision).order_by(Decision.decision_id)).all()
        ],
        "audit_events": [
            (r.event_id, r.claim_id, r.event_type, r.actor)
            for r in session.scalars(select(AuditEvent).order_by(AuditEvent.event_id)).all()
        ],
        "claim_history": [
            (
                r.history_id,
                r.employee_id,
                r.expense_date,
                r.vendor_normalized,
                r.bill_number,
                Decimal(r.amount),
                r.category,
            )
            for r in session.scalars(select(ClaimHistory).order_by(ClaimHistory.history_id)).all()
        ],
    }


@pytest.fixture()
def sqlite_session():
    """Provide a clean SQLite session seeded with v1 policy rules and sample employee."""
    engine = _create_sqlite_test_engine()
    SessionFactory = sessionmaker(bind=engine, expire_on_commit=False)
    with SessionFactory() as session:
        _seed_v1_policy_rules(session)
        emp = Employee(
            employee_id=uuid.uuid4(),
            employee_code="EMP-TWIN-001",
            grade="L3",
            department="Engineering",
        )
        session.add(emp)
        session.commit()

    with SessionFactory() as session:
        yield session, emp, engine

    engine.dispose()


def test_category_vendor_and_decision_vocabulary_mappings() -> None:
    """Singular/plural categories, vendors, and API<->DB decision vocabularies normalize cleanly."""
    assert normalize_category("meal") == "meals"
    assert normalize_category("MEALS") == "meals"
    assert normalize_category("Cab") == "cabs"
    assert normalize_category("cabs") == "cabs"
    assert normalize_category("hotel") == "hotels"
    assert normalize_category("Train") == "trains"
    assert normalize_vendor("  Metro   Food  Services ") == "metro food services"

    assert to_db_decision_status("approve") == "approved"
    assert to_db_decision_status("reject") == "rejected"
    assert to_db_decision_status("needs_more_info") == "needs_more_info"
    assert to_api_decision("approved") == "approve"
    assert to_api_decision("rejected") == "reject"
    assert to_api_decision("needs_more_info") == "needs_more_info"


def test_meal_below_cap_exact_cap_and_above_cap_with_decimal_precision(sqlite_session) -> None:
    """Below-cap, exact-cap, and above-cap meal simulations compute exact Decimal deltas and allowances."""
    session, emp, _engine = sqlite_session

    # Seed an existing approved meal bill of ₹319.86 on 2026-10-12.
    existing_claim = Claim(
        claim_id=uuid.uuid4(),
        employee_id=emp.employee_id,
        trip_purpose="Client workshop",
        travel_start_date=date(2026, 10, 11),
        travel_end_date=date(2026, 10, 13),
        status="approved",
        policy_version="v1",
    )
    session.add(existing_claim)
    session.flush()
    session.add(
        Bill(
            bill_id=uuid.uuid4(),
            claim_id=existing_claim.claim_id,
            vendor_name="Metro Food Services",
            vendor_normalized="metro food services",
            bill_number="INV-BASE-001",
            bill_date=date(2026, 10, 12),
            amount=Decimal("319.86"),
            category="meal",  # singular variant in DB
            gst_number="29SYNTH1001F1Z5",
            raw_extraction={},
        )
    )
    session.commit()

    before_snapshot = _snapshot_all_tables(session)
    simulator = ClaimTwinSimulator()

    # 1. Below-cap: 319.86 + 280.14 = 600.00 (remaining 200.00)
    below_res = simulator.simulate(
        session,
        CandidateClaimInput(
            employee_id=emp.employee_id,
            policy_version="v1",
            trip_purpose="Client workshop",
            travel_start_date=date(2026, 10, 12),
            travel_end_date=date(2026, 10, 12),
            submission_date=date(2026, 10, 13),
            claimed_amount=Decimal("280.14"),
            bills=[
                CandidateBillInput(
                    bill_code="CAND-MEAL-1",
                    vendor_name="GreenLeaf Diner",
                    bill_number="INV-CAND-001",
                    bill_date=date(2026, 10, 12),
                    amount=Decimal("280.14"),
                    category="meals",
                    gst_number="29SYNTH2001F1Z5",
                    extraction_status="complete",
                )
            ],
        ),
    )
    assert below_res.current_state.total_active_amount == Decimal("319.86")
    assert below_res.projected_state.total_active_amount == Decimal("600.00")
    assert below_res.expense_delta.total_amount_delta == Decimal("280.14")
    assert below_res.remaining_allowance.daily_meals[0].remaining_allowance == Decimal("200.00")
    assert below_res.overage == Decimal("0.00")
    assert below_res.projected_decision == "approve"
    assert below_res.projected_db_status == "approved"
    assert below_res.is_authoritative_decision is False
    assert below_res.evaluation_source == "twin_preview_fallback"

    # 2. Exact-cap: 319.86 + 480.14 = 800.00 (remaining 0.00, within_limit=True)
    exact_res = simulator.simulate(
        session,
        CandidateClaimInput(
            employee_id=emp.employee_id,
            policy_version="v1",
            trip_purpose="Client workshop",
            travel_start_date=date(2026, 10, 12),
            travel_end_date=date(2026, 10, 12),
            submission_date=date(2026, 10, 13),
            claimed_amount=Decimal("480.14"),
            bills=[
                CandidateBillInput(
                    bill_code="CAND-MEAL-EXACT",
                    vendor_name="SpiceRoute Kitchen",
                    bill_number="INV-CAND-002",
                    bill_date=date(2026, 10, 12),
                    amount=Decimal("480.14"),
                    category="meal",
                    gst_number="29SYNTH2002F1Z5",
                    extraction_status="complete",
                )
            ],
        ),
    )
    assert exact_res.projected_state.total_active_amount == Decimal("800.00")
    assert isinstance(exact_res.projected_state.total_active_amount, Decimal)
    assert exact_res.remaining_allowance.daily_meals[0].remaining_allowance == Decimal("0.00")
    assert exact_res.remaining_allowance.daily_meals[0].within_limit is True
    assert exact_res.overage == Decimal("0.00")
    assert exact_res.projected_decision == "approve"

    # 3. Above-cap: 319.86 + 480.15 = 800.01 (overage 0.01, reject)
    above_res = simulator.simulate(
        session,
        CandidateClaimInput(
            employee_id=emp.employee_id,
            policy_version="v1",
            trip_purpose="Client workshop",
            travel_start_date=date(2026, 10, 12),
            travel_end_date=date(2026, 10, 12),
            submission_date=date(2026, 10, 13),
            claimed_amount=Decimal("480.15"),
            bills=[
                CandidateBillInput(
                    bill_code="CAND-MEAL-OVER",
                    vendor_name="Deccan Tiffin Co.",
                    bill_number="INV-CAND-003",
                    bill_date=date(2026, 10, 12),
                    amount=Decimal("480.15"),
                    category="meals",
                    gst_number="29SYNTH2003F1Z5",
                    extraction_status="complete",
                )
            ],
        ),
    )
    assert above_res.projected_state.total_active_amount == Decimal("800.01")
    assert above_res.remaining_allowance.daily_meals[0].remaining_allowance == Decimal("0.00")
    assert above_res.remaining_allowance.daily_meals[0].overage == Decimal("0.01")
    assert above_res.overage == Decimal("0.01")
    assert above_res.projected_decision == "reject"
    assert above_res.projected_db_status == "rejected"
    assert any(r.rule_number == "MEAL-04" and r.status == "violated" for r in above_res.triggered_rules)

    assert _snapshot_all_tables(session) == before_snapshot


def test_multiple_candidate_bills_category_normalization_and_rejected_exclusion(sqlite_session) -> None:
    """Multi-bill claims aggregate accurately, normalize categories, and exclude rejected claims."""
    session, emp, _engine = sqlite_session

    # Rejected claim of ₹700.00 must NOT count against the ₹800.00 meal cap.
    rejected_claim = Claim(
        claim_id=uuid.uuid4(),
        employee_id=emp.employee_id,
        trip_purpose="Old rejected trip",
        travel_start_date=date(2026, 10, 14),
        travel_end_date=date(2026, 10, 14),
        status="rejected",
        policy_version="v1",
    )
    # Active submitted claim of ₹200.00 on 2026-10-14.
    active_claim = Claim(
        claim_id=uuid.uuid4(),
        employee_id=emp.employee_id,
        trip_purpose="Partner integration review",
        travel_start_date=date(2026, 10, 14),
        travel_end_date=date(2026, 10, 15),
        status="submitted",
        policy_version="v1",
    )
    session.add_all([rejected_claim, active_claim])
    session.flush()
    session.add_all(
        [
            Bill(
                bill_id=uuid.uuid4(),
                claim_id=rejected_claim.claim_id,
                vendor_name="Saffron Spice Bistro",
                vendor_normalized="saffron spice bistro",
                bill_number="INV-REJ-001",
                bill_date=date(2026, 10, 14),
                amount=Decimal("700.00"),
                category="meals",
                raw_extraction={},
            ),
            Bill(
                bill_id=uuid.uuid4(),
                claim_id=active_claim.claim_id,
                vendor_name="Metro Food Services",
                vendor_normalized="metro food services",
                bill_number="INV-ACT-001",
                bill_date=date(2026, 10, 14),
                amount=Decimal("200.00"),
                category="MEAL",
                raw_extraction={},
            ),
        ]
    )
    # Add historical records that must remain strictly separate from active totals.
    session.add(
        ClaimHistory(
            history_id=uuid.uuid4(),
            employee_id=emp.employee_id,
            expense_date=date(2025, 11, 10),
            vendor="Legacy Bistro",
            vendor_normalized="legacy bistro",
            bill_number="HIST-001",
            amount=Decimal("5000.00"),
            category="meals",
        )
    )
    session.commit()

    simulator = ClaimTwinSimulator()
    result = simulator.simulate(
        session,
        CandidateClaimInput(
            employee_code="EMP-TWIN-001",
            policy_version="v1",
            trip_purpose="Partner integration review",
            travel_start_date=date(2026, 10, 14),
            travel_end_date=date(2026, 10, 15),
            submission_date=date(2026, 10, 16),
            claimed_amount=Decimal("4850.00"),
            bills=[
                CandidateBillInput(
                    bill_code="M-1",
                    vendor_name="GreenLeaf Diner",
                    bill_number="INV-MULTI-1",
                    bill_date=date(2026, 10, 14),
                    amount=Decimal("250.00"),
                    category="meal",
                    extraction_status="complete",
                ),
                CandidateBillInput(
                    bill_code="M-2",
                    vendor_name="SpiceRoute Kitchen",
                    bill_number="INV-MULTI-2",
                    bill_date=date(2026, 10, 14),
                    amount=Decimal("200.00"),
                    category="meals",
                    extraction_status="complete",
                ),
                CandidateBillInput(
                    bill_code="C-1",
                    vendor_name="QuickRide Cabs",
                    bill_number="INV-MULTI-3",
                    bill_date=date(2026, 10, 14),
                    amount=Decimal("400.00"),
                    category="cab",
                    supporting_info={"pickup_time": "22:30", "is_airport_travel": False},
                    extraction_status="complete",
                ),
                CandidateBillInput(
                    bill_code="H-1",
                    vendor_name="Crestline Residency",
                    bill_number="INV-MULTI-4",
                    bill_date=date(2026, 10, 15),
                    amount=Decimal("4000.00"),
                    category="hotel",
                    supporting_info={
                        "check_in_date": "2026-10-14",
                        "check_out_date": "2026-10-15",
                        "nights": 1,
                        "nightly_rate": "4000.00",
                    },
                    extraction_status="complete",
                ),
            ],
        ),
    )

    # Active current amount excludes rejected ₹700 and historical ₹5000.
    assert result.current_state.rejected_claim_count == 1
    assert result.current_state.total_active_amount == Decimal("200.00")
    assert result.current_state.historical_baseline.record_count == 1
    assert result.current_state.historical_baseline.total_amount == Decimal("5000.00")

    # Projected state & deltas across meals (200 + 250 + 200 = 650), cabs (400), hotels (4000).
    assert result.expense_delta.bill_count_delta == 4
    assert result.expense_delta.total_amount_delta == Decimal("4850.00")
    assert result.expense_delta.by_category == {
        "cabs": Decimal("400.00"),
        "hotels": Decimal("4000.00"),
        "meals": Decimal("450.00"),
    }
    assert result.projected_state.category_totals["meals"].total_amount == Decimal("650.00")
    assert result.remaining_allowance.daily_meals[0].projected_amount == Decimal("650.00")
    assert result.remaining_allowance.daily_meals[0].remaining_allowance == Decimal("150.00")
    assert result.remaining_allowance.hotel_stays[0].remaining_without_approval == Decimal("0.00")
    assert result.overage == Decimal("0.00")
    assert result.projected_decision == "approve"


def test_exact_and_near_duplicate_detection_including_intra_submission(sqlite_session) -> None:
    """Exact duplicates reject, while near-duplicates and history matches yield needs_more_info."""
    session, emp, _engine = sqlite_session

    claim = Claim(
        claim_id=uuid.uuid4(),
        employee_id=emp.employee_id,
        trip_purpose="Audit visit",
        travel_start_date=date(2026, 10, 10),
        travel_end_date=date(2026, 10, 12),
        status="approved",
        policy_version="v1",
    )
    session.add(claim)
    session.flush()
    session.add(
        Bill(
            bill_id=uuid.uuid4(),
            claim_id=claim.claim_id,
            vendor_name="Metro Food Services",
            vendor_normalized="metro food services",
            bill_number="INV-DUP-100",
            bill_date=date(2026, 10, 10),
            amount=Decimal("350.00"),
            category="meals",
            raw_extraction={},
        )
    )
    session.add(
        ClaimHistory(
            history_id=uuid.uuid4(),
            employee_id=emp.employee_id,
            expense_date=date(2026, 9, 5),
            vendor="UrbanLink Mobility",
            vendor_normalized="urbanlink mobility",
            bill_number="HIST-CAB-77",
            amount=Decimal("520.00"),
            category="cabs",
        )
    )
    session.commit()

    simulator = ClaimTwinSimulator()

    # 1. Exact DB duplicate -> reject
    exact_db_dup = simulator.simulate(
        session,
        CandidateClaimInput(
            employee_id=emp.employee_id,
            trip_purpose="Audit visit",
            travel_start_date=date(2026, 10, 10),
            travel_end_date=date(2026, 10, 10),
            bills=[
                CandidateBillInput(
                    bill_code="DUP-EXACT",
                    vendor_name="  METRO  Food Services ",
                    bill_number="INV-DUP-100",
                    bill_date=date(2026, 10, 10),
                    amount=Decimal("350.00"),
                    category="meals",
                    extraction_status="complete",
                )
            ],
        ),
    )
    assert any(w.severity == "exact" and w.source == "active_bills" for w in exact_db_dup.duplicate_warnings)
    assert exact_db_dup.projected_decision == "reject"

    # 2. Near-duplicate against DB (same bill_number, different vendor) -> needs_more_info (NOT reject!)
    near_db_dup = simulator.simulate(
        session,
        CandidateClaimInput(
            employee_id=emp.employee_id,
            trip_purpose="Audit visit",
            travel_start_date=date(2026, 10, 10),
            travel_end_date=date(2026, 10, 10),
            bills=[
                CandidateBillInput(
                    bill_code="DUP-NEAR",
                    vendor_name="Different Bistro",
                    bill_number="INV-DUP-100",
                    bill_date=date(2026, 10, 11),
                    amount=Decimal("390.00"),
                    category="meals",
                    extraction_status="complete",
                )
            ],
        ),
    )
    assert any(w.severity == "near_duplicate" and w.source == "active_bills" for w in near_db_dup.duplicate_warnings)
    assert near_db_dup.projected_decision == "needs_more_info"

    # 3. Historical baseline match -> near_duplicate warning + needs_more_info (never auto-reject)
    hist_dup = simulator.simulate(
        session,
        CandidateClaimInput(
            employee_id=emp.employee_id,
            trip_purpose="Airport pickup",
            travel_start_date=date(2026, 9, 5),
            travel_end_date=date(2026, 9, 5),
            bills=[
                CandidateBillInput(
                    bill_code="DUP-HIST",
                    vendor_name="UrbanLink Mobility",
                    bill_number="HIST-CAB-77",
                    bill_date=date(2026, 9, 5),
                    amount=Decimal("520.00"),
                    category="cabs",
                    supporting_info={"is_airport_travel": True},
                    extraction_status="complete",
                )
            ],
        ),
    )
    assert any(w.severity == "near_duplicate" and w.source == "claim_history" for w in hist_dup.duplicate_warnings)
    assert hist_dup.projected_decision == "needs_more_info"

    # 4. Exact duplicate within candidate submission itself -> reject
    intra_dup = simulator.simulate(
        session,
        CandidateClaimInput(
            employee_id=emp.employee_id,
            trip_purpose="Audit visit",
            travel_start_date=date(2026, 10, 18),
            travel_end_date=date(2026, 10, 18),
            bills=[
                CandidateBillInput(
                    bill_code="INTRA-1",
                    vendor_name="Deccan Tiffin Co.",
                    bill_number="INV-INTRA-9",
                    bill_date=date(2026, 10, 18),
                    amount=Decimal("250.00"),
                    category="meals",
                    extraction_status="complete",
                ),
                CandidateBillInput(
                    bill_code="INTRA-2",
                    vendor_name="deccan tiffin co.",
                    bill_number="INV-INTRA-9",
                    bill_date=date(2026, 10, 18),
                    amount=Decimal("250.00"),
                    category="meals",
                    extraction_status="complete",
                ),
            ],
        ),
    )
    assert any(
        w.severity == "exact" and w.source == "candidate_submission"
        for w in intra_dup.duplicate_warnings
    )
    assert intra_dup.projected_decision == "reject"

    # 5. Near-duplicate within candidate submission (same vendor+date, diff amount) -> needs_more_info (NOT reject)
    intra_near = simulator.simulate(
        session,
        CandidateClaimInput(
            employee_id=emp.employee_id,
            trip_purpose="Audit visit",
            travel_start_date=date(2026, 10, 19),
            travel_end_date=date(2026, 10, 19),
            bills=[
                CandidateBillInput(
                    bill_code="NEAR-1",
                    vendor_name="Deccan Tiffin Co.",
                    bill_number="INV-NEAR-1",
                    bill_date=date(2026, 10, 19),
                    amount=Decimal("200.00"),
                    category="meals",
                    extraction_status="complete",
                ),
                CandidateBillInput(
                    bill_code="NEAR-2",
                    vendor_name="Deccan Tiffin Co.",
                    bill_number="INV-NEAR-2",
                    bill_date=date(2026, 10, 19),
                    amount=Decimal("220.00"),
                    category="meals",
                    extraction_status="complete",
                ),
            ],
        ),
    )
    assert any(
        w.severity == "near_duplicate" and w.source == "candidate_submission"
        for w in intra_near.duplicate_warnings
    )
    assert intra_near.projected_decision == "needs_more_info"


def test_hotel_cab_train_and_unsupported_category_preview_guardrails(sqlite_session) -> None:
    """Verify hotel/cab/train policy checks and non-authoritative guardrail for unsupported categories."""
    session, emp, _engine = sqlite_session
    simulator = ClaimTwinSimulator()

    # Hotel above ₹4,000/night with prior_approval_status="none" -> reject + overage
    unapproved_hotel = simulator.simulate(
        session,
        CandidateClaimInput(
            employee_id=emp.employee_id,
            trip_purpose="Client QBR",
            travel_start_date=date(2026, 10, 10),
            travel_end_date=date(2026, 10, 11),
            bills=[
                CandidateBillInput(
                    bill_code="HOT-UNAPP",
                    vendor_name="Deccan Crest Inn",
                    bill_number="INV-HOT-1",
                    bill_date=date(2026, 10, 10),
                    amount=Decimal("5200.00"),
                    category="hotels",
                    supporting_info={
                        "check_in_date": "2026-10-10",
                        "check_out_date": "2026-10-11",
                        "nights": 1,
                        "nightly_rate": "5200.00",
                        "prior_approval_status": "none",
                    },
                    extraction_status="complete",
                )
            ],
        ),
    )
    assert unapproved_hotel.overage == Decimal("1200.00")
    assert unapproved_hotel.projected_decision == "reject"

    # Hotel above ₹4,000/night WITH prior_approval_ref -> provisional approve, 0 overage
    approved_hotel = simulator.simulate(
        session,
        CandidateClaimInput(
            employee_id=emp.employee_id,
            trip_purpose="Client QBR",
            travel_start_date=date(2026, 10, 10),
            travel_end_date=date(2026, 10, 11),
            bills=[
                CandidateBillInput(
                    bill_code="HOT-APP",
                    vendor_name="Deccan Crest Inn",
                    bill_number="INV-HOT-2",
                    bill_date=date(2026, 10, 10),
                    amount=Decimal("4600.00"),
                    category="hotels",
                    supporting_info={
                        "check_in_date": "2026-10-10",
                        "check_out_date": "2026-10-11",
                        "nights": 1,
                        "nightly_rate": "4600.00",
                        "prior_approval_ref": "APR-2026-041",
                    },
                    extraction_status="complete",
                )
            ],
        ),
    )
    assert approved_hotel.overage == Decimal("0.00")
    assert approved_hotel.projected_decision == "approve"
    assert approved_hotel.is_authoritative_decision is False

    # Daytime non-airport cab -> reject
    daytime_cab = simulator.simulate(
        session,
        CandidateClaimInput(
            employee_id=emp.employee_id,
            trip_purpose="Client visit",
            travel_start_date=date(2026, 10, 10),
            travel_end_date=date(2026, 10, 10),
            bills=[
                CandidateBillInput(
                    bill_code="CAB-DAY",
                    vendor_name="QuickRide Cabs",
                    bill_number="INV-CAB-DAY",
                    bill_date=date(2026, 10, 10),
                    amount=Decimal("320.00"),
                    category="cabs",
                    supporting_info={"pickup_time": "14:30", "is_airport_travel": False},
                    extraction_status="complete",
                )
            ],
        ),
    )
    assert daytime_cab.projected_decision == "reject"

    # Out-of-window train -> reject
    out_train = simulator.simulate(
        session,
        CandidateClaimInput(
            employee_id=emp.employee_id,
            trip_purpose="Client visit",
            travel_start_date=date(2026, 10, 10),
            travel_end_date=date(2026, 10, 12),
            bills=[
                CandidateBillInput(
                    bill_code="TRN-OUT",
                    vendor_name="RailConnect Express",
                    bill_number="INV-TRN-OUT",
                    bill_date=date(2026, 10, 25),
                    amount=Decimal("950.00"),
                    category="trains",
                    supporting_info={
                        "ticket_number": "PNR991122",
                        "route": "BLR -> HYD",
                        "ticket_travel_date": "2026-10-25",
                    },
                    extraction_status="complete",
                )
            ],
        ),
    )
    assert out_train.projected_decision == "reject"

    # Unsupported category -> never unconditionally approves (returns needs_more_info)
    unsupported = simulator.simulate(
        session,
        CandidateClaimInput(
            employee_id=emp.employee_id,
            trip_purpose="Client visit",
            travel_start_date=date(2026, 10, 10),
            travel_end_date=date(2026, 10, 10),
            bills=[
                CandidateBillInput(
                    bill_code="FLT-1",
                    vendor_name="Air India",
                    bill_number="INV-FLT-1",
                    bill_date=date(2026, 10, 10),
                    amount=Decimal("6500.00"),
                    category="flights",
                    extraction_status="complete",
                )
            ],
        ),
    )
    assert unsupported.projected_decision == "needs_more_info"
    assert unsupported.is_authoritative_decision is False
    assert unsupported.requires_authoritative_engine is True


def test_missing_and_conflicting_evidence_never_approves(sqlite_session) -> None:
    """Missing fields, GSTIN omission, and claim-bill mismatches trigger needs_more_info."""
    session, emp, _engine = sqlite_session
    simulator = ClaimTwinSimulator()

    # Missing bill_date & vendor_name -> needs_more_info
    missing_res = simulator.simulate(
        session,
        CandidateClaimInput(
            employee_id=emp.employee_id,
            trip_purpose="Client meeting",
            travel_start_date=date(2026, 10, 20),
            travel_end_date=date(2026, 10, 20),
            bills=[
                CandidateBillInput(
                    bill_code="MISS-1",
                    vendor_name=None,
                    bill_number="INV-MISS-1",
                    bill_date=None,
                    amount=Decimal("300.00"),
                    category="meals",
                    extraction_status="incomplete",
                    missing_fields=["vendor_name", "bill_date"],
                )
            ],
        ),
    )
    assert missing_res.projected_decision == "needs_more_info"
    assert missing_res.projected_db_status == "needs_more_info"
    assert len(missing_res.evidence_warnings) >= 2

    # Claimed amount mismatch & missing GSTIN when GST itemized -> needs_more_info
    mismatch_res = simulator.simulate(
        session,
        CandidateClaimInput(
            employee_id=emp.employee_id,
            trip_purpose="Client meeting",
            travel_start_date=date(2026, 10, 20),
            travel_end_date=date(2026, 10, 20),
            claimed_amount=Decimal("450.00"),
            bills=[
                CandidateBillInput(
                    bill_code="MISMATCH-1",
                    vendor_name="GreenLeaf Diner",
                    bill_number="INV-MISMATCH-1",
                    bill_date=date(2026, 10, 20),
                    amount=Decimal("400.00"),
                    category="meals",
                    gst_itemized=True,
                    gst_number=None,
                    extraction_status="complete",
                )
            ],
        ),
    )
    assert mismatch_res.projected_decision == "needs_more_info"
    issue_types = {w.issue_type for w in mismatch_res.evidence_warnings}
    assert "claim_bill_mismatch" in issue_types
    assert "missing_evidence" in issue_types


def test_policy_version_isolation_and_effective_date_filtering(sqlite_session) -> None:
    """Dynamic policy lookup isolates v1 vs v2 rules and respects effective_from/effective_to."""
    session, emp, _engine = sqlite_session

    # Add v2 meal cap of ₹1,200.00 effective from 2026-11-15.
    session.add(
        PolicyRule(
            rule_id=uuid.uuid4(),
            policy_version="v2",
            rule_number="MEAL-01",
            category="meals",
            description="v2 meal daily cap",
            rule_text="v2 daily cap ₹1,200.00",
            structured_conditions={"daily_cap_inr": 1200.00, "currency": "INR"},
            effective_from=date(2026, 11, 15),
            effective_to=None,
        )
    )
    session.commit()

    simulator = ClaimTwinSimulator()
    candidate_1000 = CandidateClaimInput(
        employee_id=emp.employee_id,
        policy_version="v1",
        trip_purpose="QBR",
        travel_start_date=date(2026, 11, 20),
        travel_end_date=date(2026, 11, 20),
        submission_date=date(2026, 11, 21),
        bills=[
            CandidateBillInput(
                bill_code="VER-1",
                vendor_name="Saffron Spice Bistro",
                bill_number="INV-VER-1",
                bill_date=date(2026, 11, 20),
                amount=Decimal("1000.00"),
                category="meals",
                extraction_status="complete",
            )
        ],
    )

    # Under v1 (₹800 cap): ₹1000 is rejected.
    res_v1 = simulator.simulate(session, candidate_1000)
    assert res_v1.current_state.policy_limits.meal_daily_cap_inr == Decimal("800.00")
    assert res_v1.projected_decision == "reject"

    # Under v2 on 2026-11-21 (₹1200 cap): ₹1000 is within limit (remaining ₹200).
    candidate_v2 = candidate_1000.model_copy(update={"policy_version": "v2"})
    res_v2 = simulator.simulate(session, candidate_v2)
    assert res_v2.current_state.policy_limits.meal_daily_cap_inr == Decimal("1200.00")
    assert res_v2.remaining_allowance.daily_meals[0].remaining_allowance == Decimal("200.00")
    assert res_v2.projected_decision == "approve"

    # Under v2 BEFORE effective_from (2026-10-10): must NOT silently fall back to v1!
    res_v2_early = simulator.simulate(session, candidate_v2, reference_date=date(2026, 10, 10))
    assert res_v2_early.current_state.policy_limits.active_rule_numbers == []
    assert res_v2_early.current_state.policy_limits.meal_daily_cap_inr is None
    assert res_v2_early.projected_decision == "needs_more_info"


def test_mock_compliance_evaluator_protocol_cannot_persist(sqlite_session) -> None:
    """Mock evaluator adapter verifies Milestone 5 port contract without DB session access."""
    session, emp, _engine = sqlite_session
    before_snapshot = _snapshot_all_tables(session)
    captured_inputs: list[DecisionEngineInput] = []

    class MockComplianceEvaluator:
        """Test double only — NOT the Milestone 5 deterministic rule engine."""

        def evaluate(self, engine_input: DecisionEngineInput) -> DecisionEngineOutput:
            captured_inputs.append(engine_input)
            assert not hasattr(engine_input, "db")
            assert not hasattr(engine_input, "session")
            return DecisionEngineOutput(
                decision="approve",
                triggered_rules=[
                    TriggeredRule(
                        rule_number="GEN-04",
                        category="general",
                        status="passed",
                        message="Mock evaluator test double passed.",
                    )
                ],
                rationale="Mock evaluator test double decision.",
                evaluation_source="milestone5_engine",
                is_authoritative_decision=True,
                requires_authoritative_engine=False,
                evaluation_disclaimer="Mock evaluator test double.",
            )

    evaluator = MockComplianceEvaluator()
    assert isinstance(evaluator, ComplianceEvaluatorProtocol)

    simulator = ClaimTwinSimulator(evaluator=evaluator)
    result = simulator.simulate(
        session,
        CandidateClaimInput(
            employee_id=emp.employee_id,
            trip_purpose="Workshop",
            travel_start_date=date(2026, 10, 5),
            travel_end_date=date(2026, 10, 5),
            bills=[
                CandidateBillInput(
                    bill_code="MOCK-1",
                    vendor_name="GreenLeaf Diner",
                    bill_number="INV-MOCK-1",
                    bill_date=date(2026, 10, 5),
                    amount=Decimal("250.00"),
                    category="meals",
                    extraction_status="complete",
                )
            ],
        ),
    )

    assert len(captured_inputs) == 1
    assert result.evaluation_source == "milestone5_engine"
    assert result.is_authoritative_decision is True
    assert result.projected_decision == "approve"
    assert _snapshot_all_tables(session) == before_snapshot


def test_readonly_guards_block_autoflush_and_set_postgres_readonly(sqlite_session) -> None:
    """Read-only guards block ORM writes/flushes and issue SET TRANSACTION READ ONLY on Postgres."""
    session, emp, engine = sqlite_session

    # 1. Attempting an ORM add/flush inside ensure_readonly_session raises ReadOnlySimulationError.
    with pytest.raises(ReadOnlySimulationError):
        with ensure_readonly_session(session) as ro_db:
            ro_db.add(
                Employee(
                    employee_code="SHOULD-FAIL",
                    grade="L1",
                    department="Test",
                )
            )
            ro_db.flush()
    session.rollback()

    # 2. open_readonly_session uses a dedicated clean session with autoflush=False.
    with open_readonly_session(engine=engine) as dedicated_ro:
        assert dedicated_ro.autoflush is False
        state = get_employee_expense_state(
            dedicated_ro,
            employee_id=emp.employee_id,
            as_of_date=date(2026, 10, 15),
        )
        assert state.employee_code == "EMP-TWIN-001"

    # 3. Verify PostgreSQL dialect issues SET TRANSACTION READ ONLY before queries.
    mock_pg_session = MagicMock(spec=Session)
    mock_pg_session.new = set()
    mock_pg_session.dirty = set()
    mock_pg_session.deleted = set()
    mock_pg_session.autoflush = True
    mock_pg_session.in_transaction.side_effect = [False, True]
    mock_bind = MagicMock()
    mock_bind.dialect.name = "postgresql"
    mock_pg_session.get_bind.return_value = mock_bind

    with ensure_readonly_session(mock_pg_session):
        assert mock_pg_session.autoflush is False

    executed_sql = [str(call.args[0]) for call in mock_pg_session.execute.call_args_list]
    assert any("SET TRANSACTION READ ONLY" in sql for sql in executed_sql)
    mock_pg_session.rollback.assert_called_once()
    assert mock_pg_session.autoflush is True


def test_missing_employee_raises_not_found(sqlite_session) -> None:
    """Unknown employee_id or employee_code raises EmployeeNotFoundError."""
    session, _emp, _engine = sqlite_session
    simulator = ClaimTwinSimulator()
    with pytest.raises(EmployeeNotFoundError):
        simulator.simulate(
            session,
            CandidateClaimInput(
                employee_code="DOES-NOT-EXIST",
                trip_purpose="Workshop",
                travel_start_date=date(2026, 10, 10),
                travel_end_date=date(2026, 10, 10),
                bills=[
                    CandidateBillInput(
                        vendor_name="GreenLeaf Diner",
                        bill_number="INV-404",
                        bill_date=date(2026, 10, 10),
                        amount=Decimal("100.00"),
                        category="meals",
                    )
                ],
            ),
        )


def _resolve_postgres_test_url() -> str | None:
    explicit_test_url = os.getenv("TEST_DATABASE_URL", "").strip()
    if explicit_test_url:
        return normalize_database_url(explicit_test_url)
    get_settings.cache_clear()
    return db_module.get_configured_database_url()


def test_postgres_readonly_simulation_preserves_database_contents() -> None:
    """Live PostgreSQL read-only verification in an isolated schema (skips if PG unconfigured)."""
    pg_url = _resolve_postgres_test_url()
    if pg_url is None:
        pytest.skip("Neither TEST_DATABASE_URL nor DATABASE_URL is configured for PostgreSQL test.")

    test_schema = f"test_twin_{uuid.uuid4().hex[:8]}"
    admin_engine = create_engine(pg_url, isolation_level="AUTOCOMMIT", future=True)
    with admin_engine.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {test_schema}"))

    scoped_engine = create_engine(pg_url, future=True)

    @event.listens_for(scoped_engine, "connect")
    def _set_search_path(dbapi_conn: Any, _conn_rec: Any) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute(f"SET search_path TO {test_schema}")
        cursor.close()

    try:
        Base.metadata.create_all(bind=scoped_engine)
        SessionFactory = sessionmaker(bind=scoped_engine, expire_on_commit=False)

        emp_id = uuid.uuid4()
        claim_id = uuid.uuid4()
        with SessionFactory() as setup_session:
            _seed_v1_policy_rules(setup_session)
            setup_session.add(
                Employee(
                    employee_id=emp_id,
                    employee_code="PG-TWIN-001",
                    grade="L3",
                    department="Engineering",
                )
            )
            setup_session.flush()
            setup_session.add(
                Claim(
                    claim_id=claim_id,
                    employee_id=emp_id,
                    trip_purpose="PG read-only test",
                    travel_start_date=date(2026, 10, 12),
                    travel_end_date=date(2026, 10, 12),
                    submitted_at=datetime.now(timezone.utc),
                    status="approved",
                    policy_version="v1",
                )
            )
            setup_session.flush()
            setup_session.add(
                Bill(
                    bill_id=uuid.uuid4(),
                    claim_id=claim_id,
                    vendor_name="Metro Food Services",
                    vendor_normalized="metro food services",
                    bill_number="PG-INV-001",
                    bill_date=date(2026, 10, 12),
                    amount=Decimal("450.00"),
                    category="meals",
                    raw_extraction={},
                )
            )
            setup_session.commit()

        with SessionFactory() as verify_session:
            before_snapshot = _snapshot_all_tables(verify_session)

        simulator = ClaimTwinSimulator()
        res = simulator.simulate_with_fresh_session(
            CandidateClaimInput(
                employee_id=emp_id,
                policy_version="v1",
                trip_purpose="PG read-only test",
                travel_start_date=date(2026, 10, 12),
                travel_end_date=date(2026, 10, 12),
                submission_date=date(2026, 10, 13),
                bills=[
                    CandidateBillInput(
                        bill_code="PG-CAND-1",
                        vendor_name="GreenLeaf Diner",
                        bill_number="PG-CAND-INV-1",
                        bill_date=date(2026, 10, 12),
                        amount=Decimal("400.00"),
                        category="meals",
                        extraction_status="complete",
                    )
                ],
            ),
            engine=scoped_engine,
        )

        assert res.projected_state.total_active_amount == Decimal("850.00")
        assert res.overage == Decimal("50.00")
        assert res.projected_decision == "reject"

        with SessionFactory() as verify_session:
            after_snapshot = _snapshot_all_tables(verify_session)
        assert after_snapshot == before_snapshot
    finally:
        scoped_engine.dispose()
        with admin_engine.connect() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {test_schema} CASCADE"))
        admin_engine.dispose()
