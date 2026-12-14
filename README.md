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
