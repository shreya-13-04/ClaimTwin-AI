from types import SimpleNamespace

import pytest

from backend.app.rules.schemas import DecisionResult
from backend.app.services.llm_service import generate_explanation


@pytest.fixture
def decision():
    return DecisionResult(
        claim_id="TEST-001",
        decision="reject",
        primary_rule_id="MEAL-04",
        supporting_rule_ids=["MEAL-01", "MEAL-02"],
        reason="Daily meal total INR 1050 exceeds INR 800.",
        policy_version="v1",
    )


@pytest.fixture(autouse=True)
def configure_llm(monkeypatch):
    monkeypatch.setenv("LLM_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("LLM_MODEL", "openai/gpt-oss-20b")


def fake_client(content):
    def create(**kwargs):
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=content)
                )
            ]
        )

    return SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=create)
        )
    )


def test_valid_llm_explanation(decision):
    client = fake_client(
        '{"decision":"reject",'
        '"explanation":"MEAL-04 rejects expenses above the cap.",'
        '"rule_ids":["MEAL-04","MEAL-01","MEAL-02"]}'
    )

    output = generate_explanation(
        decision, allow_external=True, client=client
    )

    assert output.source == "llm"
    assert output.decision == "reject"


def test_llm_cannot_change_decision(decision):
    client = fake_client(
        '{"decision":"approve",'
        '"explanation":"Approved.",'
        '"rule_ids":["MEAL-04","MEAL-01","MEAL-02"]}'
    )

    output = generate_explanation(
        decision, allow_external=True, client=client
    )

    assert output.decision == "reject"
    assert output.source == "deterministic"
    assert output.fallback_reason == "decision_mismatch"


def test_fabricated_rule_rejected(decision):
    client = fake_client(
        '{"decision":"reject",'
        '"explanation":"Rejected under FAKE-99.",'
        '"rule_ids":["FAKE-99"]}'
    )

    output = generate_explanation(
        decision, allow_external=True, client=client
    )

    assert output.source == "deterministic"
    assert output.fallback_reason == "invalid_rule_citations"


def test_unknown_rule_in_text(decision):
    client = fake_client(
        '{"decision":"reject",'
        '"explanation":"Rejected under FAKE-99.",'
        '"rule_ids":["MEAL-04","MEAL-01","MEAL-02"]}'
    )

    output = generate_explanation(
        decision, allow_external=True, client=client
    )

    assert output.source == "deterministic"
    assert output.fallback_reason == "unknown_rule_in_explanation"


def test_invalid_json_fallback(decision):
    output = generate_explanation(
        decision,
        allow_external=True,
        client=fake_client("not valid JSON"),
    )

    assert output.source == "deterministic"
    assert output.explanation == decision.reason


def test_api_failure_fallback(decision):
    def fail(**kwargs):
        raise TimeoutError("API unavailable")

    client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=fail)
        )
    )

    output = generate_explanation(
        decision, allow_external=True, client=client
    )

    assert output.source == "deterministic"
    assert output.decision == decision.decision


def test_disabled_llm(decision, monkeypatch):
    monkeypatch.setenv("LLM_ENABLED", "false")

    output = generate_explanation(
        decision, allow_external=True
    )

    assert output.source == "deterministic"
    assert output.fallback_reason == "llm_disabled"


def test_external_processing_requires_permission(decision):
    output = generate_explanation(decision)

    assert output.source == "deterministic"
    assert output.fallback_reason == (
        "external_processing_not_authorized"
    )


def test_original_decision_unchanged(decision):
    before = decision.model_dump()

    generate_explanation(
        decision,
        allow_external=True,
        client=fake_client("invalid response"),
    )

    assert decision.model_dump() == before
