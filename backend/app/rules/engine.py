
"""Deterministic policy evaluation engine."""

from collections import defaultdict
from decimal import Decimal

from backend.app.rag.index import build_policy_index
from backend.app.rag.retriever import retrieve_rules

from .registry import load_policy
from .schemas import DecisionResult, EvidenceReference, RuleCheck

from .duplicates import detect_duplicate
from .meals import evaluate_meal, get_other_daily_meal_total
from .cabs import evaluate_cab
from .hotels import evaluate_hotel
from .trains import evaluate_train


def evaluate_claim(
    db,
    extraction,
    approval_statuses=None,
    *,
    duplicate_provider=None,
    meal_total_provider=None,
):
    context = extraction.claim_context
    policy = load_policy(context.policy_version)

    retrieved = retrieve_rules(
        build_policy_index(policy),
        category=context.category,
        policy_version=context.policy_version,
        claim_date=context.submission_date,
        query=context.trip_purpose or "",
    )

    if not retrieved:
        raise ValueError("No effective policy rules available")

    available_ids = {
        item.rule.rule_id for item in retrieved
    }

    checks = []
    findings = []
    references = []

    def record(outcome, rule_id, reason, inputs=None):
        if rule_id not in available_ids:
            raise ValueError(
                f"Rule {rule_id} is not applicable"
            )

        findings.append((outcome, rule_id, reason))

        checks.append(
            RuleCheck(
                rule_id=rule_id,
                result={
                    "approve": "pass",
                    "reject": "fail",
                    "needs_more_info": "review",
                }[outcome],
                explanation=reason,
                inputs=inputs or {},
            )
        )

    for item in extraction.bills:
        fields = item.extraction.fields

        for name in (
            "vendor", "bill_number", "bill_date",
            "amount", "gstin", "pickup_time",
            "airport_travel", "nightly_rate",
            "prior_approval_ref", "pnr",
            "travel_date", "route",
        ):
            field = getattr(fields, name)

            if field.value is not None:
                references.append(
                    EvidenceReference(
                        bill_code=item.bill_context.bill_id,
                        source_file=field.source_file,
                        source_page=field.source_page,
                        field_name=name,
                    )
                )

        if duplicate_provider is not None:
            duplicate = duplicate_provider(item)
        else:
            duplicate = detect_duplicate(db, item)

        if duplicate:
            record(*duplicate)

    if extraction.needs_more_info:
        issues = [
            *extraction.missing_fields,
            *extraction.ambiguities,
        ]

        for item in extraction.bills:
            issues.extend(item.missing_fields)
            issues.extend(item.ambiguities)

        record(
            "needs_more_info",
            "GEN-03",
            "Incomplete or ambiguous evidence: "
            + "; ".join(dict.fromkeys(issues)),
        )

    if (context.currency or "").upper() != "INR":
        record(
            "needs_more_info",
            "GEN-03",
            "INR currency must be established before applying monetary limits.",
        )

    if not findings:
        daily_meals = defaultdict(
            lambda: Decimal("0.00")
        )

        for item in extraction.bills:
            fields = item.extraction.fields
            category = item.effective_category

            if category == "meals":
                daily_meals[fields.bill_date.value] += (
                    fields.amount.value
                )

            elif category == "cab":
                record(*evaluate_cab(
                    fields,
                    context.trip_purpose,
                    policy,
                ))

            elif category == "hotel":
                status = (approval_statuses or {}).get(
                    item.bill_context.bill_id
                )

                record(*evaluate_hotel(
                    fields,
                    context.trip_purpose,
                    policy,
                    approval_status=status,
                ))

            elif category == "train":
                record(*evaluate_train(
                    fields,
                    context,
                    policy,
                ))

            else:
                record(
                    "needs_more_info",
                    "GEN-03",
                    "Expense category could not be established.",
                )

        for bill_date, current_total in daily_meals.items():
            if meal_total_provider is not None:
                other_total = meal_total_provider(
                    context.employee_uuid,
                    bill_date,
                    context.claim_uuid,
                )
            else:
                other_total = get_other_daily_meal_total(
                    db,
                    context.employee_uuid,
                    bill_date,
                    context.claim_uuid,
                )

            combined = current_total + other_total

            record(
                *evaluate_meal(combined, policy),
                inputs={
                    "bill_date": str(bill_date),
                    "current_claim_total": str(current_total),
                    "other_claims_total": str(other_total),
                    "combined_total": str(combined),
                },
            )

    if not findings:
        record(
            "needs_more_info",
            "GEN-03",
            "No evaluable bill evidence.",
        )

    priority = {
        "approve": 0,
        "needs_more_info": 1,
        "reject": 2,
    }

    outcome, primary_rule, reason = max(
        findings,
        key=lambda item: priority[item[0]],
    )

    supporting = [
        "GEN-04",
        "GEN-05",
        *[item[1] for item in findings],
    ]

    if context.category == "meals" and primary_rule == "MEAL-04":
        supporting.extend(["MEAL-01", "MEAL-02"])

    return DecisionResult(
        claim_id=context.claim_id,
        decision=outcome,
        primary_rule_id=primary_rule,
        supporting_rule_ids=list(dict.fromkeys(
            rule for rule in supporting
            if rule != primary_rule
        )),
        reason="; ".join(dict.fromkeys(
            item[2] for item in findings
        )),
        policy_version=context.policy_version,
        evidence_refs=references,
        checks=checks,
    )
