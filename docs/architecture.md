# System Architecture

ClaimTwin AI is a policy-driven expense compliance system.

## Components

- Streamlit: Dashboard, employee explorer, simulation and reviewer interface.
- FastAPI: Claim submission, extraction, evaluation and review endpoints.
- Extraction: Structured receipt evidence from TXT and PDF documents.
- Policy Engine: Policy retrieval and deterministic compliance decisions.
- Digital Twin: Read-only employee expense state and projected spending.
- PostgreSQL: Claims, bills, employees, policies, decisions and audit records.
- Optional LLM: Policy-grounded explanations.

## Data Flow

Receipt -> Extraction -> Evidence Validation -> Policy Retrieval
-> Deterministic Evaluation -> Decision and Audit Record

Candidate Claim -> Employee State -> Digital Twin Simulation
-> Projected State -> Compliance Decision

Simulations do not persist hypothetical claims.
LLMs do not independently approve or reject expenses.

## Database Design

See database-design.md and query-plan-analysis.md.
