"""Tests for ClaimTwin AI Milestone 2 PostgreSQL models, constraints, and DB helpers."""

from datetime import date, datetime, timezone
from decimal import Decimal
import os
from pathlib import Path
from unittest.mock import MagicMock
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.schema import CreateIndex, CreateTable

from backend.app import database as db_module
from backend.app.config import get_settings
from backend.app.database import (
    Base,
    DUPLICATE_BILL_CONSTRAINT_NAME,
    DuplicateBillError,
    get_db,
    is_duplicate_bill_error,
    normalize_database_url,
    persist_bill,
)
from backend.app.models import AuditEvent, Bill, Claim, Decision, Employee, PolicyRule

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_all_expected_tables_registered_in_metadata() -> None:
    """All six compliance tables are registered on SQLAlchemy Base.metadata."""
    expected_tables = {
        "employees",
        "claims",
        "bills",
        "policy_rules",
        "decisions",
        "audit_events",
    }
    assert expected_tables.issubset(set(Base.metadata.tables.keys()))


def test_expected_columns_present_on_models() -> None:
    """Each table contains the exact required columns from Milestone 2."""
    expected_columns = {
        "employees": {"employee_id", "employee_code", "grade", "department", "created_at"},
        "claims": {
            "claim_id",
            "employee_id",
            "trip_purpose",
            "travel_start_date",
            "travel_end_date",
            "submitted_at",
            "status",
            "policy_version",
        },
        "bills": {
            "bill_id",
            "claim_id",
            "vendor_name",
            "vendor_normalized",
            "bill_number",
            "bill_date",
            "amount",
            "category",
            "gst_number",
            "raw_extraction",
        },
        "policy_rules": {
            "rule_id",
            "policy_version",
            "rule_number",
            "category",
            "description",
            "rule_text",
            "structured_conditions",
            "effective_from",
            "effective_to",
        },
        "decisions": {
            "decision_id",
            "claim_id",
            "decision",
            "reason",
            "rule_ids",
            "confidence",
            "created_at",
        },
        "audit_events": {
            "event_id",
            "claim_id",
            "event_type",
            "actor",
            "event_payload",
            "created_at",
        },
    }
    for table_name, columns in expected_columns.items():
        actual_columns = set(Base.metadata.tables[table_name].columns.keys())
        assert actual_columns == columns


def test_foreign_keys_and_relationships() -> None:
    """Foreign keys and ORM relationships link employees, claims, bills, decisions, and audit events."""
    claims_fks = {fk.target_fullname for fk in Claim.__table__.foreign_keys}
    bills_fks = {fk.target_fullname for fk in Bill.__table__.foreign_keys}
    decisions_fks = {fk.target_fullname for fk in Decision.__table__.foreign_keys}
    audit_fks = {fk.target_fullname for fk in AuditEvent.__table__.foreign_keys}

    assert "employees.employee_id" in claims_fks
    assert "claims.claim_id" in bills_fks
    assert "claims.claim_id" in decisions_fks
    assert "claims.claim_id" in audit_fks

    assert "claims" in Employee.__mapper__.relationships
    assert {"employee", "bills", "decisions", "audit_events"}.issubset(
        set(Claim.__mapper__.relationships.keys())
    )
    assert "claim" in Bill.__mapper__.relationships
    assert "claim" in Decision.__mapper__.relationships
    assert "claim" in AuditEvent.__mapper__.relationships


def test_constraints_and_indexes_defined() -> None:
    """Duplicate bill unique constraint, check constraints, and query indexes are declared."""
    bills_constraints = {c.name: c for c in Bill.__table__.constraints if c.name}
    assert DUPLICATE_BILL_CONSTRAINT_NAME in bills_constraints
    dup_cols = [col.name for col in bills_constraints[DUPLICATE_BILL_CONSTRAINT_NAME].columns]
    assert dup_cols == ["vendor_normalized", "bill_number", "bill_date", "amount"]
    assert "ck_bills_non_negative_amount" in bills_constraints

    claims_constraints = {c.name for c in Claim.__table__.constraints if c.name}
    assert {"ck_claims_travel_dates", "ck_claims_valid_status"}.issubset(claims_constraints)

    policy_constraints = {c.name for c in PolicyRule.__table__.constraints if c.name}
    assert {"uq_policy_rules_version_number", "ck_policy_rules_effective_dates"}.issubset(
        policy_constraints
    )

    decision_constraints = {c.name for c in Decision.__table__.constraints if c.name}
    assert {
        "ck_decisions_valid_decision",
        "ck_decisions_rule_ids_array",
        "ck_decisions_confidence_range",
    }.issubset(decision_constraints)

    all_index_names = {
        idx.name
        for table in Base.metadata.tables.values()
        for idx in table.indexes
        if idx.name
    }
    expected_indexes = {
        "idx_claims_employee_submitted_at",
        "idx_claims_employee_travel_dates",
        "idx_claims_status",
        "idx_bills_vendor_bill_number",
        "idx_bills_claim_id",
        "idx_bills_category_bill_date",
        "idx_decisions_claim_created_at",
        "idx_policy_rules_version_category",
        "idx_policy_rules_effective_dates",
        "idx_audit_events_claim_created_at",
        "idx_audit_events_event_type",
    }
    assert expected_indexes.issubset(all_index_names)


def test_postgresql_ddl_compilation() -> None:
    """All ORM tables and indexes compile cleanly for the PostgreSQL dialect."""
    pg_dialect = postgresql.dialect()
    compiled_tables = [
        str(CreateTable(table).compile(dialect=pg_dialect))
        for table in Base.metadata.sorted_tables
    ]
    compiled_indexes = [
        str(CreateIndex(index).compile(dialect=pg_dialect))
        for table in Base.metadata.sorted_tables
        for index in table.indexes
    ]

    full_ddl = "\n".join(compiled_tables + compiled_indexes)
    assert "JSONB" in full_ddl
    assert "NUMERIC(12, 2)" in full_ddl
    assert DUPLICATE_BILL_CONSTRAINT_NAME in full_ddl
    assert "idx_bills_vendor_bill_number" in full_ddl


def test_sql_files_exist_and_contain_expected_definitions() -> None:
    """Schema, index, and daily meal aggregation SQL files exist with expected SQL."""
    schema_sql = (REPO_ROOT / "database" / "schema.sql").read_text(encoding="utf-8")
    indexes_sql = (REPO_ROOT / "database" / "indexes.sql").read_text(encoding="utf-8")
    meal_sql = (
        REPO_ROOT / "database" / "queries" / "daily_meal_aggregation.sql"
    ).read_text(encoding="utf-8")

    for table_name in ("employees", "claims", "bills", "policy_rules", "decisions", "audit_events"):
        assert f"CREATE TABLE IF NOT EXISTS {table_name}" in schema_sql
    assert "uq_bills_duplicate_fingerprint" in schema_sql
    assert "travel_end_date >= travel_start_date" in schema_sql
    assert "amount >= 0" in schema_sql

    assert "idx_claims_employee_submitted_at" in indexes_sql
    assert "idx_bills_vendor_bill_number" in indexes_sql
    assert "idx_decisions_claim_created_at" in indexes_sql
    assert "idx_policy_rules_version_category" in indexes_sql

    assert "GROUP BY" in meal_sql
    assert "SUM(b.amount)" in meal_sql
    assert "LOWER(b.category) IN ('meal', 'meals')" in meal_sql


def test_normalize_database_url_and_missing_config(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """URL normalization selects psycopg 3 and missing DATABASE_URL fails loudly."""
    assert (
        normalize_database_url("postgresql://user:pass@localhost:5432/claimtwin")
        == "postgresql+psycopg://user:pass@localhost:5432/claimtwin"
    )
    assert (
        normalize_database_url("postgresql+psycopg://user:pass@localhost:5432/claimtwin")
        == "postgresql+psycopg://user:pass@localhost:5432/claimtwin"
    )

    # Isolate from both OS env and the repository's .env file.
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(db_module, "engine", None)
    get_settings.cache_clear()
    try:
        assert get_settings().database_url is None
        with pytest.raises(RuntimeError, match="DATABASE_URL"):
            db_module.get_engine()
    finally:
        get_settings.cache_clear()


def test_get_db_lifecycle_closes_and_rolls_back_on_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """get_db yields a session, closes it on normal exit, and rolls back on errors."""
    fake_session = MagicMock()
    monkeypatch.setattr(db_module, "get_session_factory", lambda: (lambda: fake_session))

    gen = get_db()
    yielded = next(gen)
    assert yielded is fake_session
    with pytest.raises(StopIteration):
        next(gen)
    fake_session.close.assert_called_once()
    fake_session.rollback.assert_not_called()

    fake_session_err = MagicMock()
    monkeypatch.setattr(db_module, "get_session_factory", lambda: (lambda: fake_session_err))
    gen_err = get_db()
    next(gen_err)
    with pytest.raises(ValueError):
        gen_err.throw(ValueError("boom"))
    fake_session_err.rollback.assert_called_once()
    fake_session_err.close.assert_called_once()


def test_persist_bill_handles_duplicate_integrity_error() -> None:
    """persist_bill rolls back and raises DuplicateBillError on duplicate constraint violation."""
    mock_session = MagicMock()
    orig = Exception(f'duplicate key value violates unique constraint "{DUPLICATE_BILL_CONSTRAINT_NAME}"')
    orig.sqlstate = "23505"
    integrity_exc = IntegrityError("INSERT INTO bills ...", {}, orig)
    mock_session.commit.side_effect = integrity_exc

    bill = Bill(
        claim_id=uuid.uuid4(),
        vendor_name="Cafe Aroma",
        vendor_normalized="cafe aroma",
        bill_number="INV-1001",
        bill_date=date(2026, 12, 10),
        amount=Decimal("450.00"),
        category="meal",
        raw_extraction={},
    )

    assert is_duplicate_bill_error(integrity_exc) is True
    with pytest.raises(DuplicateBillError) as exc_info:
        persist_bill(mock_session, bill)

    mock_session.add.assert_called_once_with(bill)
    mock_session.rollback.assert_called_once()
    assert exc_info.value.bill_number == "INV-1001"


def _resolve_postgres_test_url() -> str | None:
    """Return TEST_DATABASE_URL or configured DATABASE_URL, or None if neither is set."""
    explicit_test_url = os.getenv("TEST_DATABASE_URL", "").strip()
    if explicit_test_url:
        return normalize_database_url(explicit_test_url)
    get_settings.cache_clear()
    return db_module.get_configured_database_url()


def test_postgres_duplicate_bill_constraints_and_daily_meal_query() -> None:
    """Integration test against live PostgreSQL for duplicate bills, meal SQL, and safe cleanup."""
    pg_url = _resolve_postgres_test_url()
    if pg_url is None:
        pytest.skip("Neither TEST_DATABASE_URL nor DATABASE_URL is configured.")

    pg_engine = create_engine(pg_url, pool_pre_ping=True, future=True)
    SessionFactory = db_module.sessionmaker(bind=pg_engine, expire_on_commit=False)
    meal_sql = (
        REPO_ROOT / "database" / "queries" / "daily_meal_aggregation.sql"
    ).read_text(encoding="utf-8")

    created_employee_id: uuid.UUID | None = None
    created_claim_id: uuid.UUID | None = None

    try:
        Base.metadata.create_all(bind=pg_engine)

        with SessionFactory() as session:
            emp = Employee(
                employee_code=f"EMP-TEST-{uuid.uuid4().hex[:8]}",
                grade="L3",
                department="Engineering",
            )
            session.add(emp)
            session.flush()
            created_employee_id = emp.employee_id

            claim = Claim(
                employee_id=emp.employee_id,
                trip_purpose="Client workshop",
                travel_start_date=date(2026, 12, 1),
                travel_end_date=date(2026, 12, 3),
                submitted_at=datetime.now(timezone.utc),
                status="submitted",
                policy_version="2026.1",
            )
            session.add(claim)
            session.commit()
            created_claim_id = claim.claim_id

            first_bill = Bill(
                claim_id=claim.claim_id,
                vendor_name="Cafe Aroma",
                vendor_normalized="cafe aroma",
                bill_number=f"INV-TEST-{uuid.uuid4().hex[:6]}",
                bill_date=date(2026, 12, 2),
                amount=Decimal("250.00"),
                category="meal",
                raw_extraction={"source": "integration_test"},
            )
            persist_bill(session, first_bill)

            second_meal_bill = Bill(
                claim_id=claim.claim_id,
                vendor_name="Bistro Hub",
                vendor_normalized="bistro hub",
                bill_number=f"INV-TEST-{uuid.uuid4().hex[:6]}",
                bill_date=date(2026, 12, 2),
                amount=Decimal("150.00"),
                category="meal",
                raw_extraction={"source": "integration_test"},
            )
            persist_bill(session, second_meal_bill)

            travel_bill = Bill(
                claim_id=claim.claim_id,
                vendor_name="Metro Cab",
                vendor_normalized="metro cab",
                bill_number=f"TRV-TEST-{uuid.uuid4().hex[:6]}",
                bill_date=date(2026, 12, 2),
                amount=Decimal("1000.00"),
                category="travel",
                raw_extraction={"source": "integration_test"},
            )
            persist_bill(session, travel_bill)

            duplicate_bill = Bill(
                claim_id=claim.claim_id,
                vendor_name="Cafe Aroma Pvt Ltd",
                vendor_normalized="cafe aroma",
                bill_number=first_bill.bill_number,
                bill_date=date(2026, 12, 2),
                amount=Decimal("250.00"),
                category="meal",
                raw_extraction={"source": "duplicate_test"},
            )
            with pytest.raises(DuplicateBillError):
                persist_bill(session, duplicate_bill)

            rows = session.execute(text(meal_sql)).mappings().all()
            matched = [r for r in rows if r["employee_id"] == emp.employee_id]
            assert len(matched) == 1
            assert matched[0]["meal_bill_count"] == 2
            assert matched[0]["total_meal_amount"] == Decimal("400.00")
    finally:
        if created_claim_id is not None or created_employee_id is not None:
            with SessionFactory() as cleanup_session:
                if created_claim_id is not None:
                    cleanup_session.query(Bill).filter(
                        Bill.claim_id == created_claim_id
                    ).delete(synchronize_session=False)
                    cleanup_session.query(Claim).filter(
                        Claim.claim_id == created_claim_id
                    ).delete(synchronize_session=False)
                if created_employee_id is not None:
                    cleanup_session.query(Employee).filter(
                        Employee.employee_id == created_employee_id
                    ).delete(synchronize_session=False)
                cleanup_session.commit()
        pg_engine.dispose()
