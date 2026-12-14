-- ClaimTwin AI PostgreSQL Schema (Milestone 2)
-- Compatible with PostgreSQL 13+ (uses built-in gen_random_uuid()).

CREATE TABLE IF NOT EXISTS employees (
    employee_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_code VARCHAR(64) NOT NULL,
    grade VARCHAR(32) NOT NULL,
    department VARCHAR(100) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_employees_employee_code UNIQUE (employee_code)
);

CREATE TABLE IF NOT EXISTS claims (
    claim_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id UUID NOT NULL,
    trip_purpose TEXT NOT NULL,
    travel_start_date DATE NOT NULL,
    travel_end_date DATE NOT NULL,
    submitted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    status VARCHAR(32) NOT NULL DEFAULT 'submitted',
    policy_version VARCHAR(64) NOT NULL,
    CONSTRAINT fk_claims_employee
        FOREIGN KEY (employee_id) REFERENCES employees (employee_id) ON DELETE RESTRICT,
    CONSTRAINT ck_claims_travel_dates
        CHECK (travel_end_date >= travel_start_date),
    CONSTRAINT ck_claims_valid_status
        CHECK (status IN ('draft', 'submitted', 'under_review', 'approved', 'rejected', 'needs_more_info'))
);

CREATE TABLE IF NOT EXISTS bills (
    bill_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    claim_id UUID NOT NULL,
    vendor_name VARCHAR(255) NOT NULL,
    vendor_normalized VARCHAR(255) NOT NULL,
    bill_number VARCHAR(128) NOT NULL,
    bill_date DATE NOT NULL,
    amount NUMERIC(12, 2) NOT NULL,
    category VARCHAR(64) NOT NULL,
    gst_number VARCHAR(32),
    raw_extraction JSONB NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT fk_bills_claim
        FOREIGN KEY (claim_id) REFERENCES claims (claim_id) ON DELETE CASCADE,
    CONSTRAINT uq_bills_duplicate_fingerprint
        UNIQUE (vendor_normalized, bill_number, bill_date, amount),
    CONSTRAINT ck_bills_non_negative_amount
        CHECK (amount >= 0)
);

CREATE TABLE IF NOT EXISTS policy_rules (
    rule_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    policy_version VARCHAR(64) NOT NULL,
    rule_number VARCHAR(64) NOT NULL,
    category VARCHAR(64) NOT NULL,
    description TEXT NOT NULL,
    rule_text TEXT NOT NULL,
    structured_conditions JSONB NOT NULL DEFAULT '{}'::jsonb,
    effective_from DATE NOT NULL,
    effective_to DATE,
    CONSTRAINT uq_policy_rules_version_number
        UNIQUE (policy_version, rule_number),
    CONSTRAINT ck_policy_rules_effective_dates
        CHECK (effective_to IS NULL OR effective_to >= effective_from)
);

CREATE TABLE IF NOT EXISTS decisions (
    decision_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    claim_id UUID NOT NULL,
    decision VARCHAR(32) NOT NULL,
    reason TEXT NOT NULL,
    rule_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    confidence NUMERIC(5, 4),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT fk_decisions_claim
        FOREIGN KEY (claim_id) REFERENCES claims (claim_id) ON DELETE CASCADE,
    CONSTRAINT ck_decisions_valid_decision
        CHECK (decision IN ('approved', 'rejected', 'needs_more_info')),
    CONSTRAINT ck_decisions_rule_ids_array
        CHECK (jsonb_typeof(rule_ids) = 'array'),
    CONSTRAINT ck_decisions_confidence_range
        CHECK (confidence IS NULL OR (confidence >= 0 AND confidence <= 1))
);

CREATE TABLE IF NOT EXISTS audit_events (
    event_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    claim_id UUID NOT NULL,
    event_type VARCHAR(64) NOT NULL,
    actor VARCHAR(128) NOT NULL,
    event_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT fk_audit_events_claim
        FOREIGN KEY (claim_id) REFERENCES claims (claim_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS claim_history (
    history_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id UUID NOT NULL,
    expense_date DATE NOT NULL,
    vendor VARCHAR(255) NOT NULL,
    vendor_normalized VARCHAR(255) NOT NULL,
    bill_number VARCHAR(128) NOT NULL,
    amount NUMERIC(12, 2) NOT NULL,
    category VARCHAR(64) NOT NULL,
    source_claim_id UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT fk_claim_history_employee
        FOREIGN KEY (employee_id) REFERENCES employees (employee_id) ON DELETE RESTRICT,
    CONSTRAINT fk_claim_history_source_claim
        FOREIGN KEY (source_claim_id) REFERENCES claims (claim_id) ON DELETE SET NULL,
    CONSTRAINT ck_claim_history_non_negative_amount
        CHECK (amount >= 0)
);
