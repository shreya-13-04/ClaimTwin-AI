"""Read-only Digital Twin simulator for what-if expense claim evaluation."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from backend.app.twin.interfaces import (
    ComplianceEvaluatorProtocol,
    DecisionEngineInput,
    TwinPreviewEvaluator,
    to_db_decision_status,
)
from backend.app.twin.schemas import (
    CandidateBillInput,
    CandidateClaimInput,
    CategorySummary,
    DailyExpenseSummary,
    DailyMealAllowance,
    EmployeeExpenseState,
    EvidenceWarning,
    ExpenseDelta,
    HotelNightlyCheck,
    PolicyLimitSummary,
    RemainingAllowance,
    SimulationResult,
    quantize_money,
)
from backend.app.twin.state import (
    ensure_readonly_session,
    find_duplicate_bill_matches,
    get_employee_expense_state,
    normalize_category,
    open_readonly_session,
)

ZERO = Decimal("0.00")


def _parse_iso_date(raw: Any) -> Optional[date]:
    if isinstance(raw, date):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            return date.fromisoformat(raw.strip())
        except ValueError:
            return None
    return None


def _compute_hotel_nightly_rate(bill: CandidateBillInput) -> Optional[Decimal]:
    info = bill.supporting_info
    raw_rate = info.get("nightly_rate")
    if raw_rate is not None and raw_rate != "":
        try:
            return quantize_money(raw_rate)
        except Exception:
            return None

    nights_raw = info.get("nights")
    if nights_raw is None:
        check_in = _parse_iso_date(info.get("check_in_date"))
        check_out = _parse_iso_date(info.get("check_out_date"))
        if check_in and check_out and check_out > check_in:
            nights_raw = (check_out - check_in).days

    if bill.amount is not None and nights_raw is not None:
        try:
            nights = int(nights_raw)
            if nights > 0:
                return quantize_money(bill.amount / Decimal(nights))
        except Exception:
            return None
    return None


def _inspect_candidate_evidence(
    candidate: CandidateClaimInput,
    limits: PolicyLimitSummary,
) -> list[EvidenceWarning]:
    """Detect missing or ambiguous claim/bill evidence without fabricating fields."""
    warnings: list[EvidenceWarning] = []

    if not limits.active_rule_numbers:
        warnings.append(
            EvidenceWarning(
                rule_id="GEN-05",
                bill_reference=None,
                missing_fields=["policy_rules"],
                issue_type="policy_missing",
                message=(
                    f"No active policy rules found in database for policy_version="
                    f"{limits.policy_version!r} on {limits.reference_date.isoformat()}."
                ),
            )
        )

    # Check claim-form vs sum(bills.amount) mismatch when all amounts are present.
    if candidate.claimed_amount is not None and all(b.amount is not None for b in candidate.bills):
        bills_sum = quantize_money(sum((b.amount or ZERO for b in candidate.bills), ZERO))
        if bills_sum != candidate.claimed_amount:
            warnings.append(
                EvidenceWarning(
                    rule_id="GEN-03",
                    bill_reference=None,
                    missing_fields=["amount"],
                    issue_type="claim_bill_mismatch",
                    message=(
                        f"Claimed amount ₹{candidate.claimed_amount} does not match "
                        f"sum of bill amounts ₹{bills_sum}."
                    ),
                )
            )

    has_trip_purpose = bool(candidate.trip_purpose and candidate.trip_purpose.strip())

    for idx, bill in enumerate(candidate.bills):
        bill_ref = bill.bill_code or bill.bill_number or f"candidate-bill-{idx + 1}"
        cat = normalize_category(bill.category)
        info = bill.supporting_info

        # Incomplete OCR extraction / explicitly flagged missing fields.
        if bill.extraction_status == "incomplete" or bill.missing_fields:
            warnings.append(
                EvidenceWarning(
                    rule_id="GEN-03",
                    bill_reference=bill_ref,
                    missing_fields=list(bill.missing_fields),
                    issue_type="missing_evidence",
                    message=(
                        f"{bill_ref}: Extraction marked incomplete"
                        + (
                            f" (missing: {', '.join(bill.missing_fields)})."
                            if bill.missing_fields
                            else "."
                        )
                    ),
                )
            )

        # Ambiguity flags from extraction / receipt parsing.
        ambiguous_flags = [
            key
            for key in ("conflicting_totals", "tax_conflict", "ambiguous_date", "handwritten_unclear")
            if info.get(key)
        ]
        if ambiguous_flags:
            warnings.append(
                EvidenceWarning(
                    rule_id="GEN-03",
                    bill_reference=bill_ref,
                    missing_fields=ambiguous_flags,
                    issue_type="ambiguous_evidence",
                    message=f"{bill_ref}: Ambiguous bill evidence detected ({', '.join(ambiguous_flags)}).",
                )
            )

        # Mandatory bill identifiers (GEN-02).
        missing_core: list[str] = []
        if not (bill.vendor_name and bill.vendor_name.strip()):
            missing_core.append("vendor_name")
        if bill.bill_date is None:
            missing_core.append("bill_date")
        if bill.amount is None:
            missing_core.append("amount")
        if missing_core:
            rule_id = "MEAL-03" if cat == "meals" else "GEN-02"
            warnings.append(
                EvidenceWarning(
                    rule_id=rule_id,
                    bill_reference=bill_ref,
                    missing_fields=missing_core,
                    issue_type="missing_evidence",
                    message=f"{bill_ref}: Missing required bill fields ({', '.join(missing_core)}).",
                )
            )

        # GSTIN required whenever GST is itemized (GEN-02).
        gst_itemized = bool(bill.gst_itemized or info.get("gst_itemized"))
        if gst_itemized and not (bill.gst_number and bill.gst_number.strip()):
            warnings.append(
                EvidenceWarning(
                    rule_id="GEN-02",
                    bill_reference=bill_ref,
                    missing_fields=["gst_number"],
                    issue_type="missing_evidence",
                    message=f"{bill_ref}: GST is itemized but GSTIN (gst_number) is missing.",
                )
            )

        # Category-specific completeness checks.
        if cat == "cabs":
            cab_missing: list[str] = []
            if not has_trip_purpose:
                cab_missing.append("trip_purpose")
            is_airport = bool(info.get("is_airport_travel"))
            pickup_time = info.get("pickup_time")
            if not is_airport and not (isinstance(pickup_time, str) and pickup_time.strip()):
                cab_missing.append("pickup_time")
            if cab_missing:
                warnings.append(
                    EvidenceWarning(
                        rule_id="CAB-03",
                        bill_reference=bill_ref,
                        missing_fields=cab_missing,
                        issue_type="missing_evidence",
                        message=f"{bill_ref}: Missing cab evidence ({', '.join(cab_missing)}).",
                    )
                )

        elif cat == "hotels":
            hotel_missing: list[str] = []
            check_in = _parse_iso_date(info.get("check_in_date"))
            check_out = _parse_iso_date(info.get("check_out_date"))
            nightly_rate = _compute_hotel_nightly_rate(bill)
            if check_in is None:
                hotel_missing.append("check_in_date")
            if check_out is None:
                hotel_missing.append("check_out_date")
            if nightly_rate is None:
                hotel_missing.append("nightly_rate")
            if check_in and check_out and check_out <= check_in:
                warnings.append(
                    EvidenceWarning(
                        rule_id="HOTEL-03",
                        bill_reference=bill_ref,
                        missing_fields=["check_out_date"],
                        issue_type="ambiguous_evidence",
                        message=f"{bill_ref}: Hotel check_out_date must be after check_in_date.",
                    )
                )
            if (
                nightly_rate is not None
                and limits.hotel_nightly_cap_without_approval_inr is not None
                and nightly_rate > limits.hotel_nightly_cap_without_approval_inr
            ):
                prior_ref = info.get("prior_approval_ref")
                prior_status = str(info.get("prior_approval_status") or "").strip().lower()
                has_ref = isinstance(prior_ref, str) and bool(prior_ref.strip())
                if not has_ref and prior_status != "none":
                    hotel_missing.append("prior_approval_ref")
            if hotel_missing:
                warnings.append(
                    EvidenceWarning(
                        rule_id="HOTEL-03",
                        bill_reference=bill_ref,
                        missing_fields=hotel_missing,
                        issue_type="missing_evidence",
                        message=f"{bill_ref}: Missing hotel evidence ({', '.join(hotel_missing)}).",
                    )
                )

        elif cat == "trains":
            train_missing: list[str] = []
            if not has_trip_purpose:
                train_missing.append("trip_purpose")
            if not (isinstance(info.get("ticket_number"), str) and info["ticket_number"].strip()):
                train_missing.append("ticket_number")
            if not (isinstance(info.get("route"), str) and info["route"].strip()):
                train_missing.append("route")
            travel_dt = _parse_iso_date(info.get("ticket_travel_date")) or bill.bill_date
            if travel_dt is None:
                train_missing.append("ticket_travel_date")
            if train_missing:
                warnings.append(
                    EvidenceWarning(
                        rule_id="TRAIN-03",
                        bill_reference=bill_ref,
                        missing_fields=train_missing,
                        issue_type="missing_evidence",
                        message=f"{bill_ref}: Missing train ticket evidence ({', '.join(train_missing)}).",
                    )
                )

    return warnings


def _project_state_and_delta(
    current_state: EmployeeExpenseState,
    candidate: CandidateClaimInput,
) -> tuple[EmployeeExpenseState, ExpenseDelta]:
    """Apply candidate bills in memory to produce projected_state and expense_delta."""
    delta_by_cat: dict[str, Decimal] = defaultdict(lambda: ZERO)
    delta_by_date: dict[date, Decimal] = defaultdict(lambda: ZERO)
    total_delta = ZERO

    cat_counts: dict[str, int] = {
        k: v.bill_count for k, v in current_state.category_totals.items()
    }
    cat_amounts: dict[str, Decimal] = {
        k: v.total_amount for k, v in current_state.category_totals.items()
    }

    daily_counts: dict[date, int] = {
        d.expense_date: d.bill_count for d in current_state.daily_totals
    }
    daily_amounts: dict[date, Decimal] = {
        d.expense_date: d.total_amount for d in current_state.daily_totals
    }
    daily_by_cat: dict[date, dict[str, Decimal]] = {
        d.expense_date: defaultdict(lambda: ZERO, d.by_category)
        for d in current_state.daily_totals
    }

    for bill in candidate.bills:
        cat = normalize_category(bill.category)
        amt = bill.amount if bill.amount is not None else ZERO

        total_delta = quantize_money(total_delta + amt)
        delta_by_cat[cat] = quantize_money(delta_by_cat[cat] + amt)

        cat_counts[cat] = cat_counts.get(cat, 0) + 1
        cat_amounts[cat] = quantize_money(cat_amounts.get(cat, ZERO) + amt)

        if bill.bill_date is not None:
            delta_by_date[bill.bill_date] = quantize_money(delta_by_date[bill.bill_date] + amt)
            daily_counts[bill.bill_date] = daily_counts.get(bill.bill_date, 0) + 1
            daily_amounts[bill.bill_date] = quantize_money(daily_amounts.get(bill.bill_date, ZERO) + amt)
            if bill.bill_date not in daily_by_cat:
                daily_by_cat[bill.bill_date] = defaultdict(lambda: ZERO)
            daily_by_cat[bill.bill_date][cat] = quantize_money(
                daily_by_cat[bill.bill_date][cat] + amt
            )

    projected_categories = {
        cat: CategorySummary(
            category=cat,
            bill_count=cat_counts[cat],
            total_amount=quantize_money(cat_amounts[cat]),
        )
        for cat in sorted(cat_amounts.keys())
    }

    projected_daily = [
        DailyExpenseSummary(
            expense_date=d,
            bill_count=daily_counts[d],
            total_amount=quantize_money(daily_amounts[d]),
            by_category={k: quantize_money(v) for k, v in sorted(daily_by_cat[d].items())},
        )
        for d in sorted(daily_amounts.keys())
    ]

    projected_status_counts = dict(current_state.claim_status_counts)
    projected_status_counts["submitted"] = projected_status_counts.get("submitted", 0) + 1

    projected_state = EmployeeExpenseState(
        employee_id=current_state.employee_id,
        employee_code=current_state.employee_code,
        grade=current_state.grade,
        department=current_state.department,
        policy_version=current_state.policy_version,
        as_of_date=current_state.as_of_date,
        active_claim_count=current_state.active_claim_count + 1,
        active_bill_count=current_state.active_bill_count + len(candidate.bills),
        rejected_claim_count=current_state.rejected_claim_count,
        claim_status_counts=dict(sorted(projected_status_counts.items())),
        total_active_amount=quantize_money(current_state.total_active_amount + total_delta),
        category_totals=projected_categories,
        daily_totals=projected_daily,
        historical_baseline=current_state.historical_baseline,
        policy_limits=current_state.policy_limits,
    )

    expense_delta = ExpenseDelta(
        total_amount_delta=quantize_money(total_delta),
        bill_count_delta=len(candidate.bills),
        by_category={k: quantize_money(v) for k, v in sorted(delta_by_cat.items())},
        by_date={k.isoformat(): quantize_money(v) for k, v in sorted(delta_by_date.items())},
    )

    return projected_state, expense_delta


def _compute_remaining_allowance(
    current_state: EmployeeExpenseState,
    candidate: CandidateClaimInput,
    limits: PolicyLimitSummary,
) -> RemainingAllowance:
    """Compute remaining allowance and overages for meals (by date) and hotels (by night)."""
    current_daily_meals: dict[date, Decimal] = {
        d.expense_date: d.by_category.get("meals", ZERO)
        for d in current_state.daily_totals
    }

    candidate_meal_dates: dict[date, Decimal] = defaultdict(lambda: ZERO)
    hotel_checks: list[HotelNightlyCheck] = []
    total_overage = ZERO

    for idx, bill in enumerate(candidate.bills):
        bill_ref = bill.bill_code or bill.bill_number or f"candidate-bill-{idx + 1}"
        cat = normalize_category(bill.category)

        if cat == "meals" and bill.bill_date is not None:
            amt = bill.amount if bill.amount is not None else ZERO
            candidate_meal_dates[bill.bill_date] = quantize_money(
                candidate_meal_dates[bill.bill_date] + amt
            )

        elif cat == "hotels":
            nightly_rate = _compute_hotel_nightly_rate(bill)
            cap = limits.hotel_nightly_cap_without_approval_inr
            prior_ref = bill.supporting_info.get("prior_approval_ref")
            has_ref = isinstance(prior_ref, str) and bool(prior_ref.strip())
            prior_status = bill.supporting_info.get("prior_approval_status")
            prior_status_str = str(prior_status).strip().lower() if prior_status is not None else None

            remaining_hotel: Optional[Decimal] = None
            overage_hotel = ZERO
            if nightly_rate is not None and cap is not None:
                if nightly_rate <= cap:
                    remaining_hotel = quantize_money(cap - nightly_rate)
                else:
                    remaining_hotel = ZERO
                    if not has_ref:
                        overage_hotel = quantize_money(nightly_rate - cap)
                        total_overage = quantize_money(total_overage + overage_hotel)

            hotel_checks.append(
                HotelNightlyCheck(
                    bill_reference=bill_ref,
                    nightly_rate=nightly_rate,
                    cap_without_approval=cap,
                    remaining_without_approval=remaining_hotel,
                    overage=overage_hotel,
                    has_prior_approval_ref=has_ref,
                    prior_approval_status=prior_status_str,
                )
            )

    daily_meal_breakdowns: list[DailyMealAllowance] = []
    meal_cap = limits.meal_daily_cap_inr

    for b_date in sorted(candidate_meal_dates.keys()):
        cur_amt = quantize_money(current_daily_meals.get(b_date, ZERO))
        cand_amt = quantize_money(candidate_meal_dates[b_date])
        proj_amt = quantize_money(cur_amt + cand_amt)

        remaining_meal: Optional[Decimal] = None
        overage_meal = ZERO
        within_limit: Optional[bool] = None

        if meal_cap is not None:
            within_limit = proj_amt <= meal_cap
            if proj_amt <= meal_cap:
                remaining_meal = quantize_money(meal_cap - proj_amt)
            else:
                remaining_meal = ZERO
                overage_meal = quantize_money(proj_amt - meal_cap)
                total_overage = quantize_money(total_overage + overage_meal)

        daily_meal_breakdowns.append(
            DailyMealAllowance(
                bill_date=b_date,
                daily_cap=meal_cap,
                current_amount=cur_amt,
                candidate_amount=cand_amt,
                projected_amount=proj_amt,
                remaining_allowance=remaining_meal,
                overage=overage_meal,
                within_limit=within_limit,
            )
        )

    return RemainingAllowance(
        daily_meals=daily_meal_breakdowns,
        hotel_stays=hotel_checks,
        total_overage=quantize_money(total_overage),
    )


class ClaimTwinSimulator:
    """Read-only Digital Twin simulator for candidate expense claims."""

    def __init__(
        self,
        evaluator: Optional[ComplianceEvaluatorProtocol] = None,
    ) -> None:
        self.evaluator: ComplianceEvaluatorProtocol = evaluator or TwinPreviewEvaluator()

    def simulate(
        self,
        db: Session,
        candidate: CandidateClaimInput,
        *,
        reference_date: Optional[date] = None,
    ) -> SimulationResult:
        """Simulate a candidate claim against PostgreSQL state in strict read-only mode."""
        ref_date = reference_date or candidate.submission_date or candidate.travel_end_date

        with ensure_readonly_session(db) as ro_db:
            current_state = get_employee_expense_state(
                ro_db,
                employee_id=candidate.employee_id,
                employee_code=candidate.employee_code,
                policy_version=candidate.policy_version,
                as_of_date=ref_date,
            )
            duplicate_warnings = find_duplicate_bill_matches(
                ro_db,
                candidate.bills,
                employee_id=current_state.employee_id,
            )

        evidence_warnings = _inspect_candidate_evidence(
            candidate,
            current_state.policy_limits,
        )
        projected_state, expense_delta = _project_state_and_delta(
            current_state,
            candidate,
        )
        remaining_allowance = _compute_remaining_allowance(
            current_state,
            candidate,
            current_state.policy_limits,
        )

        # Evaluator receives an immutable snapshot with no DB session, preventing any writes.
        engine_input = DecisionEngineInput(
            candidate_claim=candidate,
            current_state=current_state,
            projected_state=projected_state,
            policy_limits=current_state.policy_limits,
            remaining_allowance=remaining_allowance,
            duplicate_warnings=duplicate_warnings,
            evidence_warnings=evidence_warnings,
        )
        engine_output = self.evaluator.evaluate(engine_input)

        return SimulationResult(
            employee_id=current_state.employee_id,
            employee_code=current_state.employee_code,
            policy_version=current_state.policy_version,
            reference_date=ref_date,
            current_state=current_state,
            projected_state=projected_state,
            expense_delta=expense_delta,
            remaining_allowance=remaining_allowance,
            overage=remaining_allowance.total_overage,
            triggered_rules=engine_output.triggered_rules,
            duplicate_warnings=duplicate_warnings,
            evidence_warnings=evidence_warnings,
            projected_decision=engine_output.decision,
            projected_db_status=to_db_decision_status(engine_output.decision),
            rationale=engine_output.rationale,
            evaluation_source=engine_output.evaluation_source,
            is_authoritative_decision=engine_output.is_authoritative_decision,
            requires_authoritative_engine=engine_output.requires_authoritative_engine,
            evaluation_disclaimer=engine_output.evaluation_disclaimer,
        )

    def simulate_with_fresh_session(
        self,
        candidate: CandidateClaimInput,
        *,
        engine: Optional[Engine] = None,
        session_factory: Optional[sessionmaker[Session]] = None,
        reference_date: Optional[date] = None,
    ) -> SimulationResult:
        """Run simulation inside a dedicated clean read-only SQLAlchemy session."""
        with open_readonly_session(session_factory=session_factory, engine=engine) as ro_db:
            return self.simulate(ro_db, candidate, reference_date=reference_date)
