from unittest.mock import patch

from backend.app.rules.schemas import DecisionResult
from backend.app.services.explained_decision_service import (
    evaluate_with_explanation,
)


def test_combined_decision_workflow():
    result = DecisionResult(
        claim_id="TEST-001",
        decision="reject",
        primary_rule_id="MEAL-04",
        supporting_rule_ids=["MEAL-01", "MEAL-02"],
        reason="Daily meal total exceeds INR 800.",
        policy_version="v1",
    )

    with patch(
        "backend.app.services.explained_decision_service.evaluate_claim",
        return_value=result,
    ) as engine:
        output = evaluate_with_explanation(
            db=None,
            extraction=None,
            allow_external=False,
        )

    engine.assert_called_once()

    assert output.decision == result
    assert output.explanation.decision == "reject"
    assert output.explanation.source == "deterministic"
    assert output.explanation.rule_ids == result.rule_ids
