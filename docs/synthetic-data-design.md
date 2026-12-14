# ClaimTwin AI – Synthetic Data & Policy Architecture (Milestone 3)

## 1. Data Generation Architecture

ClaimTwin AI separates synthetic data synthesis into two deterministic pipelines under [`scripts/`](../scripts/):

1. **Compliance Claims Pipeline ([`scripts/generate_synthetic_claims.py`](../scripts/generate_synthetic_claims.py))**:
   Produces structured claim forms (JSON), human-readable receipts (TXT with varied invoice formatting), OCR-ready extraction payloads (JSON), and policy-grounded expected labels for both the **70-claim development set** and the **30-claim sealed evaluation set**.
2. **Historical Ledger Pipeline ([`scripts/generate_historical_data.py`](../scripts/generate_historical_data.py))**:
   Streams **50,000 deterministic historical records** directly to JSONL in bounded memory batches (`batch_size=2000`) to simulate multi-year employee spending baselines, historical duplicates, and anomalous outliers.

---

## 2. Policy Rule Design & Version Readiness

- **Human-readable policy**: [`data/policies/reimbursement_policy_v1.md`](../data/policies/reimbursement_policy_v1.md) defines 20 numbered rules across `GEN`, `MEAL`, `CAB`, `HOTEL`, and `TRAIN`.
- **Machine-readable registry**: [`data/policies/reimbursement_policy_v1.json`](../data/policies/reimbursement_policy_v1.json) encodes each rule's `rule_number`, `category`, `rule_text`, and `structured_conditions` JSONB so [`load_synthetic_data.py`](../scripts/load_synthetic_data.py) seeds `policy_rules` in PostgreSQL without hardcoding rules in Python.
- **Kickoff Change Readiness (`v2`)**: New kickoff rules are added by inserting new `policy_version = 'v2'` rows into `policy_rules` (see the clearly marked example in [`database/migrations/002_example_policy_v2_extension.sql`](../database/migrations/002_example_policy_v2_extension.sql)) without modifying `v1` records or rewriting application code. Additive schema extensions (such as an optional `cost_center` column or additional keys in `structured_conditions` / `raw_extraction` `JSONB`) require no destructive migrations.

---

## 3. Claim, Bill, and Label Generation

- **No silent fabrication**: When a messy scenario omits `vendor_name`, `bill_date`, `amount`, `gst_number`, `cab_travel_time`, `trip_purpose`, `prior_approval_ref`, or `ticket_number`, the TXT document, extraction JSON (`extraction_status: "incomplete"`, `missing_fields: [...]`), and PostgreSQL loader preserve that absence rather than inventing placeholder values. Incomplete bills are recorded as `incomplete_bill_evidence` events in `audit_events` under `needs_more_info` claims.
- **Cross-claim & duplicate realism**: Explicit scenario pairs link consecutive claims for the same employee on the same `bill_date` (e.g., ₹430.00 + ₹460.00 = ₹890.00 > ₹800.00) and link duplicate/near-duplicate bills across claims so both SQL daily meal aggregation and PostgreSQL's `uq_bills_duplicate_fingerprint` constraint are exercised.
- **Policy-aligned ground truth**: Every label in `dev_labels.json` and `sealed_labels.json` is restricted to `approve`, `reject`, or `needs_more_info`, cites verified rule numbers from `reimbursement_policy_v1.json`, and is cross-checked by [`scripts/validate_synthetic_data.py`](../scripts/validate_synthetic_data.py).

---

## 4. Development vs. Sealed Dataset Isolation

- **Independent seeds & namespaces**: Development uses seed `20260101` (`DEV-CLM-*`, `DEV-BILL-*`, `DEV-EMP-*`), while sealed evaluation uses seed `20260999` (`SEAL-CLM-*`, `SEAL-BILL-*`, `SEAL-EMP-*`).
- **Cryptographic sealing**: [`data/sealed/manifest.json`](../data/sealed/manifest.json) records SHA-256 digests for all 93 sealed files. Any modification to claim forms, bill TXT files, extraction JSONs, or labels fails manifest verification.
- **Code & Git isolation**: `data/sealed/labels/` is ignored in `.gitignore`, never loaded by `load_synthetic_data.py` or `backend/app/`, and protected by an automated test in [`tests/test_synthetic_data.py`](../tests/test_synthetic_data.py) asserting `backend/` never references `sealed_labels`.

---

## 5. Historical Data Storage Decision (`claim_history`)

We introduced a dedicated [`claim_history`](../database/schema.sql) table linked via foreign key to `employees(employee_id)` (and nullable `source_claim_id -> claims(claim_id)`) instead of forcing 50,000 legacy records into `claims` + `bills`:

1. **Avoids synthetic claim-header bloat**: Historical expense entries lack `trip_purpose`, `travel_start_date`, `travel_end_date`, `policy_version`, and OCR `raw_extraction` payloads. Storing them in `claims` + `bills` would require 100,000 rows with fabricated trip metadata.
2. **Preserves strict active intake constraints**: `bills` enforces `UNIQUE (vendor_normalized, bill_number, bill_date, amount)`, whereas historical datasets intentionally include ~1% historical duplicates and outliers for anomaly baselining.
3. **Maintains relational integrity & query efficiency**: `claim_history` reuses the `employees` table directly and supports single-table analytical scans for digital-twin spending profiles.

---

## 6. Validation Strategy & Limitations

- [`scripts/validate_synthetic_data.py`](../scripts/validate_synthetic_data.py) verifies all 14 quality invariants (counts, unique IDs, categories, decisions, rule citations, date ordering, non-negative amounts, clean/messy coverage, dev/sealed non-overlap, manifest SHA-256 hashes, and seed reproducibility in a temporary directory).
- **Limitations**: Synthetic invoices are plain-text transcripts (optional PDF rendering is deferred until OCR integration in a later milestone), and synthetic GSTINs follow structural format only (`SYNTH`) so they never collide with real tax registrations.
