-- ClaimTwin AI PostgreSQL Indexes (Milestone 2)

-- Employee claims by date and review status
CREATE INDEX IF NOT EXISTS idx_claims_employee_submitted_at
    ON claims (employee_id, submitted_at DESC);

CREATE INDEX IF NOT EXISTS idx_claims_employee_travel_dates
    ON claims (employee_id, travel_start_date, travel_end_date);

CREATE INDEX IF NOT EXISTS idx_claims_status
    ON claims (status);

-- Bill lookup by vendor + bill number, claim join, and daily category aggregation
CREATE INDEX IF NOT EXISTS idx_bills_vendor_bill_number
    ON bills (vendor_normalized, bill_number);

CREATE INDEX IF NOT EXISTS idx_bills_claim_id
    ON bills (claim_id);

CREATE INDEX IF NOT EXISTS idx_bills_category_bill_date
    ON bills (category, bill_date);

-- Claim decision retrieval
CREATE INDEX IF NOT EXISTS idx_decisions_claim_created_at
    ON decisions (claim_id, created_at DESC);

-- Policy version and rule lookup
CREATE INDEX IF NOT EXISTS idx_policy_rules_version_category
    ON policy_rules (policy_version, category);

CREATE INDEX IF NOT EXISTS idx_policy_rules_effective_dates
    ON policy_rules (policy_version, effective_from, effective_to);

-- Audit event retrieval
CREATE INDEX IF NOT EXISTS idx_audit_events_claim_created_at
    ON audit_events (claim_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_events_event_type
    ON audit_events (event_type);

-- Historical expense workload indexes (50k+ rows)
CREATE INDEX IF NOT EXISTS idx_claim_history_employee_date
    ON claim_history (employee_id, expense_date DESC);

CREATE INDEX IF NOT EXISTS idx_claim_history_bill_lookup
    ON claim_history (vendor_normalized, bill_number, expense_date, amount);

CREATE INDEX IF NOT EXISTS idx_claim_history_category_date
    ON claim_history (category, expense_date);
