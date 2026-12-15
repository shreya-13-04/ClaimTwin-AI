"""Read-only PostgreSQL state loader and policy limit resolver for ClaimTwin AI."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from typing import Any, Optional
import uuid

from sqlalchemy import Engine, and_, event, func, or_, select, text
from sqlalchemy.orm import Session, sessionmaker

from backend.app.database import get_session_factory
from backend.app.models import Bill, Claim, ClaimHistory, Employee, PolicyRule
from backend.app.twin.schemas import (
    CENT,
    CandidateBillInput,
    CategorySummary,
    DailyExpenseSummary,
    DuplicateWarning,
    EmployeeExpenseState,
    HistoricalBaselineSummary,
    PolicyLimitSummary,
    quantize_money,
)

CATEGORY_ALIAS_MAP: dict[str, str] = {
    "meal": "meals",
    "meals": "meals",
    "cab": "cabs",
    "cabs": "cabs",
    "hotel": "hotels",
    "hotels": "hotels",
    "train": "trains",
    "trains": "trains",
    "general": "general",
}

CANONICAL_CATEGORY_ALIASES: dict[str, tuple[str, ...]] = {
    "meals": ("meal", "meals"),
    "cabs": ("cab", "cabs"),
    "hotels": ("hotel", "hotels"),
    "trains": ("train", "trains"),
    "general": ("general",),
}


class ReadOnlySimulationError(RuntimeError):
    """Raised if any ORM write/flush is attempted during a read-only Twin simulation."""


class EmployeeNotFoundError(LookupError):
    """Raised when the target employee cannot be found in PostgreSQL."""


def normalize_category(category: Optional[str]) -> str:
    """Normalize singular/plural category variants to canonical lowercase names."""
    if not category:
        return "unknown"
    cleaned = category.strip().lower()
    if not cleaned:
        return "unknown"
    return CATEGORY_ALIAS_MAP.get(cleaned, cleaned)


def category_query_values(category: str) -> tuple[str, ...]:
    """Return lowercase DB category values matching singular and plural aliases."""
    canonical = normalize_category(category)
    return CANONICAL_CATEGORY_ALIASES.get(canonical, (canonical,))


def normalize_vendor(name: Optional[str]) -> Optional[str]:
    """Normalize vendor name consistently with ClaimTwin duplicate fingerprints."""
    if not name:
        return None
    cleaned = " ".join(name.lower().strip().split())
    return cleaned or None


def _block_flush(session: Session, _flush_context: Any, _instances: Any) -> None:
    """SQLAlchemy before_flush listener that prevents any mutation during simulation."""
    raise ReadOnlySimulationError(
        "ClaimTwin simulation attempted an ORM flush/write in read-only mode."
    )


@contextmanager
def open_readonly_session(
    session_factory: Optional[sessionmaker[Session]] = None,
    *,
    engine: Optional[Engine] = None,
) -> Iterator[Session]:
    """Open a dedicated, clean, non-autoflushing read-only SQLAlchemy session.

    On PostgreSQL, executes SET TRANSACTION READ ONLY before any query.
    Always rolls back and closes the session on exit.
    """
    if engine is not None:
        factory = sessionmaker(
            bind=engine,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
            class_=Session,
        )
    else:
        factory = session_factory or get_session_factory()

    session = factory()
    session.autoflush = False
    event.listen(session, "before_flush", _block_flush)
    try:
        session.begin()
        bind = session.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            session.execute(text("SET TRANSACTION READ ONLY"))
        yield session
    finally:
        try:
            event.remove(session, "before_flush", _block_flush)
        except Exception:
            pass
        if session.in_transaction():
            session.rollback()
        session.close()


@contextmanager
def ensure_readonly_session(db: Session) -> Iterator[Session]:
    """Guard a caller-supplied SQLAlchemy session against writes and autoflush.

    If no transaction has started yet on PostgreSQL, begins one and executes
    SET TRANSACTION READ ONLY before any simulation query runs.
    """
    if db.new or db.dirty or db.deleted:
        raise ReadOnlySimulationError(
            "Simulation requires a clean SQLAlchemy session without pending changes."
        )

    previous_autoflush = db.autoflush
    started_tx = False
    db.autoflush = False
    event.listen(db, "before_flush", _block_flush)

    try:
        bind = db.get_bind()
        if not db.in_transaction():
            db.begin()
            started_tx = True
            if bind is not None and bind.dialect.name == "postgresql":
                db.execute(text("SET TRANSACTION READ ONLY"))
        elif bind is not None and bind.dialect.name == "postgresql":
            # Ensure PostgreSQL transaction is read-only if no query has executed yet,
            # or verify read-only status when inside a read-only transaction.
            is_ro = db.execute(text("SHOW transaction_read_only")).scalar_one_or_none()
            if str(is_ro).lower() != "on":
                try:
                    db.execute(text("SET TRANSACTION READ ONLY"))
                except Exception:
                    # A prior query in the caller's transaction prevents changing
                    # transaction access mode mid-transaction; ORM before_flush guard remains active.
                    pass
        yield db
    finally:
        try:
            event.remove(db, "before_flush", _block_flush)
        except Exception:
            pass
        db.autoflush = previous_autoflush
        if started_tx and db.in_transaction():
            db.rollback()


def get_employee_profile(
    db: Session,
    *,
    employee_id: Optional[uuid.UUID] = None,
    employee_code: Optional[str] = None,
) -> Employee:
    """Load an Employee record by UUID or business employee_code (read-only)."""
    if employee_id is not None:
        stmt = select(Employee).where(Employee.employee_id == employee_id)
        employee = db.execute(stmt).scalar_one_or_none()
        if employee is not None:
            return employee
    if employee_code and employee_code.strip():
        stmt = select(Employee).where(Employee.employee_code == employee_code.strip())
        employee = db.execute(stmt).scalar_one_or_none()
        if employee is not None:
            return employee
    raise EmployeeNotFoundError(
        f"Employee not found (employee_id={employee_id!r}, employee_code={employee_code!r})."
    )


def get_policy_limits(
    db: Session,
    *,
    policy_version: str,
    reference_date: date,
) -> PolicyLimitSummary:
    """Retrieve active policy rules and numeric thresholds for version and effective date."""
    stmt = (
        select(PolicyRule)
        .where(
            PolicyRule.policy_version == policy_version,
            PolicyRule.effective_from <= reference_date,
            or_(
                PolicyRule.effective_to.is_(None),
                PolicyRule.effective_to >= reference_date,
            ),
        )
        .order_by(PolicyRule.rule_number.asc())
    )
    rules = list(db.execute(stmt).scalars().all())

    rules_by_number: dict[str, dict[str, Any]] = {}
    active_rule_numbers: list[str] = []

    meal_daily_cap_inr: Optional[Decimal] = None
    meal_exclude_claim_statuses: list[str] = ["rejected"]
    hotel_nightly_cap_inr: Optional[Decimal] = None
    cab_eligible_after_hour: Optional[int] = None
    cab_eligible_before_hour: Optional[int] = None
    cab_allow_airport_travel: Optional[bool] = None
    train_require_trip_purpose: Optional[bool] = None
    train_require_date_within_trip_window: Optional[bool] = None
    duplicate_fingerprint_fields: list[str] = [
        "vendor_normalized",
        "bill_number",
        "bill_date",
        "amount",
    ]

    for rule in rules:
        cond = dict(rule.structured_conditions or {})
        active_rule_numbers.append(rule.rule_number)
        rules_by_number[rule.rule_number] = {
            "category": normalize_category(rule.category),
            "description": rule.description,
            "structured_conditions": cond,
            "effective_from": rule.effective_from.isoformat(),
            "effective_to": rule.effective_to.isoformat() if rule.effective_to else None,
        }

        if "daily_cap_inr" in cond and cond["daily_cap_inr"] is not None:
            meal_daily_cap_inr = quantize_money(cond["daily_cap_inr"])
        elif (
            normalize_category(rule.category) == "meals"
            and "max_inclusive_inr" in cond
            and cond["max_inclusive_inr"] is not None
            and meal_daily_cap_inr is None
        ):
            meal_daily_cap_inr = quantize_money(cond["max_inclusive_inr"])

        if "exclude_claim_statuses" in cond and isinstance(cond["exclude_claim_statuses"], list):
            meal_exclude_claim_statuses = [str(s).lower() for s in cond["exclude_claim_statuses"]]

        if "nightly_cap_without_approval_inr" in cond and cond["nightly_cap_without_approval_inr"] is not None:
            hotel_nightly_cap_inr = quantize_money(cond["nightly_cap_without_approval_inr"])
        elif (
            normalize_category(rule.category) == "hotels"
            and "approval_required_above_inr" in cond
            and cond["approval_required_above_inr"] is not None
            and hotel_nightly_cap_inr is None
        ):
            hotel_nightly_cap_inr = quantize_money(cond["approval_required_above_inr"])

        if "eligible_after_hour" in cond and cond["eligible_after_hour"] is not None:
            cab_eligible_after_hour = int(cond["eligible_after_hour"])
        if "eligible_before_hour" in cond and cond["eligible_before_hour"] is not None:
            cab_eligible_before_hour = int(cond["eligible_before_hour"])
        if "allow_airport_travel" in cond and cond["allow_airport_travel"] is not None:
            cab_allow_airport_travel = bool(cond["allow_airport_travel"])

        if normalize_category(rule.category) == "trains":
            if "require_trip_purpose" in cond:
                train_require_trip_purpose = bool(cond["require_trip_purpose"])
            if "require_date_within_trip_window" in cond:
                train_require_date_within_trip_window = bool(cond["require_date_within_trip_window"])

        if "fingerprint_fields" in cond and isinstance(cond["fingerprint_fields"], list):
            duplicate_fingerprint_fields = [str(f) for f in cond["fingerprint_fields"]]

    return PolicyLimitSummary(
        policy_version=policy_version,
        reference_date=reference_date,
        active_rule_numbers=active_rule_numbers,
        meal_daily_cap_inr=meal_daily_cap_inr,
        meal_exclude_claim_statuses=meal_exclude_claim_statuses,
        hotel_nightly_cap_without_approval_inr=hotel_nightly_cap_inr,
        cab_eligible_after_hour=cab_eligible_after_hour,
        cab_eligible_before_hour=cab_eligible_before_hour,
        cab_allow_airport_travel=cab_allow_airport_travel,
        train_require_trip_purpose=train_require_trip_purpose,
        train_require_date_within_trip_window=train_require_date_within_trip_window,
        duplicate_fingerprint_fields=duplicate_fingerprint_fields,
        rules_by_number=rules_by_number,
    )


def get_employee_expense_state(
    db: Session,
    *,
    employee_id: Optional[uuid.UUID] = None,
    employee_code: Optional[str] = None,
    policy_version: str = "v1",
    as_of_date: Optional[date] = None,
) -> EmployeeExpenseState:
    """Aggregate an employee's current active expenses and historical baseline from DB.

    Rejected claims are excluded from active totals and daily cap aggregations,
    and claim_history records are summarized strictly separately from active claims.
    """
    ref_date = as_of_date or date.today()
    employee = get_employee_profile(
        db,
        employee_id=employee_id,
        employee_code=employee_code,
    )
    policy_limits = get_policy_limits(
        db,
        policy_version=policy_version,
        reference_date=ref_date,
    )
    excluded_statuses = tuple(s.lower() for s in policy_limits.meal_exclude_claim_statuses) or ("rejected",)

    # 1. Claim status counts (active vs rejected).
    status_rows = db.execute(
        select(
            func.lower(Claim.status).label("status"),
            func.count(Claim.claim_id).label("cnt"),
        )
        .where(Claim.employee_id == employee.employee_id)
        .group_by(func.lower(Claim.status))
    ).all()

    claim_status_counts: dict[str, int] = {}
    active_claim_count = 0
    rejected_claim_count = 0
    for row in status_rows:
        st = str(row.status)
        cnt = int(row.cnt)
        claim_status_counts[st] = cnt
        if st in excluded_statuses:
            rejected_claim_count += cnt
        else:
            active_claim_count += cnt

    # 2. Active bill aggregations by (bill_date, category), excluding rejected claims.
    bill_agg_rows = db.execute(
        select(
            Bill.bill_date.label("bill_date"),
            func.lower(Bill.category).label("raw_category"),
            func.count(Bill.bill_id).label("bill_count"),
            func.coalesce(func.sum(Bill.amount), Decimal("0.00")).label("total_amount"),
        )
        .join(Claim, Claim.claim_id == Bill.claim_id)
        .where(
            Claim.employee_id == employee.employee_id,
            func.lower(Claim.status).notin_(excluded_statuses),
        )
        .group_by(Bill.bill_date, func.lower(Bill.category))
        .order_by(Bill.bill_date.asc(), func.lower(Bill.category).asc())
    ).all()

    daily_map: dict[date, dict[str, Any]] = {}
    category_counts: dict[str, int] = defaultdict(int)
    category_amounts: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    total_active_amount = Decimal("0.00")
    active_bill_count = 0

    for row in bill_agg_rows:
        b_date: date = row.bill_date
        cat = normalize_category(row.raw_category)
        cnt = int(row.bill_count)
        amt = quantize_money(row.total_amount or Decimal("0.00"))

        active_bill_count += cnt
        total_active_amount = quantize_money(total_active_amount + amt)
        category_counts[cat] += cnt
        category_amounts[cat] = quantize_money(category_amounts[cat] + amt)

        day_entry = daily_map.setdefault(
            b_date,
            {
                "bill_count": 0,
                "total_amount": Decimal("0.00"),
                "by_category": defaultdict(lambda: Decimal("0.00")),
            },
        )
        day_entry["bill_count"] += cnt
        day_entry["total_amount"] = quantize_money(day_entry["total_amount"] + amt)
        day_entry["by_category"][cat] = quantize_money(day_entry["by_category"][cat] + amt)

    category_totals = {
        cat: CategorySummary(
            category=cat,
            bill_count=category_counts[cat],
            total_amount=quantize_money(category_amounts[cat]),
        )
        for cat in sorted(category_amounts.keys())
    }

    daily_totals = [
        DailyExpenseSummary(
            expense_date=d,
            bill_count=entry["bill_count"],
            total_amount=quantize_money(entry["total_amount"]),
            by_category={
                k: quantize_money(v)
                for k, v in sorted(entry["by_category"].items())
            },
        )
        for d, entry in sorted(daily_map.items(), key=lambda item: item[0])
    ]

    # 3. Historical baseline from claim_history (kept separate from active claims).
    hist_cat_rows = db.execute(
        select(
            func.lower(ClaimHistory.category).label("raw_category"),
            func.count(ClaimHistory.history_id).label("rec_count"),
            func.coalesce(func.sum(ClaimHistory.amount), Decimal("0.00")).label("total_amount"),
            func.min(ClaimHistory.expense_date).label("min_date"),
            func.max(ClaimHistory.expense_date).label("max_date"),
        )
        .where(ClaimHistory.employee_id == employee.employee_id)
        .group_by(func.lower(ClaimHistory.category))
    ).all()

    hist_counts: dict[str, int] = defaultdict(int)
    hist_amounts: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    hist_total_count = 0
    hist_total_amount = Decimal("0.00")
    hist_min_date: Optional[date] = None
    hist_max_date: Optional[date] = None

    for row in hist_cat_rows:
        cat = normalize_category(row.raw_category)
        cnt = int(row.rec_count)
        amt = quantize_money(row.total_amount or Decimal("0.00"))
        hist_counts[cat] += cnt
        hist_amounts[cat] = quantize_money(hist_amounts[cat] + amt)
        hist_total_count += cnt
        hist_total_amount = quantize_money(hist_total_amount + amt)
        if row.min_date is not None:
            hist_min_date = row.min_date if hist_min_date is None else min(hist_min_date, row.min_date)
        if row.max_date is not None:
            hist_max_date = row.max_date if hist_max_date is None else max(hist_max_date, row.max_date)

    historical_baseline = HistoricalBaselineSummary(
        record_count=hist_total_count,
        total_amount=quantize_money(hist_total_amount),
        category_totals={
            cat: CategorySummary(
                category=cat,
                bill_count=hist_counts[cat],
                total_amount=quantize_money(hist_amounts[cat]),
            )
            for cat in sorted(hist_amounts.keys())
        },
        date_range_start=hist_min_date,
        date_range_end=hist_max_date,
    )

    return EmployeeExpenseState(
        employee_id=employee.employee_id,
        employee_code=employee.employee_code,
        grade=employee.grade,
        department=employee.department,
        policy_version=policy_version,
        as_of_date=ref_date,
        active_claim_count=active_claim_count,
        active_bill_count=active_bill_count,
        rejected_claim_count=rejected_claim_count,
        claim_status_counts=dict(sorted(claim_status_counts.items())),
        total_active_amount=quantize_money(total_active_amount),
        category_totals=category_totals,
        daily_totals=daily_totals,
        historical_baseline=historical_baseline,
        policy_limits=policy_limits,
    )


def find_duplicate_bill_matches(
    db: Session,
    bills: Sequence[CandidateBillInput],
    *,
    employee_id: Optional[uuid.UUID] = None,
) -> list[DuplicateWarning]:
    """Perform read-only exact and near-duplicate checks for candidate bills.

    Checks:
    1. Intra-submission duplicates/conflicts among candidate bills.
    2. Active/stored `bills` rows in PostgreSQL (exact fingerprint & near-duplicate anomalies).
    3. `claim_history` rows in PostgreSQL (surfaced strictly as near_duplicate warnings).
    """
    warnings: list[DuplicateWarning] = []
    seen_warning_keys: set[tuple[str, str, str, Optional[str]]] = set()

    def _add_warning(warning: DuplicateWarning) -> None:
        key = (warning.severity, warning.source, warning.bill_reference, warning.matched_reference)
        if key not in seen_warning_keys:
            seen_warning_keys.add(key)
            warnings.append(warning)

    normalized_candidates: list[dict[str, Any]] = []
    for idx, bill in enumerate(bills):
        bill_ref = bill.bill_code or bill.bill_number or f"candidate-bill-{idx + 1}"
        v_norm = normalize_vendor(bill.vendor_normalized or bill.vendor_name)
        b_num = bill.bill_number.strip() if bill.bill_number and bill.bill_number.strip() else None
        normalized_candidates.append(
            {
                "idx": idx,
                "ref": bill_ref,
                "vendor_normalized": v_norm,
                "bill_number": b_num,
                "bill_date": bill.bill_date,
                "amount": bill.amount,
            }
        )

    # 1. Intra-submission duplicates / anomalies among candidate bills.
    for i in range(len(normalized_candidates)):
        a = normalized_candidates[i]
        for j in range(i + 1, len(normalized_candidates)):
            b = normalized_candidates[j]
            if (
                a["vendor_normalized"]
                and b["vendor_normalized"]
                and a["bill_number"]
                and b["bill_number"]
                and a["bill_date"] is not None
                and b["bill_date"] is not None
                and a["amount"] is not None
                and b["amount"] is not None
                and a["vendor_normalized"] == b["vendor_normalized"]
                and a["bill_number"] == b["bill_number"]
                and a["bill_date"] == b["bill_date"]
                and a["amount"] == b["amount"]
            ):
                _add_warning(
                    DuplicateWarning(
                        severity="exact",
                        source="candidate_submission",
                        rule_id="GEN-01",
                        bill_reference=b["ref"],
                        matched_reference=a["ref"],
                        vendor_normalized=b["vendor_normalized"],
                        bill_number=b["bill_number"],
                        bill_date=b["bill_date"],
                        amount=b["amount"],
                        message=(
                            f"Exact duplicate within candidate submission: {b['ref']} matches "
                            f"{a['ref']} on ({b['vendor_normalized']}, {b['bill_number']}, "
                            f"{b['bill_date'].isoformat()}, ₹{b['amount']})."
                        ),
                    )
                )
            elif (
                a["bill_number"]
                and b["bill_number"]
                and a["bill_number"] == b["bill_number"]
                and a["vendor_normalized"]
                and b["vendor_normalized"]
                and a["vendor_normalized"] != b["vendor_normalized"]
            ):
                _add_warning(
                    DuplicateWarning(
                        severity="near_duplicate",
                        source="candidate_submission",
                        rule_id="GEN-01",
                        bill_reference=b["ref"],
                        matched_reference=a["ref"],
                        vendor_normalized=b["vendor_normalized"],
                        bill_number=b["bill_number"],
                        bill_date=b["bill_date"],
                        amount=b["amount"],
                        message=(
                            f"Conflicting bill number within submission: {b['ref']} shares "
                            f"bill_number {b['bill_number']!r} with {a['ref']} under a different vendor."
                        ),
                    )
                )
            elif (
                a["vendor_normalized"]
                and b["vendor_normalized"]
                and a["vendor_normalized"] == b["vendor_normalized"]
                and a["bill_date"] is not None
                and b["bill_date"] is not None
                and a["bill_date"] == b["bill_date"]
                and (a["amount"] != b["amount"] or a["bill_number"] != b["bill_number"])
            ):
                _add_warning(
                    DuplicateWarning(
                        severity="near_duplicate",
                        source="candidate_submission",
                        rule_id="GEN-01",
                        bill_reference=b["ref"],
                        matched_reference=a["ref"],
                        vendor_normalized=b["vendor_normalized"],
                        bill_number=b["bill_number"],
                        bill_date=b["bill_date"],
                        amount=b["amount"],
                        message=(
                            f"Near-duplicate within submission: {b['ref']} shares vendor "
                            f"{b['vendor_normalized']!r} and date {b['bill_date'].isoformat()} with {a['ref']}."
                        ),
                    )
                )

    # 2. Query existing bills in PostgreSQL using indexed columns.
    bill_predicates = []
    for cand in normalized_candidates:
        if cand["bill_number"]:
            bill_predicates.append(Bill.bill_number == cand["bill_number"])
        if cand["vendor_normalized"] and cand["bill_date"] is not None:
            bill_predicates.append(
                and_(
                    Bill.vendor_normalized == cand["vendor_normalized"],
                    Bill.bill_date == cand["bill_date"],
                )
            )

    existing_bills: list[tuple[Bill, str]] = []
    if bill_predicates:
        rows = db.execute(
            select(Bill, Claim.status)
            .join(Claim, Claim.claim_id == Bill.claim_id)
            .where(or_(*bill_predicates))
        ).all()
        existing_bills = [(row[0], str(row[1]).lower()) for row in rows]

    for cand in normalized_candidates:
        for existing_bill, claim_status in existing_bills:
            existing_amt = quantize_money(existing_bill.amount)
            existing_ref = f"bill:{existing_bill.bill_id}"

            # Exact fingerprint check matching uq_bills_duplicate_fingerprint.
            if (
                cand["vendor_normalized"]
                and cand["bill_number"]
                and cand["bill_date"] is not None
                and cand["amount"] is not None
                and existing_bill.vendor_normalized == cand["vendor_normalized"]
                and existing_bill.bill_number == cand["bill_number"]
                and existing_bill.bill_date == cand["bill_date"]
                and existing_amt == cand["amount"]
            ):
                _add_warning(
                    DuplicateWarning(
                        severity="exact",
                        source="active_bills",
                        rule_id="GEN-01",
                        bill_reference=cand["ref"],
                        matched_reference=existing_ref,
                        vendor_normalized=cand["vendor_normalized"],
                        bill_number=cand["bill_number"],
                        bill_date=cand["bill_date"],
                        amount=cand["amount"],
                        message=(
                            f"Exact duplicate bill fingerprint detected for {cand['ref']} against "
                            f"existing {existing_ref} (claim_status={claim_status})."
                        ),
                    )
                )
                continue

            # Near-duplicate anomaly 1: same bill_number, different vendor.
            if (
                cand["bill_number"]
                and existing_bill.bill_number == cand["bill_number"]
                and cand["vendor_normalized"]
                and existing_bill.vendor_normalized != cand["vendor_normalized"]
            ):
                _add_warning(
                    DuplicateWarning(
                        severity="near_duplicate",
                        source="active_bills",
                        rule_id="GEN-01",
                        bill_reference=cand["ref"],
                        matched_reference=existing_ref,
                        vendor_normalized=cand["vendor_normalized"],
                        bill_number=cand["bill_number"],
                        bill_date=cand["bill_date"],
                        amount=cand["amount"],
                        message=(
                            f"Near-duplicate anomaly: bill_number {cand['bill_number']!r} already "
                            f"exists under vendor {existing_bill.vendor_normalized!r} ({existing_ref})."
                        ),
                    )
                )
                continue

            # Near-duplicate anomaly 2: same vendor + bill_number, differing date or amount.
            if (
                cand["vendor_normalized"]
                and cand["bill_number"]
                and existing_bill.vendor_normalized == cand["vendor_normalized"]
                and existing_bill.bill_number == cand["bill_number"]
            ):
                _add_warning(
                    DuplicateWarning(
                        severity="near_duplicate",
                        source="active_bills",
                        rule_id="GEN-01",
                        bill_reference=cand["ref"],
                        matched_reference=existing_ref,
                        vendor_normalized=cand["vendor_normalized"],
                        bill_number=cand["bill_number"],
                        bill_date=cand["bill_date"],
                        amount=cand["amount"],
                        message=(
                            f"Near-duplicate anomaly: ({cand['vendor_normalized']}, {cand['bill_number']}) "
                            f"matches {existing_ref} with differing date/amount."
                        ),
                    )
                )
                continue

            # Near-duplicate anomaly 3: same vendor + date with differing amount/bill_number.
            if (
                cand["vendor_normalized"]
                and cand["bill_date"] is not None
                and existing_bill.vendor_normalized == cand["vendor_normalized"]
                and existing_bill.bill_date == cand["bill_date"]
            ):
                _add_warning(
                    DuplicateWarning(
                        severity="near_duplicate",
                        source="active_bills",
                        rule_id="GEN-01",
                        bill_reference=cand["ref"],
                        matched_reference=existing_ref,
                        vendor_normalized=cand["vendor_normalized"],
                        bill_number=cand["bill_number"],
                        bill_date=cand["bill_date"],
                        amount=cand["amount"],
                        message=(
                            f"Near-duplicate anomaly: same vendor {cand['vendor_normalized']!r} and "
                            f"date {cand['bill_date'].isoformat()} as {existing_ref} "
                            f"(existing amount ₹{existing_amt})."
                        ),
                    )
                )

    # 3. Historical ledger lookup (claim_history) surfaced strictly as near_duplicate warnings.
    hist_predicates = []
    for cand in normalized_candidates:
        if (
            cand["vendor_normalized"]
            and cand["bill_number"]
            and cand["bill_date"] is not None
            and cand["amount"] is not None
        ):
            hist_predicates.append(
                and_(
                    ClaimHistory.vendor_normalized == cand["vendor_normalized"],
                    ClaimHistory.bill_number == cand["bill_number"],
                    ClaimHistory.expense_date == cand["bill_date"],
                    ClaimHistory.amount == cand["amount"],
                )
            )

    if hist_predicates:
        hist_query = select(ClaimHistory).where(or_(*hist_predicates))
        if employee_id is not None:
            hist_query = hist_query.where(ClaimHistory.employee_id == employee_id)
        hist_rows = list(db.execute(hist_query.limit(20)).scalars().all())
        for cand in normalized_candidates:
            for hist_row in hist_rows:
                if (
                    cand["vendor_normalized"] == hist_row.vendor_normalized
                    and cand["bill_number"] == hist_row.bill_number
                    and cand["bill_date"] == hist_row.expense_date
                    and cand["amount"] == quantize_money(hist_row.amount)
                ):
                    _add_warning(
                        DuplicateWarning(
                            severity="near_duplicate",
                            source="claim_history",
                            rule_id="GEN-01",
                            bill_reference=cand["ref"],
                            matched_reference=f"history:{hist_row.history_id}",
                            vendor_normalized=cand["vendor_normalized"],
                            bill_number=cand["bill_number"],
                            bill_date=cand["bill_date"],
                            amount=cand["amount"],
                            message=(
                                f"Historical baseline match in claim_history for {cand['ref']} "
                                f"(history:{hist_row.history_id}); requires verification."
                            ),
                        )
                    )

    return warnings
