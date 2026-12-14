-- ============================================================================
-- EXAMPLE ONLY — NOT AN OFFICIAL HACKATHON KICKOFF RULE
-- ============================================================================
-- Demonstrates how ClaimTwin AI introduces a new policy version (e.g., v2)
-- and an optional non-breaking schema field without modifying v1 rules or
-- rewriting existing application tables.
--
-- Do NOT run automatically against production/development unless testing v2
-- policy extension behavior.
-- ============================================================================

-- 1. Example: Insert a new policy_version ('v2') rule without touching 'v1' rows.
INSERT INTO policy_rules (
    policy_version,
    rule_number,
    category,
    description,
    rule_text,
    structured_conditions,
    effective_from,
    effective_to
)
VALUES (
    'v2',
    'EXAMPLE-V2-01',
    'meals',
    'Example v2 rule placeholder demonstrating data-driven version extension.',
    'EXAMPLE ONLY: Illustrates how a v2 meal threshold or weekend restriction can be stored as data in policy_rules without altering v1 claims.',
    '{"example_only": true, "daily_cap_inr": 800.00}'::jsonb,
    DATE '2026-11-15',
    NULL
)
ON CONFLICT (policy_version, rule_number) DO NOTHING;

-- 2. Example: Non-breaking additive column extension (nullable, no table rewrite).
-- ALTER TABLE claims ADD COLUMN IF NOT EXISTS cost_center VARCHAR(64);
