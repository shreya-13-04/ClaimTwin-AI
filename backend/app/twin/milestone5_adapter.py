"""Read-only adapter connecting the Digital Twin to Milestone 5."""

from decimal import Decimal
from dataclasses import dataclass, field
from datetime import date
from uuid import UUID, uuid4
from backend.app.extraction.fields import (
    normalize_field,
    normalize_category,
    validate_evidence,
)
from backend.app.extraction.schemas import BillFields
from backend.app.rules.engine import evaluate_claim
from backend.app.rules.registry import load_policy

from backend.app.twin.interfaces import (
    DecisionEngineInput,
    DecisionEngineOutput,
)
from backend.app.twin.schemas import TriggeredRule


def build_candidate_fields(bill, currency=None):
    """Normalize hypothetical inputs without inventing receipt evidence."""

    info = bill.supporting_info
    ambiguities = []

    values = {
        "vendor": bill.vendor_name,
        "bill_number": bill.bill_number,
        "bill_date": bill.bill_date,
        "amount": bill.amount,
        "category": bill.category,
        "gstin": bill.gst_number,
        "currency": currency,
        "subtotal": info.get("subtotal"),
        "tax": info.get("tax"),
        "pickup_time": info.get("pickup_time"),
        "airport_travel": info.get("is_airport_travel"),
        "route": info.get("route"),
        "check_in": info.get("check_in_date"),
        "check_out": info.get("check_out_date"),
        "nights": info.get("nights"),
        "nightly_rate": info.get("nightly_rate"),
        "prior_approval_ref": info.get("prior_approval_ref"),
        "pnr": info.get("ticket_number"),
        "travel_date": info.get("ticket_travel_date"),
    }

    normalized = {}

    for name, value in values.items():
        if value is None or value == "":
            continue

        try:
            normalized[name] = {
                "value": normalize_field(name, str(value))
            }
        except ValueError:
            ambiguities.append(
                f"Invalid hypothetical field: {name}"
            )

    fields = BillFields.model_validate(normalized)

    missing_fields = validate_evidence(
        fields,
        ambiguities,
    )

    if not fields.currency.value:
        missing_fields.append("currency")

    if (
        bill.gst_itemized or info.get("gst_itemized")
    ) and not fields.gstin.value:
        missing_fields.append("gstin")

    missing_fields.extend(bill.missing_fields)

    if bill.extraction_status == "incomplete":
        ambiguities.append(
            "Candidate evidence is marked incomplete."
        )

    return (
        fields,
        list(dict.fromkeys(missing_fields)),
        list(dict.fromkeys(ambiguities)),
    )

def validate_policy_consistency(limits):
    """Check that M5 JSON and M6 database policies agree."""

    try:
        policy = load_policy(limits.policy_version)
    except (ValueError, OSError) as exc:
        return [f"Unable to load M5 policy: {exc}"]

    issues = []

    if not policy.is_effective(limits.reference_date):
        issues.append(
            "M5 policy is not effective on the simulation date."
        )

    expected_ids = {
        rule.rule_number for rule in policy.rules
    }

    actual_ids = set(limits.active_rule_numbers)

    for rule_id in sorted(expected_ids - actual_ids):
        issues.append(
            f"Database policy is missing rule {rule_id}."
        )

    for rule_id in sorted(actual_ids - expected_ids):
        issues.append(
            f"Unexpected database policy rule {rule_id}."
        )

    for rule in policy.rules:
        db_rule = limits.rules_by_number.get(
            rule.rule_number
        )

        if db_rule is None:
            issues.append(
                f"Missing database details for {rule.rule_number}."
            )
            continue

        if db_rule.get("category") != rule.category:
            issues.append(
                f"Category mismatch for {rule.rule_number}."
            )

        if (
            db_rule.get("structured_conditions")
            != rule.structured_conditions
        ):
            issues.append(
                f"Policy conditions mismatch for {rule.rule_number}."
            )

        if (
            db_rule.get("effective_from")
            != policy.effective_from.isoformat()
        ):
            issues.append(
                f"Effective start date mismatch for {rule.rule_number}."
            )

        expected_end = (
            policy.effective_to.isoformat()
            if policy.effective_to
            else None
        )

        if db_rule.get("effective_to") != expected_end:
            issues.append(
                f"Effective end date mismatch for {rule.rule_number}."
            )

    return list(dict.fromkeys(issues))

@dataclass
class HypotheticalClaimContext:
    claim_id: str
    claim_uuid: UUID
    employee_uuid: UUID
    policy_version: str
    category: str
    trip_purpose: str | None
    travel_start_date: date
    travel_end_date: date
    submission_date: date
    currency: str | None
    claimed_amount: Decimal | None


@dataclass
class HypotheticalBillContext:
    bill_id: str
    bill_uuid: UUID


@dataclass
class HypotheticalEvidence:
    fields: BillFields


@dataclass
class HypotheticalBillResult:
    bill_context: HypotheticalBillContext
    extraction: HypotheticalEvidence
    effective_category: str
    missing_fields: list[str] = field(
        default_factory=list
    )
    ambiguities: list[str] = field(
        default_factory=list
    )

    @property
    def needs_more_info(self):
        return bool(
            self.missing_fields or self.ambiguities
        )


@dataclass
class HypotheticalClaimResult:
    claim_context: HypotheticalClaimContext
    bills: list[HypotheticalBillResult]
    missing_fields: list[str] = field(
        default_factory=list
    )
    ambiguities: list[str] = field(
        default_factory=list
    )

    @property
    def needs_more_info(self):
        return bool(
            self.missing_fields
            or self.ambiguities
            or any(
                bill.needs_more_info
                for bill in self.bills
            )
        )


def build_meal_total_provider(engine_input):
    """Return existing meal expenditure from the Twin snapshot."""

    daily_totals = {
        item.expense_date: item.by_category.get(
            "meals",
            Decimal("0.00"),
        )
        for item in engine_input.current_state.daily_totals
    }

    def provider(employee_id, bill_date, claim_id):
        if employee_id != engine_input.current_state.employee_id:
            raise ValueError("Employee snapshot mismatch")

        return daily_totals.get(
            bill_date,
            Decimal("0.00"),
        )

    return provider

def build_duplicate_provider(engine_input):
    """Reuse read-only duplicate warnings from the Twin snapshot."""

    warnings = tuple(engine_input.duplicate_warnings)

    def provider(item):
        bill_reference = item.bill_context.bill_id

        matches = [
            warning
            for warning in warnings
            if warning.bill_reference == bill_reference
        ]

        # Exact duplicates take priority.
        for warning in matches:
            if (
                warning.severity == "exact"
                and warning.source != "claim_history"
            ):
                return (
                    "reject",
                    "GEN-01",
                    warning.message,
                )

        # Suspicious or historical matches require review.
        for warning in matches:
            return (
                "needs_more_info",
                "GEN-01",
                warning.message,
            )

        return None

    return provider

class Milestone5TwinEvaluator:
    """Connect hypothetical Twin claims to the deterministic M5 engine."""

    @staticmethod
    def _review(message, rule_id="GEN-03"):
        return DecisionEngineOutput(
            decision="needs_more_info",
            triggered_rules=[
                TriggeredRule(
                    rule_number=rule_id,
                    category="general",
                    status="needs_verification",
                    message=message,
                )
            ],
            rationale=message,
            evaluation_source="twin_preview_fallback",
            is_authoritative_decision=False,
            requires_authoritative_engine=True,
            evaluation_disclaimer=(
                "Authoritative evaluation could not be completed."
            ),
        )

    def evaluate(
        self,
        engine_input: DecisionEngineInput,
    ) -> DecisionEngineOutput:

        claim = engine_input.candidate_claim
        limits = engine_input.policy_limits

        # 1. Verify policy consistency.
        issues = validate_policy_consistency(limits)

        if issues:
            return self._review(
                "; ".join(issues),
                rule_id="GEN-05",
            )

        if claim.policy_version != limits.policy_version:
            return self._review(
                "Candidate and snapshot policy versions differ.",
                rule_id="GEN-05",
            )

        # 2. Establish the expense category.
        try:
            categories = {
                normalize_category(bill.category)
                for bill in claim.bills
            }

            if claim.category:
                categories.add(
                    normalize_category(claim.category)
                )

        except ValueError as exc:
            return self._review(str(exc))

        if len(categories) != 1:
            return self._review(
                "Mixed-category claims require separate evaluation."
            )

        category = next(iter(categories))

        # M6 does not yet supply stored PNR matches.
        if category == "train":
            return self._review(
                "Train evaluation requires stored PNR verification."
            )

        # 3. Establish the declared currency.
        currency = None

        if claim.currency:
            try:
                currency = normalize_field(
                    "currency",
                    claim.currency,
                )
            except ValueError as exc:
                return self._review(str(exc))

        # 4. Construct an in-memory claim context.
        claim_context = HypotheticalClaimContext(
            claim_id="HYPOTHETICAL-CLAIM",
            claim_uuid=uuid4(),
            employee_uuid=engine_input.current_state.employee_id,
            policy_version=claim.policy_version,
            category=category,
            trip_purpose=claim.trip_purpose,
            travel_start_date=claim.travel_start_date,
            travel_end_date=claim.travel_end_date,
            submission_date=limits.reference_date,
            currency=currency,
            claimed_amount=claim.claimed_amount,
        )

        bill_results = []
        approval_statuses = {}
        references = set()

        # 5. Convert candidate bills into M5 evidence.
        for index, bill in enumerate(claim.bills):

            bill_reference = (
                bill.bill_code
                or bill.bill_number
                or f"candidate-bill-{index + 1}"
            )

            if bill_reference in references:
                return self._review(
                    "Candidate bill references must be unique."
                )

            references.add(bill_reference)

            fields, missing, ambiguities = (
                build_candidate_fields(
                    bill,
                    currency=currency,
                )
            )

            if bill.vendor_normalized and fields.vendor.value:
                declared_vendor = " ".join(
                    bill.vendor_normalized.lower().split()
                )
                actual_vendor = " ".join(
                    fields.vendor.value.lower().split()
                )

                if declared_vendor != actual_vendor:
                    ambiguities.append(
                        "Conflicting vendor identity."
                    )

            bill_results.append(
                HypotheticalBillResult(
                    bill_context=HypotheticalBillContext(
                        bill_id=bill_reference,
                        bill_uuid=uuid4(),
                    ),
                    extraction=HypotheticalEvidence(
                        fields=fields,
                    ),
                    effective_category=category,
                    missing_fields=missing,
                    ambiguities=ambiguities,
                )
            )

            status = bill.supporting_info.get(
                "prior_approval_status"
            )

            if status is not None:
                approval_statuses[bill_reference] = str(
                    status
                )

        # 6. Preserve missing or conflicting evidence.
        claim_issues = [
            warning.message
            for warning in engine_input.evidence_warnings
        ]

        total = sum(
            (
                item.extraction.fields.amount.value
                or Decimal("0.00")
                for item in bill_results
            ),
            Decimal("0.00"),
        )

        if claim.claimed_amount is None:
            claim_issues.append(
                "Declared claim amount is missing."
            )

        elif abs(
            claim.claimed_amount - total
        ) > Decimal("0.01"):
            claim_issues.append(
                "Declared claim amount does not match bill total."
            )

        extraction = HypotheticalClaimResult(
            claim_context=claim_context,
            bills=bill_results,
            ambiguities=claim_issues,
        )

        # 7. Execute the actual M5 engine.
        result = evaluate_claim(
            None,
            extraction,
            approval_statuses=approval_statuses,
            duplicate_provider=build_duplicate_provider(
                engine_input
            ),
            meal_total_provider=build_meal_total_provider(
                engine_input
            ),
        )

        # 8. Translate M5 rule checks into M6 output.
        status_map = {
            "pass": "passed",
            "fail": "violated",
            "review": "needs_verification",
            "not_applicable": "info",
        }

        triggered_rules = [
            TriggeredRule(
                rule_number=check.rule_id,
                category=limits.rules_by_number.get(
                    check.rule_id, {}
                ).get("category", "general"),
                status=status_map[check.result],
                message=check.explanation,
            )
            for check in result.checks
        ]

        return DecisionEngineOutput(
            decision=result.decision,
            triggered_rules=triggered_rules,
            rationale=result.reason,
            evaluation_source="milestone5_engine",
            is_authoritative_decision=True,
            requires_authoritative_engine=False,
            evaluation_disclaimer=(
                "Evaluated by the deterministic M5 engine "
                "using hypothetical evidence and a read-only "
                "Digital Twin snapshot. No claim was submitted."
            ),
        )