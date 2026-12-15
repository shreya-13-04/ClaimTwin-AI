import json
from pathlib import Path
from sqlalchemy import text

from backend.app.database import get_session_factory
from backend.app.extraction.claim_service import extract_claim
from backend.app.rules.engine import evaluate_claim
from backend.app.services.llm_service import generate_explanation

root = Path("data/synthetic")

print("=" * 55)
print("       CLAIMTWIN AI - EXPENSE CLAIM CHECKER")
print("       Powered by Groq GPT-OSS 20B")
print("=" * 55)

while True:
    claim_id = input(
        "\nEnter claim ID (or exit): "
    ).strip().upper()

    if claim_id == "EXIT":
        break

    if claim_id.isdigit():
        claim_id = f"DEV-CLM-{int(claim_id):04d}"

    path = root / "claims/claim_forms" / f"{claim_id}.json"

    if not path.is_file():
        print("Claim not found. Enter a number from 1 to 70.")
        continue

    try:
        payload = json.loads(
            path.read_text(encoding="utf-8-sig")
        )

        approval_statuses = {
            bill["bill_id"]: (
                bill.get("supporting_info") or {}
            ).get("prior_approval_status")
            for bill in payload["bills"]
        }

        extraction = extract_claim(path, root)

        print("\n========== DOCUMENT EXTRACTION ==========")
        print("Claim:", extraction.claim_context.claim_id)
        print("Category:", extraction.claim_context.category)
        print("Declared amount:", extraction.claim_context.claimed_amount)
        print("Extracted amount:", extraction.extracted_total)
        print("Missing fields:", extraction.missing_fields)
        print("Ambiguities:", extraction.ambiguities)

        for bill in extraction.bills:
            fields = bill.extraction.fields

            print("\nBill:", bill.bill_context.bill_id)

            for name in [
                "vendor",
                "bill_number",
                "bill_date",
                "amount",
                "gstin",
            ]:
                field = getattr(fields, name, None)
                print(
                    name,
                    ":",
                    getattr(field, "value", None),
                )

        with get_session_factory()() as db:
            db.execute(text("SET TRANSACTION READ ONLY"))

            result = evaluate_claim(
                db,
                extraction,
                approval_statuses=approval_statuses,
            )

            db.rollback()

        print("\n========== POLICY DECISION ==========")
        print("Decision:", result.decision.upper())
        print("Reason:", result.reason)
        print("Primary rule:", result.primary_rule_id)
        print("Policy citations:", result.rule_ids)
        print("Policy version:", result.policy_version)
        print("Human review:", result.requires_human_review)

        print("\nGenerating AI explanation...")

        explanation = generate_explanation(
            result,
            allow_external=True,
        )

        print("\n========== AI EXPLANATION ==========")
        print(explanation.explanation)
        print("Source:", explanation.source)
        print("Model:", explanation.model)
        print("Fallback:", explanation.fallback_reason)

        print("\nEvaluation completed successfully.")
        print("Database records unchanged.")

    except Exception as exc:
        print("Evaluation error:", type(exc).__name__)

print("\nThank you for using ClaimTwin AI.")
