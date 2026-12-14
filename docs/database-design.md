# ClaimTwin AI – Database Design (Milestone 2)

This document describes the PostgreSQL relational schema, constraints, indexing strategy, duplicate bill prevention mechanism, SQL daily meal aggregation query, and local Docker setup for **ClaimTwin AI**.

---

## 1. Entity Descriptions

All primary keys use PostgreSQL native `UUID` (`gen_random_uuid()`), monetary values use exact `NUMERIC(12, 2)`, and timestamps use `TIMESTAMPTZ`.

### `employees`
Master employee profile used by deterministic compliance rules to look up grade-based reimbursement limits.
- `employee_id` (`UUID`, PK): Surrogate primary key.
- `employee_code` (`VARCHAR(64)`, UNIQUE, NOT NULL): Business employee identifier.
- `grade` (`VARCHAR(32)`, NOT NULL): Employee grade/band governing policy caps.
- `department` (`VARCHAR(100)`, NOT NULL): Department name for reporting/cost-center context.
- `created_at` (`TIMESTAMPTZ`, NOT NULL): Record creation timestamp.

### `claims`
Reimbursement claim header linking an employee's trip to a specific policy version and workflow status.
- `claim_id` (`UUID`, PK): Surrogate primary key.
- `employee_id` (`UUID`, FK -> `employees.employee_id`, `ON DELETE RESTRICT`): Submitting employee.
- `trip_purpose` (`TEXT`, NOT NULL): Stated business purpose of the trip.
- `travel_start_date` (`DATE`, NOT NULL): Start date of travel.
- `travel_end_date` (`DATE`, NOT NULL): End date of travel (`CHECK (travel_end_date >= travel_start_date)`).
- `submitted_at` (`TIMESTAMPTZ`, NOT NULL): Claim submission timestamp.
- `status` (`VARCHAR(32)`, NOT NULL): Restricted to `draft`, `submitted`, `under_review`, `approved`, `rejected`, or `needs_more_info`.
- `policy_version` (`VARCHAR(64)`, NOT NULL): Policy version governing evaluation of this claim.

### `bills`
Individual expense receipts/invoices attached to a claim, along with raw structured extraction metadata.
- `bill_id` (`UUID`, PK): Surrogate primary key.
- `claim_id` (`UUID`, FK -> `claims.claim_id`, `ON DELETE CASCADE`): Parent claim.
- `vendor_name` (`VARCHAR(255)`, NOT NULL): Raw vendor name from the receipt.
- `vendor_normalized` (`VARCHAR(255)`, NOT NULL): Canonical normalized vendor name used for duplicate detection and lookups.
- `bill_number` (`VARCHAR(128)`, NOT NULL): Receipt/invoice number.
- `bill_date` (`DATE`, NOT NULL): Date printed on the bill.
- `amount` (`NUMERIC(12, 2)`, NOT NULL): Line/bill total (`CHECK (amount >= 0)`).
- `category` (`VARCHAR(64)`, NOT NULL): Expense category (e.g., `meal`, `lodging`, `travel`).
- `gst_number` (`VARCHAR(32)`, NULL): Optional vendor GST registration number.
- `raw_extraction` (`JSONB`, NOT NULL): Raw extraction payload for traceability and auditing.

### `policy_rules`
Versioned reimbursement policy rules supporting policy evolution without hardcoding rules in Python.
- `rule_id` (`UUID`, PK): Surrogate primary key.
- `policy_version` (`VARCHAR(64)`, NOT NULL): Version identifier (e.g., `2026.1`).
- `rule_number` (`VARCHAR(64)`, NOT NULL): Clause reference (unique per `policy_version`).
- `category` (`VARCHAR(64)`, NOT NULL): Target expense category.
- `description` (`TEXT`, NOT NULL): Short rule summary.
- `rule_text` (`TEXT`, NOT NULL): Full numbered policy clause text for RAG retrieval and audit explanations.
- `structured_conditions` (`JSONB`, NOT NULL): Machine-readable rule thresholds/parameters.
- `effective_from` (`DATE`, NOT NULL): Start date of rule validity.
- `effective_to` (`DATE`, NULL): Optional end date (`CHECK (effective_to IS NULL OR effective_to >= effective_from)`).

### `decisions`
Auditable compliance outcomes linked to a claim and the policy rules evaluated.
- `decision_id` (`UUID`, PK): Surrogate primary key.
- `claim_id` (`UUID`, FK -> `claims.claim_id`, `ON DELETE CASCADE`): Evaluated claim.
- `decision` (`VARCHAR(32)`, NOT NULL): Restricted to `approved`, `rejected`, or `needs_more_info`.
- `reason` (`TEXT`, NOT NULL): Human-readable compliance rationale.
- `rule_ids` (`JSONB`, NOT NULL): JSON array of evaluated rule identifiers (`CHECK (jsonb_typeof(rule_ids) = 'array')`).
- `confidence` (`NUMERIC(5, 4)`, NULL): Optional extraction/matching confidence in `[0, 1]`.
- `created_at` (`TIMESTAMPTZ`, NOT NULL): Decision timestamp.

### `audit_events`
Append-only audit trail recording lifecycle actions, rule evaluations, and actor metadata.
- `event_id` (`UUID`, PK): Surrogate primary key.
- `claim_id` (`UUID`, FK -> `claims.claim_id`, `ON DELETE CASCADE`): Related claim.
- `event_type` (`VARCHAR(64)`, NOT NULL): Event classification.
- `actor` (`VARCHAR(128)`, NOT NULL): User or system component triggering the event.
- `event_payload` (`JSONB`, NOT NULL): Structured event context.
- `created_at` (`TIMESTAMPTZ`, NOT NULL): Event timestamp.

---

## 2. Relationships

```mermaid
erDiagram
    employees ||--o{ claims : submits
    claims ||--o{ bills : contains
    claims ||--o{ decisions : receives
    claims ||--o{ audit_events : records

    employees {
        uuid employee_id PK
        varchar employee_code UK
        varchar grade
        varchar department
        timestamptz created_at
    }
    claims {
        uuid claim_id PK
        uuid employee_id FK
        text trip_purpose
        date travel_start_date
        date travel_end_date
        timestamptz submitted_at
        varchar status
        varchar policy_version
    }
    bills {
        uuid bill_id PK
        uuid claim_id FK
        varchar vendor_name
        varchar vendor_normalized
        varchar bill_number
        date bill_date
        numeric amount
        varchar category
        varchar gst_number
        jsonb raw_extraction
    }
    policy_rules {
        uuid rule_id PK
        varchar policy_version
        varchar rule_number
        varchar category
        text description
        text rule_text
        jsonb structured_conditions
        date effective_from
        date effective_to
    }
    decisions {
        uuid decision_id PK
        uuid claim_id FK
        varchar decision
        text reason
        jsonb rule_ids
        numeric confidence
        timestamptz created_at
    }
    audit_events {
        uuid event_id PK
        uuid claim_id FK
        varchar event_type
        varchar actor
        jsonb event_payload
        timestamptz created_at
    }
```

- `employees` -> `claims` is `1:N` (`ON DELETE RESTRICT` protects claim audit history from accidental employee deletion).
- `claims` -> `bills`, `decisions`, and `audit_events` are each `1:N` (`ON DELETE CASCADE`).
- `policy_rules` is versioned independently and referenced via `claims.policy_version` and `decisions.rule_ids`.

---

## 3. Duplicate Prevention Strategy

Duplicate bill detection is enforced **at the PostgreSQL layer**, not solely in Python, to guarantee safety under concurrent requests:

1. **Database Unique Constraint (`uq_bills_duplicate_fingerprint`)**:
   Defined on `bills (vendor_normalized, bill_number, bill_date, amount)` in both [`database/schema.sql`](../database/schema.sql) and [`Bill`](../backend/app/models.py).
2. **Graceful Application Handling**:
   [`persist_bill`](../backend/app/database.py) persists the `Bill` row inside a SQLAlchemy `Session`, catches `sqlalchemy.exc.IntegrityError`, inspects the PostgreSQL SQLSTATE (`23505`) / constraint name (`uq_bills_duplicate_fingerprint`) via [`is_duplicate_bill_error`](../backend/app/database.py), rolls back the transaction cleanly, and raises [`DuplicateBillError`](../backend/app/database.py) for API/service callers to return an explicit compliance response or conflict error.

---

## 4. Indexing Strategy

Defined in [`database/indexes.sql`](../database/indexes.sql) and mirrored in [`backend/app/models.py`](../backend/app/models.py):

| Index | Table & Columns | Access Pattern |
| :--- | :--- | :--- |
| `idx_claims_employee_submitted_at` | `claims (employee_id, submitted_at DESC)` | Employee claim history sorted by submission date |
| `idx_claims_employee_travel_dates` | `claims (employee_id, travel_start_date, travel_end_date)` | Overlapping travel window checks per employee |
| `idx_claims_status` | `claims (status)` | Reviewer queues filtered by workflow status |
| `idx_bills_vendor_bill_number` | `bills (vendor_normalized, bill_number)` | Fast lookup by normalized vendor and receipt number |
| `idx_bills_claim_id` | `bills (claim_id)` | Fetching all bills belonging to a claim |
| `idx_bills_category_bill_date` | `bills (category, bill_date)` | Cross-claim category/date aggregations (daily meal limits) |
| `idx_decisions_claim_created_at` | `decisions (claim_id, created_at DESC)` | Latest compliance decision retrieval per claim |
| `idx_policy_rules_version_category` | `policy_rules (policy_version, category)` | Active rules lookup by policy version and category |
| `idx_policy_rules_effective_dates` | `policy_rules (policy_version, effective_from, effective_to)` | Date-bounded policy validity filtering |
| `idx_audit_events_claim_created_at` | `audit_events (claim_id, created_at DESC)` | Chronological audit trail per claim |
| `idx_audit_events_event_type` | `audit_events (event_type)` | Compliance audit queries by event category |

---

## 5. Daily Meal Aggregation Query

Cross-claim daily meal totals are computed directly in PostgreSQL using `GROUP BY` (never by looping over claims in Python). The canonical reusable query lives in [`database/queries/daily_meal_aggregation.sql`](../database/queries/daily_meal_aggregation.sql):

```sql
SELECT
    e.employee_id,
    e.employee_code,
    e.grade,
    b.bill_date,
    COUNT(b.bill_id) AS meal_bill_count,
    COALESCE(SUM(b.amount), 0.00) AS total_meal_amount
FROM bills AS b
INNER JOIN claims AS c
    ON c.claim_id = b.claim_id
INNER JOIN employees AS e
    ON e.employee_id = c.employee_id
WHERE LOWER(b.category) = 'meal'
  AND c.status <> 'rejected'
GROUP BY
    e.employee_id,
    e.employee_code,
    e.grade,
    b.bill_date
ORDER BY
    e.employee_code ASC,
    b.bill_date ASC;
```

---

## 6. Database Setup Instructions

1. **Create your local `.env` from `.env.example`** and set secure local credentials (never commit `.env`):
   ```powershell
   Copy-Item .env.example .env
   ```
   Ensure `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_PORT`, and `DATABASE_URL` match.

2. **Start PostgreSQL via Docker Compose**:
   ```powershell
   docker compose up -d postgres
   ```
   On first initialization, `docker-compose.yml` automatically applies `database/schema.sql` and `database/indexes.sql` from `/docker-entrypoint-initdb.d/`.

3. **Verify container health**:
   ```powershell
   docker compose ps
   ```

4. **Apply SQL files manually (if connecting to an existing PostgreSQL instance)**:
   ```powershell
   psql "$env:DATABASE_URL" -f database/schema.sql
   psql "$env:DATABASE_URL" -f database/indexes.sql
   ```
