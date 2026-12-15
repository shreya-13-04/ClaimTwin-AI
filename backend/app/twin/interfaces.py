"""Integration interfaces for the Milestone 5 deterministic decision engine.

Defines a strict read-only evaluation boundary so Milestone 5 can be plugged in
without modifying Digital Twin state loading or allowing the evaluator adapter
to write claims, decisions, or audit events to PostgreSQL.
"""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal
from typing import Literal, Optional, Protocol, runtime_checkable

from backend.app.twin.schemas import (
    CandidateClaimInput,
    DbDecisionLiteral,
    DecisionLiteral,
    DuplicateWarning,
    EmployeeExpenseState,
    EvidenceWarning,
    PolicyLimitSummary,
    RemainingAllowance,
    TriggeredRule,
    TwinBaseModel,
    quantize_money,
)

API_TO_DB_DECISION_MAP: dict[DecisionLiteral, DbDecisionLiteral] = {
    "approve": "approved",
    "reject": "rejected",
    "needs_more_info": "needs_more_info",
}

DB_TO_API_DECISION_MAP: dict[str, DecisionLiteral] = {
    "approve": "approve",
    "approved": "approve",
    "reject": "reject",
    "rejected": "reject",
    "needs_more_info": "needs_more_info",
}


def to_db_decision_status(decision: str) -> DbDecisionLiteral:
    """Map API/policy decision vocabulary (approve/reject) to DB CHECK vocabulary."""
    normalized = decision.strip().lower()
    if normalized in ("approve", "approved"):
        return "approved"
    if normalized in ("reject", "rejected"):
        return "rejected"
    if normalized == "needs_more_info":
        return "needs_more_info"
    raise ValueError(f"Unsupported decision value: {decision!r}")


def to_api_decision(status_or_decision: str) -> DecisionLiteral:
    """Map DB decision/status vocabulary (approved/rejected) to API/policy vocabulary."""
    normalized = status_or_decision.strip().lower()
    if normalized not in DB_TO_API_DECISION_MAP:
        raise ValueError(f"Unsupported status/decision value: {status_or_decision!r}")
    return DB_TO_API_DECISION_MAP[normalized]


class DecisionEngineInput(TwinBaseModel):
    """Immutable snapshot passed to the Milestone 5 compliance evaluator (no DB session)."""

    candidate_claim: CandidateClaimInput
    current_state: EmployeeExpenseState
    projected_state: EmployeeExpenseState
    policy_limits: PolicyLimitSummary
    remaining_allowance: RemainingAllowance
    duplicate_warnings: list[DuplicateWarning] = []
    evidence_warnings: list[EvidenceWarning] = []


class DecisionEngineOutput(TwinBaseModel):
    """Structured compliance decision returned by a deterministic evaluator."""

    decision: DecisionLiteral
    triggered_rules: list[TriggeredRule]
    rationale: str
    evaluation_source: Literal["milestone5_engine", "twin_preview_fallback"]
    is_authoritative_decision: bool
    requires_authoritative_engine: bool
    evaluation_disclaimer: str


@runtime_checkable
class ComplianceEvaluatorProtocol(Protocol):
    """Port for plugging in the Milestone 5 deterministic rule engine.

    Implementations receive an immutable DecisionEngineInput snapshot rather than
    a SQLAlchemy Session, preventing persistence of claims, decisions, or audit events.
    """

    def evaluate(self, engine_input: DecisionEngineInput) -> DecisionEngineOutput:
        """Evaluate candidate compliance deterministically from simulation context."""
        ...


def _parse_hhmm(raw_time: object) -> Optional[time]:
    """Parse HH:MM or HH:MM:SS time strings strictly without guessing."""
    if not isinstance(raw_time, str):
        return None
    cleaned = raw_time.strip()
    if not cleaned:
        return None
    parts = cleaned.split(":")
    if len(parts) not in (2, 3):
        return None
    try:
        hour = int(parts[0])
        minute = int(parts[1])
        second = int(parts[2]) if len(parts) == 3 else 0
        return time(hour=hour, minute=minute, second=second)
    except ValueError:
        return None


def _normalize_category_local(category: str) -> str:
    cleaned = category.strip().lower()
    aliases = {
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
    return aliases.get(cleaned, cleaned)


class TwinPreviewEvaluator:
    """Explicitly non-authoritative preview evaluator for standalone Milestone 6 simulation.

    Used only when the Milestone 5 deterministic rule engine is not injected.
    Never issues an unconditional approval when required compliance signals are absent.
    """

    DISCLAIMER = (
        "Non-authoritative Digital Twin simulation preview. "
        "Connect the Milestone 5 deterministic rule engine for authoritative compliance decisions."
    )

    def evaluate(self, engine_input: DecisionEngineInput) -> DecisionEngineOutput:
        """Project a non-authoritative compliance outcome from state, caps, and warnings."""
        claim = engine_input.candidate_claim
        limits = engine_input.policy_limits
        triggered: list[TriggeredRule] = []
        reject_reasons: list[str] = []
        info_reasons: list[str] = []

        # 1. Policy rules availability check (GEN-05).
        if not limits.active_rule_numbers:
            triggered.append(
                TriggeredRule(
                    rule_number="GEN-05",
                    category="general",
                    status="needs_verification",
                    message=(
                        f"No active policy_rules found for policy_version={limits.policy_version!r} "
                        f"on {limits.reference_date.isoformat()}."
                    ),
                )
            )
            info_reasons.append(
                f"Policy rules unavailable for version {limits.policy_version!r}."
            )

        # 2. Exact duplicates -> reject; near-duplicates -> needs_more_info only (GEN-01).
        exact_dups = [w for w in engine_input.duplicate_warnings if w.severity == "exact"]
        near_dups = [w for w in engine_input.duplicate_warnings if w.severity == "near_duplicate"]
        if exact_dups:
            triggered.append(
                TriggeredRule(
                    rule_number="GEN-01",
                    category="general",
                    status="violated",
                    message=exact_dups[0].message,
                )
            )
            reject_reasons.append(exact_dups[0].message)
        elif near_dups:
            triggered.append(
                TriggeredRule(
                    rule_number="GEN-01",
                    category="general",
                    status="needs_verification",
                    message=near_dups[0].message,
                )
            )
            info_reasons.append(near_dups[0].message)

        # 3. Missing or ambiguous evidence -> needs_more_info (GEN-02/GEN-03/category rules).
        for warn in engine_input.evidence_warnings:
            triggered.append(
                TriggeredRule(
                    rule_number=warn.rule_id,
                    category="general",
                    status="needs_verification",
                    message=warn.message,
                )
            )
            info_reasons.append(warn.message)

        # 4. Daily meal cap checks (MEAL-01, MEAL-02, MEAL-04).
        for daily in engine_input.remaining_allowance.daily_meals:
            if daily.daily_cap is None:
                msg = (
                    f"Meal daily cap missing for policy_version={limits.policy_version!r}; "
                    "cannot evaluate meal cap compliance."
                )
                triggered.append(
                    TriggeredRule(
                        rule_number="MEAL-01",
                        category="meals",
                        status="needs_verification",
                        message=msg,
                    )
                )
                info_reasons.append(msg)
                continue
            if daily.projected_amount > daily.daily_cap:
                msg = (
                    f"Projected daily meal total ₹{daily.projected_amount} on "
                    f"{daily.bill_date.isoformat()} exceeds cap ₹{daily.daily_cap} "
                    f"(overage ₹{daily.overage})."
                )
                triggered.extend(
                    [
                        TriggeredRule(
                            rule_number="MEAL-01",
                            category="meals",
                            status="violated",
                            message=msg,
                        ),
                        TriggeredRule(
                            rule_number="MEAL-02",
                            category="meals",
                            status="info",
                            message="Cross-claim non-rejected daily meal aggregation applied.",
                        ),
                        TriggeredRule(
                            rule_number="MEAL-04",
                            category="meals",
                            status="violated",
                            message=msg,
                        ),
                    ]
                )
                reject_reasons.append(msg)
            else:
                msg = (
                    f"Projected daily meal total ₹{daily.projected_amount} on "
                    f"{daily.bill_date.isoformat()} is within cap ₹{daily.daily_cap} "
                    f"(remaining ₹{daily.remaining_allowance})."
                )
                triggered.extend(
                    [
                        TriggeredRule(
                            rule_number="MEAL-01",
                            category="meals",
                            status="passed",
                            message=msg,
                        ),
                        TriggeredRule(
                            rule_number="MEAL-02",
                            category="meals",
                            status="passed",
                            message="Cross-claim non-rejected daily meal aggregation applied.",
                        ),
                        TriggeredRule(
                            rule_number="MEAL-04",
                            category="meals",
                            status="passed",
                            message=msg,
                        ),
                    ]
                )

        # 5. Hotel nightly cap checks (HOTEL-01, HOTEL-02, HOTEL-04).
        for hotel in engine_input.remaining_allowance.hotel_stays:
            if hotel.cap_without_approval is None:
                msg = (
                    f"Hotel nightly cap missing for policy_version={limits.policy_version!r}; "
                    "cannot evaluate hotel cap compliance."
                )
                triggered.append(
                    TriggeredRule(
                        rule_number="HOTEL-01",
                        category="hotels",
                        status="needs_verification",
                        message=msg,
                    )
                )
                info_reasons.append(msg)
                continue
            if hotel.nightly_rate is None:
                continue
            if hotel.nightly_rate <= hotel.cap_without_approval:
                triggered.append(
                    TriggeredRule(
                        rule_number="HOTEL-01",
                        category="hotels",
                        status="passed",
                        message=(
                            f"Hotel nightly rate ₹{hotel.nightly_rate} is within "
                            f"₹{hotel.cap_without_approval} standard cap."
                        ),
                    )
                )
            else:
                if hotel.has_prior_approval_ref:
                    triggered.extend(
                        [
                            TriggeredRule(
                                rule_number="HOTEL-01",
                                category="hotels",
                                status="info",
                                message=f"Nightly rate ₹{hotel.nightly_rate} exceeds standard cap ₹{hotel.cap_without_approval}.",
                            ),
                            TriggeredRule(
                                rule_number="HOTEL-02",
                                category="hotels",
                                status="passed",
                                message="Prior approval reference provided for above-cap hotel rate.",
                            ),
                        ]
                    )
                elif hotel.prior_approval_status == "none":
                    msg = (
                        f"Hotel nightly rate ₹{hotel.nightly_rate} exceeds ₹{hotel.cap_without_approval} "
                        f"without prior approval (overage ₹{hotel.overage}/night)."
                    )
                    triggered.extend(
                        [
                            TriggeredRule(
                                rule_number="HOTEL-02",
                                category="hotels",
                                status="violated",
                                message=msg,
                            ),
                            TriggeredRule(
                                rule_number="HOTEL-04",
                                category="hotels",
                                status="violated",
                                message=msg,
                            ),
                        ]
                    )
                    reject_reasons.append(msg)
                else:
                    # Missing/pending prior_approval_ref already handled as evidence warning if omitted.
                    triggered.append(
                        TriggeredRule(
                            rule_number="HOTEL-02",
                            category="hotels",
                            status="needs_verification",
                            message=f"{hotel.bill_reference}: Above-cap hotel stay requires verified prior_approval_ref.",
                        )
                    )
                    info_reasons.append(
                        f"{hotel.bill_reference}: Above-cap hotel stay requires verified prior_approval_ref."
                    )

        # 6. Cab & Train quantitative/window preview checks (CAB-01/04, TRAIN-01/02).
        for idx, bill in enumerate(claim.bills):
            bill_ref = bill.bill_code or bill.bill_number or f"candidate-bill-{idx + 1}"
            cat = _normalize_category_local(bill.category)
            info = bill.supporting_info

            if cat == "cabs":
                is_airport = bool(info.get("is_airport_travel"))
                pickup_t = _parse_hhmm(info.get("pickup_time"))
                after_h = limits.cab_eligible_after_hour if limits.cab_eligible_after_hour is not None else 21
                before_h = limits.cab_eligible_before_hour if limits.cab_eligible_before_hour is not None else 5
                if is_airport:
                    triggered.append(
                        TriggeredRule(
                            rule_number="CAB-01",
                            category="cabs",
                            status="passed",
                            message=f"{bill_ref}: Eligible airport-related cab travel.",
                        )
                    )
                elif pickup_t is not None:
                    if pickup_t.hour >= after_h or pickup_t.hour < before_h:
                        triggered.append(
                            TriggeredRule(
                                rule_number="CAB-01",
                                category="cabs",
                                status="passed",
                                message=f"{bill_ref}: Pickup time {pickup_t.strftime('%H:%M')} is in eligible night window.",
                            )
                        )
                    else:
                        msg = (
                            f"{bill_ref}: Daytime cab at {pickup_t.strftime('%H:%M')} "
                            f"without airport justification is ineligible."
                        )
                        triggered.extend(
                            [
                                TriggeredRule(
                                    rule_number="CAB-01",
                                    category="cabs",
                                    status="violated",
                                    message=msg,
                                ),
                                TriggeredRule(
                                    rule_number="CAB-04",
                                    category="cabs",
                                    status="violated",
                                    message=msg,
                                ),
                            ]
                        )
                        reject_reasons.append(msg)

            elif cat == "trains":
                raw_travel_date = info.get("ticket_travel_date") or (
                    bill.bill_date.isoformat() if bill.bill_date else None
                )
                travel_dt: Optional[date] = None
                if isinstance(raw_travel_date, date):
                    travel_dt = raw_travel_date
                elif isinstance(raw_travel_date, str):
                    try:
                        travel_dt = date.fromisoformat(raw_travel_date)
                    except ValueError:
                        travel_dt = None

                is_personal = bool(info.get("is_personal_travel"))
                if is_personal:
                    msg = f"{bill_ref}: Personal/non-business train travel is ineligible."
                    triggered.extend(
                        [
                            TriggeredRule(rule_number="TRAIN-01", category="trains", status="violated", message=msg),
                            TriggeredRule(rule_number="TRAIN-02", category="trains", status="violated", message=msg),
                        ]
                    )
                    reject_reasons.append(msg)
                elif travel_dt is not None:
                    if claim.travel_start_date <= travel_dt <= claim.travel_end_date:
                        triggered.append(
                            TriggeredRule(
                                rule_number="TRAIN-01",
                                category="trains",
                                status="passed",
                                message=f"{bill_ref}: Ticket travel date {travel_dt.isoformat()} is within trip window.",
                            )
                        )
                    else:
                        msg = (
                            f"{bill_ref}: Train travel date {travel_dt.isoformat()} falls outside "
                            f"trip window [{claim.travel_start_date.isoformat()}, {claim.travel_end_date.isoformat()}]."
                        )
                        triggered.extend(
                            [
                                TriggeredRule(rule_number="TRAIN-01", category="trains", status="violated", message=msg),
                                TriggeredRule(rule_number="TRAIN-02", category="trains", status="violated", message=msg),
                            ]
                        )
                        reject_reasons.append(msg)

            elif cat not in ("meals", "hotels"):
                msg = f"{bill_ref}: Unsupported category {bill.category!r} cannot be approved by preview evaluator."
                triggered.append(
                    TriggeredRule(
                        rule_number="GEN-05",
                        category="general",
                        status="needs_verification",
                        message=msg,
                    )
                )
                info_reasons.append(msg)

        # Ensure GEN-04 audit citation is always present.
        if not triggered:
            triggered.append(
                TriggeredRule(
                    rule_number="GEN-04",
                    category="general",
                    status="needs_verification",
                    message="Insufficient compliance evaluation signals in preview mode.",
                )
            )
            info_reasons.append("Insufficient compliance evaluation signals in preview mode.")
        else:
            triggered.append(
                TriggeredRule(
                    rule_number="GEN-04",
                    category="general",
                    status="info",
                    message="Preview citations recorded (awaiting Milestone 5 authoritative engine).",
                )
            )

        # Deduplicate TriggeredRule entries while preserving order.
        seen_rules: set[tuple[str, str, str]] = set()
        deduped_rules: list[TriggeredRule] = []
        for rule in triggered:
            key = (rule.rule_number, rule.status, rule.message)
            if key not in seen_rules:
                seen_rules.add(key)
                deduped_rules.append(rule)

        # Precedence: reject on deterministic violation/exact duplicate -> needs_more_info -> provisional approve.
        # Guardrail: never issue unconditional approval when evaluation signals are incomplete.
        if reject_reasons:
            decision: DecisionLiteral = "reject"
            rationale = "Preview rejection: " + "; ".join(dict.fromkeys(reject_reasons))
        elif info_reasons:
            decision = "needs_more_info"
            rationale = "Preview requires additional info: " + "; ".join(dict.fromkeys(info_reasons))
        else:
            # Verify complete evaluation prerequisites before provisional approve.
            has_complete_extraction = all(
                b.extraction_status in (None, "complete") and not b.missing_fields
                for b in claim.bills
            )
            if not has_complete_extraction:
                decision = "needs_more_info"
                rationale = "Preview requires verification: incomplete extraction status reported."
            else:
                decision = "approve"
                rationale = (
                    "Provisional preview pass (non-authoritative): checked policy caps, "
                    "duplicate checks, and required fields passed; authoritative Milestone 5 evaluation pending."
                )

        return DecisionEngineOutput(
            decision=decision,
            triggered_rules=deduped_rules,
            rationale=rationale,
            evaluation_source="twin_preview_fallback",
            is_authoritative_decision=False,
            requires_authoritative_engine=True,
            evaluation_disclaimer=self.DISCLAIMER,
        )
