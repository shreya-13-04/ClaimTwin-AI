"""Automated tests for Milestone 3 policy, synthetic data, sealed isolation, and loader."""

from datetime import date
from decimal import Decimal
import json
import os
from pathlib import Path
import uuid

import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import sessionmaker

from backend.app.config import get_settings
from backend.app.database import Base, get_configured_database_url, normalize_database_url
from backend.app.models import Claim, ClaimHistory, Employee
from scripts.generate_historical_data import generate_historical_dataset
from scripts.generate_synthetic_claims import (
    DEFAULT_DEV_SEED,
    DEFAULT_SEALED_SEED,
    generate_all,
)
from scripts.load_synthetic_data import (
    load_dev_claims,
    load_historical_records,
    load_policy_rules,
    reset_synthetic_records,
)
from scripts.validate_synthetic_data import load_policy_rule_ids, validate_all

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_seed_reproducibility_in_temp_dirs(tmp_path: Path) -> None:
    """Running generate_all with identical seeds produces identical SHA-256 manifests."""
    run1_syn = tmp_path / "run1" / "synthetic"
    run1_seal = tmp_path / "run1" / "sealed"
    run2_syn = tmp_path / "run2" / "synthetic"
    run2_seal = tmp_path / "run2" / "sealed"

    generate_all(
        synthetic_dir=run1_syn,
        sealed_dir=run1_seal,
        dev_seed=DEFAULT_DEV_SEED,
        sealed_seed=DEFAULT_SEALED_SEED,
    )
    generate_all(
        synthetic_dir=run2_syn,
        sealed_dir=run2_seal,
        dev_seed=DEFAULT_DEV_SEED,
        sealed_seed=DEFAULT_SEALED_SEED,
    )

    m1 = json.loads((run1_seal / "manifest.json").read_text(encoding="utf-8"))
    m2 = json.loads((run2_seal / "manifest.json").read_text(encoding="utf-8"))
    assert m1["sha256_hashes"] == m2["sha256_hashes"]
    assert (run1_syn / "dev" / "dev_labels.json").read_text(encoding="utf-8") == (
        run2_syn / "dev" / "dev_labels.json"
    ).read_text(encoding="utf-8")


def test_generated_datasets_validation_and_tamper_detection(tmp_path: Path) -> None:
    """Validator passes on generated datasets and detects sealed file tampering."""
    syn_dir = tmp_path / "synthetic"
    seal_dir = tmp_path / "sealed"
    generate_all(synthetic_dir=syn_dir, sealed_dir=seal_dir)
    generate_historical_dataset(
        output_dir=syn_dir / "historical",
        count=150,
        batch_size=50,
        quiet=True,
    )

    report = validate_all(
        synthetic_dir=syn_dir,
        sealed_dir=seal_dir,
        expected_dev_count=70,
        min_sealed_count=30,
        expected_historical_count=150,
        verify_reproducibility=False,
    )
    assert report["status"] == "passed"
    assert report["dev"]["claim_count"] == 70
    assert report["sealed"]["claim_count"] >= 30
    assert report["historical"]["record_count"] == 150
    assert set(report["dev"]["category_counts"].keys()) == {"meals", "cabs", "hotels", "trains"}
    assert set(report["dev"]["decision_counts"].keys()) == {"approve", "reject", "needs_more_info"}
    assert report["dev"]["edge_case_counts"]["duplicate_exact"] >= 1
    assert report["dev"]["edge_case_counts"]["near_duplicate"] >= 1
    assert report["dev"]["edge_case_counts"]["missing_info"] >= 1
    assert report["dev"]["edge_case_counts"]["ambiguous_info"] >= 1

    # Missing fields must remain null rather than fabricated in incomplete extractions.
    incomplete_files = [
        json.loads(p.read_text(encoding="utf-8"))
        for p in sorted((syn_dir / "claims" / "extraction_records").glob("*.json"))
    ]
    incomplete = [r for r in incomplete_files if r["extraction_status"] == "incomplete"]
    assert len(incomplete) > 0
    assert any(r["date"] is None or r["amount"] is None or r["vendor"] is None or r["gst_number"] is None for r in incomplete)

    # Tampering with a sealed file must fail SHA-256 verification.
    sample_form = next((seal_dir / "claim_forms").glob("*.json"))
    sample_form.write_text(sample_form.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    tampered_report = validate_all(
        synthetic_dir=syn_dir,
        sealed_dir=seal_dir,
        expected_dev_count=70,
        min_sealed_count=30,
        expected_historical_count=150,
        verify_reproducibility=False,
    )
    assert tampered_report["status"] == "failed"
    assert any("SHA-256 mismatch" in err for err in tampered_report["errors"])


def test_policy_rules_alignment_and_backend_sealed_isolation() -> None:
    """Policy JSON matches Markdown rules and backend code never references sealed labels."""
    rule_ids = load_policy_rule_ids(
        REPO_ROOT / "data" / "policies" / "reimbursement_policy_v1.json",
        REPO_ROOT / "data" / "policies" / "reimbursement_policy_v1.md",
    )
    assert {"MEAL-01", "CAB-01", "HOTEL-01", "TRAIN-01", "GEN-01"}.issubset(rule_ids)

    backend_py_files = list((REPO_ROOT / "backend").rglob("*.py"))
    for py_file in backend_py_files:
        text = py_file.read_text(encoding="utf-8")
        assert "sealed_labels" not in text
        assert "sealed/labels" not in text
        assert "sealed\\labels" not in text


def test_claim_history_model_constraints_and_indexes() -> None:
    """ClaimHistory table defines required columns, constraints, and analytical indexes."""
    expected_cols = {
        "history_id",
        "employee_id",
        "expense_date",
        "vendor",
        "vendor_normalized",
        "bill_number",
        "amount",
        "category",
        "source_claim_id",
        "created_at",
    }
    assert set(ClaimHistory.__table__.columns.keys()) == expected_cols
    constraints = {c.name for c in ClaimHistory.__table__.constraints if c.name}
    assert "ck_claim_history_non_negative_amount" in constraints
    indexes = {idx.name for idx in ClaimHistory.__table__.indexes if idx.name}
    assert {
        "idx_claim_history_employee_date",
        "idx_claim_history_bill_lookup",
        "idx_claim_history_category_date",
    }.issubset(indexes)


def test_batch_loading_duplicate_handling_and_safe_reset(tmp_path: Path) -> None:
    """Batch loader inserts dev claims + history, handles duplicates/incomplete bills, and resets safely."""
    explicit_url = os.getenv("TEST_DATABASE_URL", "").strip()
    if explicit_url:
        pg_url = normalize_database_url(explicit_url)
    else:
        get_settings.cache_clear()
        pg_url = get_configured_database_url()

    if pg_url is None:
        pytest.skip("Neither TEST_DATABASE_URL nor DATABASE_URL is configured for PostgreSQL loader test.")

    syn_dir = tmp_path / "synthetic"
    seal_dir = tmp_path / "sealed"
    generate_all(synthetic_dir=syn_dir, sealed_dir=seal_dir)
    generate_historical_dataset(
        output_dir=syn_dir / "historical",
        count=120,
        batch_size=50,
        quiet=True,
    )

    test_schema = f"test_loader_{uuid.uuid4().hex[:8]}"
    admin_engine = create_engine(pg_url, isolation_level="AUTOCOMMIT", future=True)
    with admin_engine.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {test_schema}"))

    scoped_engine = create_engine(pg_url, future=True)

    @event.listens_for(scoped_engine, "connect")
    def _set_search_path(dbapi_conn, _connection_record) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute(f"SET search_path TO {test_schema}")
        cursor.close()

    try:
        Base.metadata.create_all(bind=scoped_engine)
        SessionFactory = sessionmaker(bind=scoped_engine, expire_on_commit=False)

        # Create an unrelated non-synthetic employee & claim that must survive reset.
        unrelated_emp_id = uuid.uuid4()
        unrelated_claim_id = uuid.uuid4()
        with SessionFactory() as session:
            session.add(
                Employee(
                    employee_id=unrelated_emp_id,
                    employee_code="REAL-UNRELATED-001",
                    grade="M1",
                    department="Legal",
                )
            )
            session.flush()
            session.add(
                Claim(
                    claim_id=unrelated_claim_id,
                    employee_id=unrelated_emp_id,
                    trip_purpose="Board meeting",
                    travel_start_date=date(2026, 9, 1),
                    travel_end_date=date(2026, 9, 2),
                    status="approved",
                    policy_version="custom-0",
                )
            )
            session.commit()

        with SessionFactory() as session:
            policy_stats = load_policy_rules(
                session, REPO_ROOT / "data" / "policies" / "reimbursement_policy_v1.json"
            )
            claim_stats = load_dev_claims(session, syn_dir)

        hist_stats = load_historical_records(
            scoped_engine,
            syn_dir / "historical" / "claim_history.jsonl",
            batch_size=40,
        )

        assert policy_stats["inserted"] == 20
        assert claim_stats["claims"]["inserted"] == 70
        assert claim_stats["bills"]["skipped_duplicate"] >= 3
        assert claim_stats["bills"]["skipped_incomplete"] >= 1
        assert hist_stats["inserted"] == 120

        # Reset must remove synthetic rows while preserving unrelated data.
        reset_counts = reset_synthetic_records(scoped_engine)
        assert reset_counts["claims"] == 70
        assert reset_counts["claim_history"] == 120
        assert reset_counts["policy_rules"] == 20

        with SessionFactory() as session:
            remaining_emps = list(session.scalars(select(Employee.employee_code)))
            remaining_claims = list(session.scalars(select(Claim.claim_id)))
            remaining_history = list(session.scalars(select(ClaimHistory.history_id)))
            assert remaining_emps == ["REAL-UNRELATED-001"]
            assert remaining_claims == [unrelated_claim_id]
            assert remaining_history == []
    finally:
        scoped_engine.dispose()
        with admin_engine.connect() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {test_schema} CASCADE"))
        admin_engine.dispose()


def test_repo_generated_datasets_and_50k_history_present() -> None:
    """Repository synthetic, sealed, and 50,000-record historical datasets pass validation."""
    report = validate_all(
        synthetic_dir=REPO_ROOT / "data" / "synthetic",
        sealed_dir=REPO_ROOT / "data" / "sealed",
        expected_dev_count=70,
        min_sealed_count=30,
        expected_historical_count=50_000,
        verify_reproducibility=False,
    )
    assert report["status"] == "passed", report["errors"]
    assert report["historical"]["record_count"] == 50_000
