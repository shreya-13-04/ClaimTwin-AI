"""Combined deterministic evaluation and optional LLM explanation."""

from pydantic import BaseModel

from backend.app.rules.engine import evaluate_claim
from backend.app.rules.schemas import DecisionResult
from backend.app.services.llm_service import (
    ExplanationResult,
    generate_explanation,
)


class ExplainedDecision(BaseModel):
    decision: DecisionResult
    explanation: ExplanationResult


def evaluate_with_explanation(
    db,
    extraction,
    *,
    approval_statuses=None,
    allow_external: bool = False,
    client=None,
) -> ExplainedDecision:
    """Evaluate a claim and optionally generate a grounded explanation.

    Does not persist decisions or commit database transactions.
    The deterministic result remains authoritative.
    """

    result = evaluate_claim(
        db,
        extraction,
        approval_statuses=approval_statuses,
    )

    explanation = generate_explanation(
        result,
        allow_external=allow_external,
        client=client,
    )

    return ExplainedDecision(
        decision=result,
        explanation=explanation,
    )
