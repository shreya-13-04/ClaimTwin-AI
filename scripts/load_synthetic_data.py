"""Parameterized SQLAlchemy batch loader for policy rules, dev claims, and 50k history.

Never loads sealed evaluation ground-truth labels and never truncates unrelated data.
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import sys
from typing import Any
import uuid

from sqlalchemy import Engine, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.app.database import (  # noqa: E402
    DuplicateBillError,
    get_engine,
    persist_bill,
)
from backend.app.models import (  # noqa: E402
    AuditEvent,
    Bill,
    Claim,
    ClaimHistory,
    Employee,
    PolicyRule,
)

HIST_UUID_NAMESPACE = uuid.UUID("71d4b8c2-3e19-4c9a-9f11-8b2a5c4d9012")
SYNTHETIC_EMPLOYEE_PREFIX = "SYN-EMP-"


def deterministic_employee_uuid(employee_code: str) -> uuid.UUID:
    """Return the deterministic UUID matching generate_synthetic_claims.py."""
    ns = uuid.UUID("a3e7c2d0-8f4b-4b65-9c12-7d3e9f8a1024")
    return uuid.uuid5(ns, employee_code)


def reset_synthetic_records(engine: Engine) -> dict[str, int]:
    """Safely delete ONLY synthetic records without truncating unrelated database rows."""
    SessionFactory = sessionmaker(bind=engine, expire_on_commit=False)
    counts = {"claim_history": 0, "bills": 0, "audit_events": 0, "claims": 0, "employees": 0, "policy_rules": 0}

    with SessionFactory() as session:
        syn_emp_ids = list(
            session.scalars(
                select(Employee.employee_id).where(
                    or_(
                        Employee.employee_code.like(f"{SYNTHETIC_EMPLOYEE_PREFIX}%"),
                        Employee.employee_code.like("DEV-EMP-%"),
                    )
                )
            )
        )
        if syn_emp_ids:
            counts["claim_history"] = (
                session.query(ClaimHistory)
                .filter(ClaimHistory.employee_id.in_(syn_emp_ids))
                .delete(synchronize_session=False)
            )
            syn_claim_ids = list(
                session.scalars(
                    select(Claim.claim_id).where(Claim.employee_id.in_(syn_emp_ids))
                )
            )
            if syn_claim_ids:
                counts["bills"] = (
                    session.query(Bill)
                    .filter(Bill.claim_id.in_(syn_claim_ids))
                    .delete(synchronize_session=False)
                )
                counts["audit_events"] = (
                    session.query(AuditEvent)
                    .filter(AuditEvent.claim_id.in_(syn_claim_ids))
                    .delete(synchronize_session=False)
                )
                counts["claims"] = (
                    session.query(Claim)
                    .filter(Claim.claim_id.in_(syn_claim_ids))
                    .delete(synchronize_session=False)
                )
            counts["employees"] = (
                session.query(Employee)
                .filter(Employee.employee_id.in_(syn_emp_ids))
                .delete(synchronize_session=False)
            )

        counts["policy_rules"] = (
            session.query(PolicyRule)
            .filter(PolicyRule.policy_version == "v1")
            .delete(synchronize_session=False)
        )
        session.commit()
    return counts


def load_policy_rules(
    session: Session,
    policy_json_path: Path,
) -> dict[str, int]:
    """Upsert versioned policy rules from data/policies/reimbursement_policy_v1.json."""
    stats = {"inserted": 0, "skipped": 0, "failed": 0}
    policy = json.loads(policy_json_path.read_text(encoding="utf-8"))
    version = policy["policy_version"]
    eff_from = date.fromisoformat(policy["effective_from"])
    eff_to = date.fromisoformat(policy["effective_to"]) if policy["effective_to"] else None

    existing_numbers = set(
        session.scalars(
            select(PolicyRule.rule_number).where(PolicyRule.policy_version == version)
        )
    )

    for rule in policy["rules"]:
        if rule["rule_number"] in existing_numbers:
            stats["skipped"] += 1
            continue
        session.add(
            PolicyRule(
                policy_version=version,
                rule_number=rule["rule_number"],
                category=rule["category"],
                description=rule["description"],
                rule_text=rule["rule_text"],
                structured_conditions=rule["structured_conditions"],
                effective_from=eff_from,
                effective_to=eff_to,
            )
        )
        stats["inserted"] += 1

    session.commit()
    return stats


def _ensure_employees(
    session: Session,
    employees_list: list[dict[str, str]],
) -> dict[str, int]:
    """Insert missing synthetic employees in batch without duplicating existing codes."""
    stats = {"inserted": 0, "skipped": 0}
    existing_codes = set(
        session.scalars(
            select(Employee.employee_code).where(
                or_(
                    Employee.employee_code.like(f"{SYNTHETIC_EMPLOYEE_PREFIX}%"),
                    Employee.employee_code.like("DEV-EMP-%"),
                )
            )
        )
    )
    for emp in employees_list:
        code = emp["employee_id"]
        if code in existing_codes:
            stats["skipped"] += 1
            continue
        session.add(
            Employee(
                employee_id=uuid.UUID(emp["employee_uuid"]),
                employee_code=code,
                grade=emp["grade"],
                department=emp["department"],
            )
        )
        existing_codes.add(code)
        stats["inserted"] += 1
    session.commit()
    return stats


def load_dev_claims(
    session: Session,
    synthetic_dir: Path,
) -> dict[str, Any]:
    """Load synthetic employees, development claims, complete bills, and audit events."""
    dev_dir = synthetic_dir / "dev"
    forms_dir = synthetic_dir / "claims" / "claim_forms"
    extractions_dir = synthetic_dir / "claims" / "extraction_records"

    employees_data = json.loads((dev_dir / "employees.json").read_text(encoding="utf-8"))
    emp_stats = _ensure_employees(session, employees_data)

    claim_stats = {"inserted": 0, "skipped": 0, "failed": 0}
    bill_stats = {"inserted": 0, "skipped_existing": 0, "skipped_duplicate": 0, "skipped_incomplete": 0, "failed": 0}

    existing_claim_ids = set(session.scalars(select(Claim.claim_id)))
    existing_bill_ids = set(session.scalars(select(Bill.bill_id)))

    for form_path in sorted(forms_dir.glob("*.json")):
        form = json.loads(form_path.read_text(encoding="utf-8"))
        claim_uuid = uuid.UUID(form["claim_uuid"])
        emp_uuid = uuid.UUID(form["employee_uuid"])
        extraction = json.loads(
            (extractions_dir / f"{form['claim_id']}_extraction.json").read_text(encoding="utf-8")
        )

        if claim_uuid in existing_claim_ids:
            claim_stats["skipped"] += 1
        else:
            submitted_dt = datetime.fromisoformat(f"{form['submission_date']}T09:00:00+00:00")
            claim_obj = Claim(
                claim_id=claim_uuid,
                employee_id=emp_uuid,
                trip_purpose=form["trip_purpose"] or "",
                travel_start_date=date.fromisoformat(form["travel_start_date"]),
                travel_end_date=date.fromisoformat(form["travel_end_date"]),
                submitted_at=submitted_dt,
                status="submitted" if extraction["extraction_status"] == "complete" else "needs_more_info",
                policy_version=form["policy_version"],
            )
            session.add(claim_obj)
            session.commit()
            existing_claim_ids.add(claim_uuid)
            claim_stats["inserted"] += 1

        for bill in form["bills"]:
            bill_uuid = uuid.UUID(bill["bill_uuid"])
            if bill_uuid in existing_bill_ids:
                bill_stats["skipped_existing"] += 1
                continue

            # Do not silently fabricate missing critical DB fields (NOT NULL in bills).
            if (
                bill["vendor_name"] is None
                or bill["bill_date"] is None
                or bill["amount"] is None
            ):
                session.add(
                    AuditEvent(
                        claim_id=claim_uuid,
                        event_type="incomplete_bill_evidence",
                        actor="synthetic_loader",
                        event_payload={
                            "claim_code": form["claim_id"],
                            "bill_code": bill["bill_id"],
                            "missing_fields": extraction.get("missing_fields", []),
                            "source_document": bill.get("source_document"),
                        },
                    )
                )
                session.commit()
                bill_stats["skipped_incomplete"] += 1
                continue

            bill_obj = Bill(
                bill_id=bill_uuid,
                claim_id=claim_uuid,
                vendor_name=bill["vendor_name"],
                vendor_normalized=bill["vendor_normalized"],
                bill_number=bill["bill_number"],
                bill_date=date.fromisoformat(bill["bill_date"]),
                amount=Decimal(f"{bill['amount']:.2f}"),
                category=bill["category"],
                gst_number=bill["gst_number"],
                raw_extraction={
                    "claim_code": form["claim_id"],
                    "bill_code": bill["bill_id"],
                    "supporting_info": bill["supporting_info"],
                    "source_document": bill.get("source_document"),
                },
            )
            try:
                persist_bill(session, bill_obj)
                existing_bill_ids.add(bill_uuid)
                bill_stats["inserted"] += 1
            except DuplicateBillError as dup_exc:
                session.add(
                    AuditEvent(
                        claim_id=claim_uuid,
                        event_type="duplicate_bill_blocked",
                        actor="synthetic_loader",
                        event_payload={
                            "claim_code": form["claim_id"],
                            "bill_code": bill["bill_id"],
                            "reason": str(dup_exc),
                        },
                    )
                )
                session.commit()
                bill_stats["skipped_duplicate"] += 1

    return {"employees": emp_stats, "claims": claim_stats, "bills": bill_stats}


def load_historical_records(
    engine: Engine,
    historical_jsonl_path: Path,
    *,
    batch_size: int = 2_000,
) -> dict[str, int]:
    """Stream and batch-insert 50,000 historical records with conflict-safe idempotency."""
    SessionFactory = sessionmaker(bind=engine, expire_on_commit=False)
    stats = {"processed": 0, "inserted": 0, "skipped": 0, "failed": 0}

    # First pass: ensure all employee_codes referenced in historical file exist.
    needed_employees: dict[str, str] = {}
    with historical_jsonl_path.open("r", encoding="utf-8") as fh:
        for raw_line in fh:
            if not raw_line.strip():
                continue
            rec = json.loads(raw_line)
            code = rec["employee_id"]
            if code not in needed_employees:
                needed_employees[code] = str(deterministic_employee_uuid(code))

    with SessionFactory() as session:
        emp_payload = [
            {
                "employee_id": code,
                "employee_uuid": emp_uuid,
                "grade": "L3",
                "department": "Operations",
            }
            for code, emp_uuid in sorted(needed_employees.items())
        ]
        _ensure_employees(session, emp_payload)

    # Second pass: stream JSONL in bounded memory batches using ON CONFLICT DO NOTHING.
    batch: list[dict[str, Any]] = []
    is_postgres = engine.dialect.name == "postgresql"

    def flush_batch(rows: list[dict[str, Any]]) -> None:
        if not rows:
            return
        with SessionFactory() as session:
            if is_postgres:
                stmt = (
                    pg_insert(ClaimHistory)
                    .values(rows)
                    .on_conflict_do_nothing(index_elements=["history_id"])
                    .returning(ClaimHistory.history_id)
                )
                result = session.execute(stmt)
                inserted_now = len(result.scalars().all())
                session.commit()
            else:
                existing = set(
                    session.scalars(
                        select(ClaimHistory.history_id).where(
                            ClaimHistory.history_id.in_([r["history_id"] for r in rows])
                        )
                    )
                )
                to_insert = [r for r in rows if r["history_id"] not in existing]
                if to_insert:
                    session.bulk_insert_mappings(ClaimHistory, to_insert)
                    session.commit()
                inserted_now = len(to_insert)

            stats["inserted"] += inserted_now
            stats["skipped"] += len(rows) - inserted_now

    with historical_jsonl_path.open("r", encoding="utf-8") as fh:
        for raw_line in fh:
            if not raw_line.strip():
                continue
            rec = json.loads(raw_line)
            stats["processed"] += 1
            batch.append(
                {
                    "history_id": uuid.UUID(rec["history_id"]),
                    "employee_id": deterministic_employee_uuid(rec["employee_id"]),
                    "expense_date": date.fromisoformat(rec["expense_date"]),
                    "vendor": rec["vendor"],
                    "vendor_normalized": rec["vendor_normalized"],
                    "bill_number": rec["bill_number"],
                    "amount": Decimal(f"{rec['amount']:.2f}"),
                    "category": rec["category"],
                }
            )
            if len(batch) >= batch_size:
                flush_batch(batch)
                batch.clear()

        if batch:
            flush_batch(batch)

    return stats


def ensure_tables_ready(engine: Engine) -> None:
    """Apply idempotent schema SQL on PostgreSQL if needed so claim_history exists."""
    schema_sql = (REPO_ROOT / "database" / "schema.sql").read_text(encoding="utf-8")
    with engine.begin() as conn:
        for statement in schema_sql.split(";"):
            stmt = statement.strip()
            if stmt:
                conn.execute(text(stmt))


def run_loader(
    *,
    engine: Engine | None = None,
    synthetic_dir: Path = REPO_ROOT / "data" / "synthetic",
    policy_json_path: Path = REPO_ROOT / "data" / "policies" / "reimbursement_policy_v1.json",
    load_claims: bool = True,
    load_history: bool = True,
    reset_synthetic: bool = False,
    batch_size: int = 2_000,
) -> dict[str, Any]:
    """Execute synthetic data load against PostgreSQL or provided SQLAlchemy engine."""
    db_engine = engine or get_engine()
    if db_engine.dialect.name == "postgresql":
        ensure_tables_ready(db_engine)

    report: dict[str, Any] = {}
    if reset_synthetic:
        report["reset_deleted"] = reset_synthetic_records(db_engine)

    SessionFactory = sessionmaker(bind=db_engine, expire_on_commit=False)
    if load_claims:
        with SessionFactory() as session:
            report["policy_rules"] = load_policy_rules(session, policy_json_path)
            report["dev_claims"] = load_dev_claims(session, synthetic_dir)

    if load_history:
        hist_path = synthetic_dir / "historical" / "claim_history.jsonl"
        report["historical"] = load_historical_records(
            db_engine,
            hist_path,
            batch_size=batch_size,
        )

    return report


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments for loading synthetic data into PostgreSQL."""
    parser = argparse.ArgumentParser(
        description="Load synthetic policy rules, dev claims, and 50k history into PostgreSQL."
    )
    parser.add_argument("--synthetic-dir", type=Path, default=REPO_ROOT / "data" / "synthetic")
    parser.add_argument(
        "--policy-json",
        type=Path,
        default=REPO_ROOT / "data" / "policies" / "reimbursement_policy_v1.json",
    )
    parser.add_argument("--claims-only", action="store_true")
    parser.add_argument("--historical-only", action="store_true")
    parser.add_argument("--reset-synthetic", action="store_true")
    parser.add_argument("--batch-size", type=int, default=2_000)
    return parser.parse_args()


def main() -> None:
    """CLI entrypoint."""
    args = parse_args()
    load_claims = not args.historical_only
    load_history = not args.claims_only
    report = run_loader(
        synthetic_dir=args.synthetic_dir,
        policy_json_path=args.policy_json,
        load_claims=load_claims,
        load_history=load_history,
        reset_synthetic=args.reset_synthetic,
        batch_size=args.batch_size,
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
