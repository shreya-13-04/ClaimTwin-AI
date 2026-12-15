# Runbook

## Environment

Python virtual environment and PostgreSQL 16.

## Setup

1. Create and activate a Python virtual environment.
2. Install backend/requirements.txt and frontend/requirements.txt.
3. Configure .env using .env.example.
4. Start PostgreSQL using Docker Compose or native PostgreSQL.
5. Apply database/schema.sql and database/indexes.sql
   when configuring a fresh native database.
6. Load the existing synthetic development data.

python scripts/load_synthetic_data.py --claims-only

## Start Backend

python -m uvicorn backend.app.main:app --reload --port 8000 --env-file .env

## Start Frontend

python -m streamlit run frontend/app.py

## Regression Tests

python -m pytest -q -k "not test_repo_generated_datasets_and_50k_history_present"

Latest integrated result: 182 passed, 1 deselected,
1 deprecation warning.

Use a separate test database for integration testing.
Do not reset existing data or regenerate sealed datasets
during final evaluation.

## Troubleshooting

- Database errors: verify PostgreSQL and DATABASE_URL.
- Frontend connection errors: verify backend port 8000.
- Missing evidence: inspect extraction validation results.
- Missing datasets: obtain the original generated artifacts.
