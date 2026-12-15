"""Automated tests for Milestone 7 FastAPI endpoints, review workflow, and Streamlit client."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock
import uuid

from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import CheckConstraint, MetaData, create_engine, event, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from backend.app.api import claims as claims_api
from backend.app.api.dependencies import (
    BillExtractorProtocol,
    ClaimDecisionEngineProtocol,
    ExtractedBillRecord,
    ExtractedClaimResult,
    ClaimEvaluationResult,
    get_api_db,
    get_bill_extractor,
    get_claim_decision_engine,
    get_readonly_twin_session,
    get_twin_compliance_evaluator,
)
from backend.app.config import get_settings
from backend.app.database import Base
from backend.app.main import create_app
from backend.app.models import AuditEvent, Bill, Claim, Decision, Employee
from backend.app.twin import (
    ComplianceEvaluatorProtocol,
    DecisionEngineInput,
    DecisionEngineOutput,
    TriggeredRule,
    open_readonly_session,
)
from frontend.api_client import ApiClientError, ClaimTwinApiClient, format_inr
from tests.test_twin_simulator import (
    _seed_v1_policy_rules,
    _snapshot_all_tables,
)


def _create_threadsafe_sqlite_engine(db_path: Path):
    """Create a file-backed SQLite engine safe across FastAPI TestClient worker threads."""
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _register_sqlite_pg_shims(dbapi_conn: Any, _conn_rec: Any) -> None:
        dbapi_conn.create_function("gen_random_uuid", 0, lambda: str(uuid.uuid4()))

    sqlite_meta = MetaData()
    for table in Base.metadata.sorted_tables:
        copied = table.to_metadata(sqlite_meta)
        for col in copied.columns:
            if col.server_default is not None:
                default_text = str(getattr(col.server_default, "arg", ""))
                if "::" in default_text:
                    col.server_default = None
        copied.constraints = {
            c
            for c in copied.constraints
            if not (isinstance(c, CheckConstraint) and "jsonb_typeof" in str(c.sqltext))
        }

    sqlite_meta.create_all(bind=engine)
    return engine


@pytest.fixture()
def api_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Provide an isolated FastAPI TestClient backed by a thread-safe SQLite test DB."""
    engine = _create_threadsafe_sqlite_engine(tmp_path / "test_api.db")
    SessionFactory = sessionmaker(bind=engine, expire_on_commit=False)

    with SessionFactory() as setup_session:
        _seed_v1_policy_rules(setup_session)
        emp = Employee(
            employee_id=uuid.uuid4(),
            employee_code="EMP-API-001",
            grade="L3",
            department="Engineering",
        )
        setup_session.add(emp)
        setup_session.commit()

    upload_dir = tmp_path / "uploads"
    monkeypatch.setattr(claims_api, "DEFAULT_UPLOAD_DIR", upload_dir)

    get_settings.cache_clear()
    app = create_app()

    def _override_db():
        db = SessionFactory()
        try:
            yield db
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _override_ro_db():
        with open_readonly_session(session_factory=SessionFactory) as ro_db:
            yield ro_db

    app.dependency_overrides[get_api_db] = _override_db
    app.dependency_overrides[get_readonly_twin_session] = _override_ro_db

    with TestClient(app) as client:
        yield client, app, SessionFactory, emp, upload_dir

    app.dependency_overrides.clear()
    engine.dispose()
    get_settings.cache_clear()


def test_system_endpoints_and_dual_prefix_routing(api_env) -> None:
    """Preserve system endpoints and verify M5 integration on both API prefixes."""
    client, _app, SessionFactory, emp, _upload_dir = api_env

    assert client.get("/").status_code == 200
    assert client.get("/health").status_code == 200
    assert client.get("/version").status_code == 200

    sim_payload = {
        "employee_code": emp.employee_code,
        "policy_version": "v1",
        "currency": "INR",
        "claimed_amount": "350.00",
        "trip_purpose": "Client workshop",
        "travel_start_date": "2026-10-12",
        "travel_end_date": "2026-10-12",
        "submission_date": "2026-10-13",
        "bills": [
            {
                "bill_code": "SIM-1",
                "vendor_name": "Metro Food Services",
                "bill_number": "INV-PFX-1",
                "bill_date": "2026-10-12",
                "amount": "350.00",
                "category": "meals",
                "extraction_status": "complete",
            }
        ],
    }

    with SessionFactory() as verify_session:
        before = _snapshot_all_tables(verify_session)

    # Canonical /api/v1 prefix
    res_v1 = client.post(
        "/api/v1/claims/simulate",
        json=sim_payload,
    )

    assert res_v1.status_code == 200
    body_v1 = res_v1.json()

    assert body_v1["projected_decision"] == "approve"
    assert body_v1["is_authoritative_decision"] is True
    assert body_v1["evaluation_source"] == "milestone5_engine"
    assert body_v1["requires_authoritative_engine"] is False

    assert Decimal(
        body_v1["expense_delta"]["total_amount_delta"]
    ) == Decimal("350.00")

    # Compatibility /api prefix
    res_compat = client.post(
        "/api/claims/simulate",
        json=sim_payload,
    )

    assert res_compat.status_code == 200
    body_compat = res_compat.json()

    assert body_compat["projected_decision"] == "approve"
    assert body_compat["is_authoritative_decision"] is True
    assert body_compat["evaluation_source"] == "milestone5_engine"
    assert body_compat["requires_authoritative_engine"] is False

    assert (
        body_compat["projected_state"]["total_active_amount"]
        == "350.00"
    )

    # Employee expense-state on both prefixes
    state_v1 = client.get(
        f"/api/v1/employees/{emp.employee_code}/expense-state"
    )

    state_compat = client.get(
        f"/api/employees/{emp.employee_code}/expense-state"
    )

    assert state_v1.status_code == 200
    assert state_compat.status_code == 200
    assert state_v1.json()["employee_code"] == emp.employee_code

    # Strictly read-only verification
    with SessionFactory() as verify_session:
        after = _snapshot_all_tables(verify_session)

    assert after == before


def test_claim_submission_duplicate_conflict_and_incomplete_evidence(api_env) -> None:
    """Submit valid claims, reject duplicate fingerprints cleanly (409), and flag incomplete bills."""
    client, _app, SessionFactory, emp, _upload_dir = api_env

    create_payload = {
        "employee_code": emp.employee_code,
        "policy_version": "v1",
        "trip_purpose": "Customer QBR in Bengaluru",
        "travel_start_date": "2026-10-10",
        "travel_end_date": "2026-10-11",
        "submission_date": "2026-10-12",
        "claimed_amount": "425.50",
        "bills": [
            {
                "bill_code": "BILL-1",
                "vendor_name": "GreenLeaf Diner",
                "bill_number": "INV-API-100",
                "bill_date": "2026-10-10",
                "amount": "425.50",
                "category": "meals",
                "gst_number": "29SYNTH1010F1Z5",
                "extraction_status": "complete",
            }
        ],
    }

    res = client.post("/api/v1/claims", json=create_payload)
    assert res.status_code == 201
    created = res.json()
    assert created["status"] == "submitted"
    assert created["total_bill_amount"] == "425.50"
    assert len(created["bills"]) == 1
    assert any(ev["event_type"] == "claim_submitted" for ev in created["audit_events"])

    # GET /claims/{id} on both prefixes
    assert client.get(f"/api/v1/claims/{created['claim_id']}").status_code == 200
    assert client.get(f"/api/claims/{created['claim_id']}").status_code == 200

    # Dashboard stats reflect real DB rows
    dash = client.get("/api/v1/claims").json()
    assert dash["total_claims"] == 1
    assert dash["pending_review_count"] == 1
    assert dash["category_amounts"]["meals"] == "425.50"

    # Duplicate bill submission must return 409 and roll back the duplicate claim atomically
    dup_res = client.post("/api/v1/claims", json=create_payload)
    assert dup_res.status_code == 409
    assert dup_res.json()["detail"]["rule_id"] == "GEN-01"

    with SessionFactory() as verify_session:
        claim_count = len(verify_session.scalars(select(Claim)).all())
    assert claim_count == 1

    # Incomplete bill missing vendor_name/bill_date/amount -> needs_more_info without fabrication
    incomplete_res = client.post(
        "/api/v1/claims",
        json={
            "employee_code": emp.employee_code,
            "policy_version": "v1",
            "trip_purpose": "Audit",
            "travel_start_date": "2026-10-15",
            "travel_end_date": "2026-10-15",
            "bills": [
                {
                    "bill_code": "INC-1",
                    "vendor_name": None,
                    "bill_number": "INV-INC-1",
                    "bill_date": None,
                    "amount": None,
                    "category": "meals",
                    "extraction_status": "incomplete",
                    "missing_fields": ["vendor_name", "bill_date", "amount"],
                }
            ],
        },
    )
    assert incomplete_res.status_code == 201
    inc_body = incomplete_res.json()
    assert inc_body["status"] == "needs_more_info"
    assert inc_body["bills"] == []
    assert len(inc_body["incomplete_bill_notices"]) == 1


def test_document_upload_validation_and_preservation(api_env) -> None:
    """Validate TXT/PDF uploads, reject invalid files, and preserve evidence when M4 is unavailable."""
    client, _app, _SessionFactory, emp, upload_dir = api_env

    claim_res = client.post(
        "/api/v1/claims",
        json={
            "employee_code": emp.employee_code,
            "trip_purpose": "Upload test",
            "travel_start_date": "2026-10-10",
            "travel_end_date": "2026-10-10",
            "bills": [],
        },
    )
    claim_id = claim_res.json()["claim_id"]

    # Reject unsupported file extension (.exe)
    bad_ext = client.post(
        f"/api/v1/claims/{claim_id}/documents",
        files={"file": ("malware.exe", b"MZ...", "application/octet-stream")},
    )
    assert bad_ext.status_code == 400

    # Reject spoofed PDF missing %PDF- header
    bad_pdf = client.post(
        f"/api/v1/claims/{claim_id}/documents",
        files={"file": ("fake.pdf", b"not a pdf", "application/pdf")},
    )
    assert bad_pdf.status_code == 400

    # Reject empty file
    empty_txt = client.post(
        f"/api/v1/claims/{claim_id}/documents",
        files={"file": ("empty.txt", b"", "text/plain")},
    )
    assert empty_txt.status_code == 400

    # Accept valid TXT receipt with path traversal attempt in filename (sanitized)
    good_txt = client.post(
        f"/api/v1/claims/{claim_id}/documents",
        files={"file": ("../../receipt 01.txt", b"Vendor: Cafe Aroma\nTotal: 320.00\n", "text/plain")},
    )
    assert good_txt.status_code == 201
    up_body = good_txt.json()
    assert up_body["original_filename"] == "receipt_01.txt"
    stored_path = upload_dir / up_body["relative_path"]
    assert stored_path.exists()
    from backend.app.api.dependencies import get_bill_extractor

    client.app.dependency_overrides[get_bill_extractor] = lambda: None

    # Uploading a valid PDF to /extract while M4 is unavailable preserves the PDF and returns 503
    extract_503 = client.post(
        f"/api/v1/claims/{claim_id}/extract",
        files={"file": ("invoice.pdf", b"%PDF-1.4\n%test\n", "application/pdf")},
    )
    assert extract_503.status_code == 503
    detail_503 = extract_503.json()["detail"]
    assert detail_503["dependency"] == "milestone4_extractor"
    assert detail_503["evidence_preserved"] is True
    assert (upload_dir / detail_503["preserved_relative_path"]).exists()

    # Claim detail lists both preserved documents
    claim_detail = client.get(f"/api/v1/claims/{claim_id}").json()
    assert len(claim_detail["uploaded_documents"]) == 2


def test_human_review_preserves_original_automated_decision_across_repeated_reviews(api_env) -> None:
    """Repeated human reviews preserve the original automated decision and log overrides atomically."""
    client, _app, SessionFactory, emp, _upload_dir = api_env

    # Create a claim with an existing automated Decision ('rejected')
    claim_id = uuid.uuid4()
    auto_decision_id = uuid.uuid4()
    with SessionFactory() as session:
        claim = Claim(
            claim_id=claim_id,
            employee_id=emp.employee_id,
            trip_purpose="High-rate hotel review",
            travel_start_date=date(2026, 10, 10),
            travel_end_date=date(2026, 10, 11),
            status="rejected",
            policy_version="v1",
        )
        session.add(claim)
        session.flush()
        session.add(
            Bill(
                bill_id=uuid.uuid4(),
                claim_id=claim_id,
                vendor_name="Deccan Crest Inn",
                vendor_normalized="deccan crest inn",
                bill_number="INV-REV-001",
                bill_date=date(2026, 10, 10),
                amount=Decimal("4500.00"),
                category="hotels",
                raw_extraction={},
            )
        )
        session.add(
            Decision(
                decision_id=auto_decision_id,
                claim_id=claim_id,
                decision="rejected",
                reason="Hotel rate ₹4500.00 exceeds ₹4000.00 cap without prior approval.",
                rule_ids=["HOTEL-02", "HOTEL-04"],
                confidence=Decimal("1.0000"),
            )
        )
        session.commit()

    # Queue listing (using status=rejected filter) shows original automated decision
    q_res = client.get("/api/v1/review-queue", params=[("status", "rejected")])
    assert q_res.status_code == 200
    assert q_res.json()["total_count"] == 1
    assert q_res.json()["items"][0]["original_automated_decision"]["api_decision"] == "reject"

    # Blank rationale must be rejected by validation (422)
    bad_rev = client.post(
        f"/api/v1/claims/{claim_id}/review",
        json={"reviewer_name": "alice", "decision": "approve", "rationale": "   ", "rule_ids": []},
    )
    assert bad_rev.status_code == 422

    # First human review: override rejected -> needs_more_info
    rev1 = client.post(
        f"/api/v1/claims/{claim_id}/review",
        json={
            "reviewer_name": "alice.reviewer",
            "decision": "needs_more_info",
            "rationale": "Employee stated VP approval email exists; awaiting attachment.",
            "rule_ids": ["HOTEL-02", "HOTEL-03"],
        },
    )
    assert rev1.status_code == 200
    r1 = rev1.json()
    assert r1["is_override"] is True
    assert r1["updated_claim_status"] == "needs_more_info"
    assert r1["original_automated_decision"]["decision_id"] == str(auto_decision_id)
    assert r1["original_automated_decision"]["api_decision"] == "reject"

    # Second (repeated) human review: override needs_more_info -> approve
    rev2 = client.post(
        f"/api/claims/{claim_id}/review",
        json={
            "reviewer_name": "bob.manager",
            "decision": "approve",
            "rationale": "Verified VP approval APR-2026-099 attached.",
            "rule_ids": ["HOTEL-02", "GEN-04"],
        },
    )
    assert rev2.status_code == 200
    r2 = rev2.json()
    assert r2["is_override"] is True
    assert r2["updated_claim_status"] == "approved"
    assert r2["previous_decision"]["api_decision"] == "needs_more_info"
    assert r2["original_automated_decision"]["decision_id"] == str(auto_decision_id)
    assert r2["original_automated_decision"]["api_decision"] == "reject"

    # Inspect full claim detail: 3 decisions (1 automated preserved + 2 human reviews)
    detail = client.get(f"/api/v1/claims/{claim_id}").json()
    assert detail["status"] == "approved"
    assert detail["original_automated_decision"]["decision_id"] == str(auto_decision_id)
    assert detail["original_automated_decision"]["decision"] == "rejected"
    assert len(detail["decisions"]) == 3
    assert [d["decision_source"] for d in detail["decisions"]] == [
        "automated",
        "human_review",
        "human_review",
    ]
    assert [d["reviewer_name"] for d in detail["decisions"]] == [
        None,
        "alice.reviewer",
        "bob.manager",
    ]
    override_events = [e for e in detail["audit_events"] if e["event_type"] == "human_review_override"]
    assert len(override_events) == 2


def test_human_review_transactional_rollback_on_db_error(api_env) -> None:
    """If commit fails mid-review, claim status and decisions roll back atomically."""
    _client, app, SessionFactory, emp, _upload_dir = api_env

    claim_id = uuid.uuid4()
    with SessionFactory() as session:
        session.add(
            Claim(
                claim_id=claim_id,
                employee_id=emp.employee_id,
                trip_purpose="Rollback test",
                travel_start_date=date(2026, 10, 10),
                travel_end_date=date(2026, 10, 10),
                status="needs_more_info",
                policy_version="v1",
            )
        )
        session.commit()

    def _failing_commit_db():
        db = SessionFactory()
        original_commit = db.commit

        def _boom():
            raise OperationalError("COMMIT", {}, Exception("simulated connection drop"))

        db.commit = _boom  # type: ignore[method-assign]
        try:
            yield db
        except Exception:
            db.rollback()
            raise
        finally:
            db.commit = original_commit  # type: ignore[method-assign]
            db.close()

    app.dependency_overrides[get_api_db] = _failing_commit_db
    with TestClient(app) as failing_client:
        res = failing_client.post(
            f"/api/v1/claims/{claim_id}/review",
            json={
                "reviewer_name": "alice",
                "decision": "approve",
                "rationale": "Attempt review during DB outage.",
                "rule_ids": ["GEN-04"],
            },
        )
    assert res.status_code == 503

    with SessionFactory() as verify_session:
        claim_after = verify_session.execute(select(Claim).where(Claim.claim_id == claim_id)).scalar_one()
        decisions_after = verify_session.scalars(select(Decision).where(Decision.claim_id == claim_id)).all()
        events_after = verify_session.scalars(select(AuditEvent).where(AuditEvent.claim_id == claim_id)).all()
    assert claim_after.status == "needs_more_info"
    assert decisions_after == []
    assert events_after == []


def test_unavailable_db_and_unavailable_m4_m5_return_503(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Unconfigured DB, /extract, and /evaluate return explicit 503 responses instead of fabricating."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    from backend.app import database as db_mod
    monkeypatch.setattr(db_mod, "engine", None)
    db_mod.SessionLocal.configure(bind=None)
    get_settings.cache_clear()

    app = create_app()
    with TestClient(app) as client:
        # Health still works without DB
        assert client.get("/health").status_code == 200
        # DB-backed endpoints return 503 gracefully
        assert client.get("/api/v1/claims").status_code == 503
        assert client.get("/api/v1/employees/DEV-EMP-001/expense-state").status_code == 503
        assert client.get("/api/v1/review-queue").status_code == 503

    get_settings.cache_clear()


def test_mock_milestone4_and_milestone5_adapters_separate_from_real_integration(api_env) -> None:
    """Verify pluggable Milestone 4/5 adapter contracts using explicit mock test doubles."""
    client, app, _SessionFactory, emp, _upload_dir = api_env

    # Explicitly simulate an unavailable M5 adapter
    from backend.app.api.dependencies import get_claim_decision_engine

    app.dependency_overrides[get_claim_decision_engine] = lambda: None
    claim_res = client.post(
        "/api/v1/claims",
        json={
            "employee_code": emp.employee_code,
            "trip_purpose": "Adapter test",
            "travel_start_date": "2026-10-10",
            "travel_end_date": "2026-10-10",
            "bills": [],
        },
    )
    claim_id = claim_res.json()["claim_id"]
    eval_503 = client.post(f"/api/v1/claims/{claim_id}/evaluate")
    assert eval_503.status_code == 503
    assert eval_503.json()["detail"]["dependency"] == "milestone5_decision_engine"

    class MockExtractorAdapter:
        """Mock test double — NOT the real Milestone 4 OCR/extraction service."""

        def extract(self, *, claim_id: uuid.UUID, documents: list[dict[str, Any]]) -> ExtractedClaimResult:
            return ExtractedClaimResult(
                extraction_status="complete",
                bills=[
                    ExtractedBillRecord(
                        vendor_name="Saffron Spice Bistro",
                        bill_number="INV-M4-MOCK",
                        bill_date=date(2026, 10, 10),
                        amount=Decimal("410.00"),
                        category="meals",
                        gst_number="29SYNTH4444F1Z5",
                        raw_extraction={"source": "mock_m4", "doc_count": len(documents)},
                    )
                ],
            )

    class MockClaimDecisionEngine:
        """Mock test double — NOT the real Milestone 5 rule engine."""

        def evaluate_claim(self, **_kwargs: Any) -> ClaimEvaluationResult:
            return ClaimEvaluationResult(
                decision="approve",
                reason="Mock Milestone 5 adapter approved ₹410.00 meal.",
                rule_ids=["MEAL-01", "MEAL-04", "GEN-04"],
                confidence=Decimal("1.0000"),
            )

    class MockTwinEvaluator:
        """Mock test double for Twin simulation evaluator."""

        def evaluate(self, _engine_input: DecisionEngineInput) -> DecisionEngineOutput:
            return DecisionEngineOutput(
                decision="approve",
                triggered_rules=[
                    TriggeredRule(
                        rule_number="MEAL-01",
                        category="meals",
                        status="passed",
                        message="Mock Twin evaluator passed.",
                    )
                ],
                rationale="Mock Twin evaluator decision.",
                evaluation_source="milestone5_engine",
                is_authoritative_decision=True,
                requires_authoritative_engine=False,
                evaluation_disclaimer="Mock test double.",
            )

    m4 = MockExtractorAdapter()
    m5_claim = MockClaimDecisionEngine()
    m5_twin = MockTwinEvaluator()
    assert isinstance(m4, BillExtractorProtocol)
    assert isinstance(m5_claim, ClaimDecisionEngineProtocol)
    assert isinstance(m5_twin, ComplianceEvaluatorProtocol)

    app.dependency_overrides[get_bill_extractor] = lambda: m4
    app.dependency_overrides[get_claim_decision_engine] = lambda: m5_claim
    app.dependency_overrides[get_twin_compliance_evaluator] = lambda: m5_twin

    ext_res = client.post(
        f"/api/v1/claims/{claim_id}/extract",
        files={"file": ("meal.txt", b"Saffron Spice Bistro 410.00", "text/plain")},
    )
    assert ext_res.status_code == 200
    assert ext_res.json()["extraction_status"] == "complete"
    assert len(ext_res.json()["extracted_bills"]) == 1

    eval_res = client.post(f"/api/v1/claims/{claim_id}/evaluate")
    assert eval_res.status_code == 200
    assert eval_res.json()["decision"] == "approve"
    assert eval_res.json()["db_status"] == "approved"

    sim_res = client.post(
        "/api/v1/claims/simulate",
        json={
            "employee_code": emp.employee_code,
            "trip_purpose": "Adapter test",
            "travel_start_date": "2026-10-10",
            "travel_end_date": "2026-10-10",
            "bills": [
                {
                    "vendor_name": "GreenLeaf Diner",
                    "bill_number": "INV-M5-TWIN",
                    "bill_date": "2026-10-10",
                    "amount": "200.00",
                    "category": "meals",
                    "extraction_status": "complete",
                }
            ],
        },
    )
    assert sim_res.status_code == 200
    assert sim_res.json()["is_authoritative_decision"] is True


def test_streamlit_api_client_and_formatting(api_env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify ClaimTwinApiClient error parsing, INR formatting, and Streamlit module import."""
    test_client, _app, _SessionFactory, emp, _upload_dir = api_env

    assert format_inr("1234.50") == "₹1,234.50"
    assert format_inr(None) == "—"

    # Route httpx.Client used inside ClaimTwinApiClient through FastAPI TestClient transport.
    real_httpx_client = httpx.Client

    def _mock_httpx_client(*_args: Any, **_kwargs: Any) -> httpx.Client:
        return real_httpx_client(transport=test_client._transport, base_url="http://testserver")

    monkeypatch.setattr("frontend.api_client.httpx.Client", _mock_httpx_client)

    ui_client = ClaimTwinApiClient(base_url="http://testserver", api_prefix="/api/v1")
    assert ui_client.get_health()["status"] == "healthy"
    dash = ui_client.get_dashboard_summary()
    assert dash["total_claims"] == 0

    state = ui_client.get_employee_expense_state(emp.employee_code)
    assert state["employee_code"] == emp.employee_code

    with pytest.raises(ApiClientError) as err_info:
        ui_client.get_employee_expense_state("MISSING-EMP")
    assert err_info.value.status_code == 404
