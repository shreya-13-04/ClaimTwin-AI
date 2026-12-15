# ClaimTwin AI – Intelligent Expense Compliance & Digital Twin System

ClaimTwin AI is an auditable, policy-driven expense reimbursement compliance platform built with **FastAPI**, **Pydantic v2**, **SQLAlchemy 2.x**, and **PostgreSQL**.

## Architectural Principles

1. **Deterministic compliance enforcement**: LLMs assist only with extraction and explanation—never independent approval or rejection.
2. **No silent fabrication**: Missing or ambiguous bill evidence produces `needs_more_info` rather than guessed values.
3. **Database-level integrity**: Duplicate bills are enforced at the PostgreSQL layer (`uq_bills_duplicate_fingerprint`), and cross-claim limits use SQL aggregations.
4. **Data-driven policy versioning**: Numbered policy rules (`v1`) live in `data/policies/` and PostgreSQL `policy_rules` so future versions (`v2`) require no hardcoded rule rewrites.
5. **100% synthetic data & sealed evaluation**: All claims, bills, employees, and 50,000 historical records are deterministically generated with isolated sealed evaluation labels.

---

## Quickstart & Reproducible Commands (Windows PowerShell)

### 1. Environment & PostgreSQL Setup

```powershell
Copy-Item .env.example .env
# Edit .env with local PostgreSQL credentials and matching DATABASE_URL

docker compose up -d postgres
docker compose ps
```

### 2. Run the FastAPI Backend

```powershell
.\.venv\Scripts\uvicorn.exe backend.app.main:app --reload
```

Endpoints:
- `http://127.0.0.1:8000/`
- `http://127.0.0.1:8000/health`
- `http://127.0.0.1:8000/version`
- `http://127.0.0.1:8000/docs`

### 3. Generate, Validate, and Load Synthetic Data (Milestone 3)

```powershell
.\.venv\Scripts\python.exe scripts\generate_synthetic_claims.py
.\.venv\Scripts\python.exe scripts\generate_historical_data.py
.\.venv\Scripts\python.exe scripts\validate_synthetic_data.py
.\.venv\Scripts\python.exe scripts\load_synthetic_data.py --reset-synthetic
```

### 4. Run Automated Tests

```powershell
.\.venv\Scripts\pytest.exe -v
```

---

## Key Documentation

- [DATA.md](DATA.md) — Synthetic datasets, distributions, seeds, and sealed evaluation protocol
- [docs/database-design.md](docs/database-design.md) — PostgreSQL schema, relationships, indexes, and daily meal SQL
- [docs/synthetic-data-design.md](docs/synthetic-data-design.md) — Synthetic data pipeline and policy versioning architecture
- [docs/query-plan-analysis.md](docs/query-plan-analysis.md) — `EXPLAIN ANALYZE` query plans on 50,000 historical records
## Implemented Features

- **Receipt Extraction (M4):** TXT and PDF processing, structured evidence extraction, field-level confidence, provenance, and missing evidence detection.
- **Compliance Engine (M5):** Deterministic policy evaluation, policy retrieval, duplicate detection, cross-claim expense aggregation, and rule-based explanations.
- **Employee Digital Twin (M6):** Employee expense state, projected spending, remaining allowances, duplicate warnings, and read-only what-if simulations integrated with the M5 compliance engine.
- **API and Reviewer Interface (M7):** FastAPI endpoints, Streamlit dashboard, employee explorer, claim submission, simulation, human review workflow, and audit history.
- **Optional LLM Integration:** Policy-grounded explanations without allowing the LLM to independently determine compliance outcomes.

## Installation

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend/requirements.txt
pip install -r frontend/requirements.txt
```

Configure PostgreSQL credentials in `.env` using `.env.example` as a reference. Native PostgreSQL can also be used instead of Docker by applying `database/schema.sql` and `database/indexes.sql`.

## Launch the Application

Backend:

```powershell
python -m uvicorn backend.app.main:app --reload --port 8000 --env-file .env
```

Frontend (separate terminal):

```powershell
python -m streamlit run frontend/app.py
```

- Streamlit UI: http://localhost:8501
- FastAPI Swagger documentation: http://localhost:8000/docs

## Testing and Validation

Latest integrated regression results:

| Metric | Result |
|---|---:|
| Tests passed | 182 |
| Tests failed | 0 |
| Tests deselected | 1 |
| Deprecation warnings | 1 |

```powershell
python -m pytest -q -k "not test_repo_generated_datasets_and_50k_history_present"
```

Manual validation includes:

- PostgreSQL connectivity and development claim loading.
- Receipt upload and structured extraction.
- Compliance evaluation and decision persistence.
- Audit event persistence.
- Employee expense state and before/after visualizations.
- Read-only simulation checks against claim and bill records.
- Registration of the integrated M5 Digital Twin evaluator.

## Known Limitations

- Scanned receipts require a configured OCR implementation.
- Missing or ambiguous evidence requires further information.
- Claims without a stored declared total may require additional verification before approval.
- Production-grade authentication and authorization require further development.
- Historical dataset and sealed evaluation validation remain outstanding in the tested integration environment.
- Final sealed evaluation accuracy has not been established.

## Additional Documentation

- [Receipt Extraction](docs/extraction.md)
- [Policy and Decision Engine](docs/policy-and-decisions.md)
- [LLM Integration](docs/llm-integration.md)
- [AI Usage and Human Verification](AI_USAGE.md)

## Team

Team 10— ValueHealth AI Hackathon 2026**
## Team 10 - Member Contributions

| Member | Contributions |

| Shreya | Project foundation, PostgreSQL schema, synthetic data generation, policy setup and repository management (M1-M3). |
| Harsha | Receipt extraction, RAG, deterministic compliance engine, LLM integration and M5-M6 adapter (M4-M5). |
| Gnaneswar Reddy | Employee Digital Twin, what-if simulation, FastAPI endpoints, Streamlit UI, reviewer workflow, module integration and regression testing (M6-M7). |
## Final Project Documentation

- [Architecture](docs/architecture.md)
- [Database Design](docs/database-design.md)
- [API Reference](docs/api-reference.md)
- [Runbook](docs/runbook.md)
- [Known Limitations](docs/known-limitations.md)
- [Query Plan Analysis](docs/query-plan-analysis.md)
- [Dataset Documentation](DATA.md)
- [AI Usage](AI_USAGE.md)
