"""Integration adapters for ClaimTwin AI."""

from pathlib import Path

from backend.app.api.dependencies import (
    ExtractedBillRecord,
    ExtractedClaimResult,
)
from backend.app.api.uploads import (
    REPO_ROOT,
    DEFAULT_UPLOAD_DIR,
)
from backend.app.extraction.service import extract_bill


class Milestone4Extractor:

    def extract(self, *, claim_id, documents):
        records = []
        all_missing = []

        for document in documents:
            relative_path = Path(document["relative_path"])
            from backend.app.api import claims as claims_api

            root = claims_api.DEFAULT_UPLOAD_DIR.resolve()

            path = (REPO_ROOT / relative_path).resolve()

            if not path.is_relative_to(root):
                path = (root / relative_path).resolve()

            if not path.is_relative_to(root):
                raise ValueError("Invalid evidence path")

            if not path.is_file():
                alternate = (
                    root / relative_path
                ).resolve()

                if (
                    alternate.is_relative_to(root)
                    and alternate.is_file()
                ):
                    path = alternate

            result = extract_bill(
                path,
                claim_code=str(claim_id),
                bill_code=path.stem,
            )

            fields = result.fields

            missing = list(result.missing_fields)
            missing.extend(result.ambiguities)

            if fields.category.value is None:
                missing.append("category")

            missing = list(dict.fromkeys(missing))
            all_missing.extend(missing)

            records.append(
                ExtractedBillRecord(
                    vendor_name=fields.vendor.value,
                    bill_number=fields.bill_number.value,
                    bill_date=fields.bill_date.value,
                    amount=fields.amount.value,
                    category=fields.category.value or "",
                    gst_number=fields.gstin.value,
                    missing_fields=missing,
                    raw_extraction={
                        "latest_extraction":
                            result.model_dump(mode="json")
                    },
                )
            )

        return ExtractedClaimResult(
            extraction_status=(
                "incomplete"
                if all_missing or not records
                else "complete"
            ),
            bills=records,
            missing_fields=list(
                dict.fromkeys(all_missing)
            ),
        )
from backend.app.api.dependencies import ClaimEvaluationResult
from backend.app.models import Claim
from backend.app.extraction.schemas import ExtractionResult
from backend.app.extraction.claim_context import (
    ClaimContext,
    ClaimBillContext,
)
from backend.app.extraction.claim_service import (
    ClaimExtractionResult,
    reconcile_bill,
)
from backend.app.rules.engine import evaluate_claim
from backend.app.twin.state import open_readonly_session


class Milestone5Engine:

    def evaluate_claim(self, **kwargs):
        def review(reason):
            return ClaimEvaluationResult(
                decision="needs_more_info",
                reason=reason,
                rule_ids=["GEN-03"],
            )

        bills = kwargs["bills"]

        if not bills:
            return review("No bill evidence available.")

        contexts = []
        extracted = []
        categories = set()
        currencies = set()

        for bill in bills:
            raw = bill.get("raw_extraction") or {}
            latest = raw.get("latest_extraction") or {}
            payload = latest.get("extraction", latest)

            try:
                evidence = ExtractionResult.model_validate(
                    payload
                )
            except ValueError:
                return review(
                    "Structured receipt extraction required."
                )

            category = evidence.fields.category.value
            currency = evidence.fields.currency.value

            if not category or not currency:
                return review(
                    "Receipt category or currency missing."
                )

            categories.add(category)
            currencies.add(currency.upper())

            context = ClaimBillContext(
                bill_id=str(bill["bill_id"]),
                bill_uuid=bill["bill_id"],
                category=bill["category"],
                source_document=str(
                    evidence.bill_code or bill["bill_id"]
                ),
            )

            contexts.append(context)
            extracted.append(evidence)

        if len(categories) != 1 or currencies != {"INR"}:
            return review(
                "Mixed categories or unsupported currency."
            )

        with open_readonly_session() as db:
            claim = db.get(Claim, kwargs["claim_id"])

            if claim is None:
                return review("Claim record not found.")

            context = ClaimContext(
                claim_id=str(claim.claim_id),
                claim_uuid=claim.claim_id,
                employee_uuid=claim.employee_id,
                policy_version=kwargs["policy_version"],
                category=next(iter(categories)),
                trip_purpose=claim.trip_purpose,
                travel_start_date=claim.travel_start_date,
                travel_end_date=claim.travel_end_date,
                submission_date=claim.submitted_at.date(),
                currency="INR",
                claimed_amount=None,
                bills=contexts,
                source_file="database_claim",
            )

            reconciled = []

            for bill_context, evidence in zip(
                contexts, extracted
            ):
                evidence = evidence.model_copy(
                    update={
                        "claim_code": context.claim_id,
                        "bill_code": bill_context.bill_id,
                    }
                )

                reconciled.append(
                    reconcile_bill(
                        context,
                        bill_context,
                        evidence,
                    )
                )

            result = evaluate_claim(
                db,
                ClaimExtractionResult(
                    claim_context=context,
                    bills=reconciled,
                ),
            )

            decision = result.decision
            reason = result.reason
            rule_ids = result.rule_ids

            if decision == "approve":
                decision = "needs_more_info"
                reason += (
                    " Declared claim total is not stored "
                    "and requires verification."
                )
                rule_ids = list(
                    dict.fromkeys(rule_ids + ["GEN-03"])
                )

            return ClaimEvaluationResult(
                decision=decision,
                reason=reason,
                rule_ids=rule_ids,
            )