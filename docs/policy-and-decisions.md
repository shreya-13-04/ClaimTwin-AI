
# Milestone 5 — Policy RAG and Decision Engine

## Overview

ClaimTwin AI evaluates structured expense evidence against
versioned reimbursement policies using deterministic rules.

The decision engine does not require an external LLM API.

## Policy registry

- Loads versioned policy JSON.
- Validates rule identifiers and policy effective dates.
- Supports category normalization.
- Loads 20 numbered rules from policy v1.

## Policy retrieval

Rule-level lexical retrieval ranks relevant policy clauses.

Retrieval filters by policy version, category and effective date.
Mandatory general rules are retained without top-k truncation.

## Decision rules

### General

- Exact duplicate fingerprint rejection.
- Conflicting fingerprint and repeated PNR review.
- Missing or ambiguous evidence handling.
- Numbered policy citations.

### Meals

- INR 800 daily employee reimbursement limit.
- SQL aggregation across non-rejected claims.
- Current claim receipts aggregated separately.
- Decimal monetary arithmetic.

### Cabs

- Eligible night travel from 21:00 to 04:59.
- Airport travel eligibility.
- Business purpose requirement.

### Hotels

- INR 4000 nightly reimbursement limit.
- Prior approval evidence for higher rates.
- Missing approval documentation distinguished from
  explicitly absent approval.

### Trains

- Business purpose validation.
- Travel date within the declared trip window.
- PNR, route and fare evidence requirements.

## Decision outcomes

- approve
- reject
- needs_more_info

Outcomes are mapped to existing PostgreSQL claim statuses.

## Persistence

Decisions and claim status changes are stored transactionally.

Audit events preserve:

- Decision identifier
- Policy version
- Rule identifiers
- Decision reasoning
- Evidence references
- Rule checks
- Extraction version
- Decision engine version

Engine version: decision-engine-v1

## Development evaluation

Read-only evaluation:

    python -m scripts.evaluate_dev_claims

Persist development decisions:

    python -m scripts.evaluate_dev_claims --persist

The persistence batch refuses to execute if decisions
already exist.

All claims are evaluated before claim statuses are changed.

## Verified development results

- 70 claims evaluated
- 23 approved
- 22 rejected
- 25 requiring additional information
- 153 automated tests passed before batch persistence
- 1 dataset-presence test deselected

These results represent decision distributions, not
measured classification accuracy.

## Limitations

- Historical ledger integration remains incomplete.
- Duplicate chronology relies on submission timestamps
  and existing bill records.
- Exact duplicate detection uses the stored canonical bill.
- Same-time submissions may require manual review.
- Business-purpose classification uses limited heuristics.
- Concurrent decision processing requires further hardening.
- Development evaluation is not sealed-set evaluation.
- No calibrated decision confidence score is produced.
- Batch results use the initial ledger state.

## Optional LLM-powered explanations

Groq-hosted GPT-OSS 20B provides policy-grounded explanations
without changing deterministic decisions or financial records.

See [LLM integration](llm-integration.md) for configuration,
service interfaces, safety controls, tests and limitations.
