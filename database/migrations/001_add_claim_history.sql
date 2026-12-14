-- Migration 001: Add claim_history table for 50k historical expense analytics.
-- Safe to run multiple times (idempotent).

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

CREATE INDEX IF NOT EXISTS idx_claim_history_employee_date
    ON claim_history (employee_id, expense_date DESC);

CREATE INDEX IF NOT EXISTS idx_claim_history_bill_lookup
    ON claim_history (vendor_normalized, bill_number, expense_date, amount);

CREATE INDEX IF NOT EXISTS idx_claim_history_category_date
    ON claim_history (category, expense_date);
