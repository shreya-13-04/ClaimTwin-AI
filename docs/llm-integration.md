# LLM-Powered Policy Explanations

## Overview

ClaimTwin AI uses Groq-hosted GPT-OSS 20B to generate
policy-grounded explanations of deterministic decisions.

The LLM is an optional language layer, not a financial
decision authority.

## Architecture

1. Extract and validate receipt evidence.
2. Retrieve applicable versioned policy rules.
3. Evaluate deterministic rules and PostgreSQL checks.
4. Retrieve the cited policy clauses.
5. Generate a grounded explanation using GPT-OSS 20B.
6. Validate the response and fall back when necessary.

## Configuration

Install dependencies:

    python -m pip install -r backend/requirements.txt

Configure the local .env file:

    LLM_ENABLED=true
    LLM_PROVIDER=groq
    LLM_MODEL=openai/gpt-oss-20b
    GROQ_API_KEY=<your-private-key>

The API key must never be committed.

No GPU, CUDA installation or local model download is required.

## Implementation

- backend/app/services/llm_service.py
- backend/app/services/explained_decision_service.py
- tests/test_llm_service.py
- tests/test_explained_decision_service.py

## Service interface

    from backend.app.services.explained_decision_service import (
        evaluate_with_explanation,
    )

    output = evaluate_with_explanation(
        db,
        extraction,
        approval_statuses=approval_statuses,
        allow_external=False,
    )

The output contains:

- Original deterministic DecisionResult
- Generated or deterministic explanation
- Policy version
- Rule citations
- Explanation source
- Model identifier
- Fallback reason

External processing is disabled unless explicitly authorized.

For authorized synthetic development data, callers may
set allow_external=True.

The service does not persist decisions or commit transactions.
The caller remains responsible for transaction management.

## Safety and reliability

- The LLM cannot modify the authoritative decision.
- Policy clauses are retrieved from the versioned registry.
- Structured responses are validated with Pydantic.
- Mismatched decisions and invalid rule citations are rejected.
- API failures and malformed responses trigger fallback.
- External requests use a configured 15-second timeout.
- Automatic SDK retries are disabled.
- Raw receipts and employee identifiers are not directly
  included in the prompt.

Decision reasons may still contain sensitive information.
Callers must authorize and sanitize data before external use.

## Verified development results

- 10 LLM-related automated tests passed.
- 163 total selected automated tests passed.
- 1 dataset-presence test deselected.
- Live Groq inference verified.
- Live policy-grounded explanation verified.
- Persisted development decision explanation verified.
- Decision count unchanged: 70.
- Audit event count unchanged: 223.

## Limitations

- Generated explanations are advisory.
- Schema and citation validation cannot guarantee that
  every generated sentence is factually correct.
- Free API quotas and model availability may change.
- LLM-assisted receipt extraction is not implemented.
- API/UI exposure is left to the integration milestone.
- No sealed-set accuracy claims are made.
- Existing extraction and decision-engine limitations remain.

The deterministic decision and original reason remain
the authoritative compliance record.
