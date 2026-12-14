# ClaimTwin AI – Synthetic Data & Evaluation Dataset Documentation

All datasets in ClaimTwin AI are **100% synthetic**. No real employee names, corporate invoices, customer records, patient identifiers, or real GST registrations are used anywhere in the repository.

---

## 1. Generation Methodology & Fixed Seeds

Deterministic pseudo-random generation (`random.Random(seed)` + `uuid.uuid5` + fixed reference timestamp `2026-10-31T00:00:00Z`) guarantees byte-for-byte reproducible datasets across runs without relying on the system clock.

| Dataset Split | Generator Script | Fixed Seed | Count | Output Location |
| :--- | :--- | :---: | :---: | :--- |
| **Development Claims** | `scripts/generate_synthetic_claims.py` | `20260101` | 70 claims (72 bills) | `data/synthetic/claims/` & `data/synthetic/dev/` |
| **Sealed Evaluation** | `scripts/generate_synthetic_claims.py` | `20260999` | 30 claims (31 bills) | `data/sealed/` |
| **Historical Ledger** | `scripts/generate_historical_data.py` | `20260555` | 50,000 records | `data/synthetic/historical/claim_history.jsonl` |

---

## 2. Dataset Schemas & Field Descriptions

### Claim Forms (`claim_forms/<CLAIM_ID>.json`)
- `claim_id`: Human-readable synthetic identifier (`DEV-CLM-0001`..`DEV-CLM-0070` or `SEAL-CLM-0001`..`SEAL-CLM-0030`)
- `claim_uuid`: Deterministic UUIDv5 mapped 1:1 to PostgreSQL `claims.claim_id`
- `policy_version`: Active policy version (`v1`)
- `synthetic_employee_id`, `employee_uuid`, `employee_grade`, `department`
- `trip_purpose`, `travel_start_date`, `travel_end_date`, `submission_date`
- `claimed_amount`, `currency` (`INR`), `category`, `bills[]`

### Bill Documents & Extraction Records
- **TXT Receipts (`bill_documents/<BILL_ID>.txt`)**: Varied plain-text invoice layouts, including clean tax invoices, multi-line summaries, handwritten-style memos, conflicting-total receipts, and omitted fields.
- **Extraction JSON (`extraction_records/<CLAIM_ID>_extraction.json` / `data/sealed/claims/<CLAIM_ID>_extraction.json`)**:
  - `claim_id`, `vendor`, `date`, `amount`, `category`, `gst_number`, `extraction_status` (`complete` | `incomplete`), `missing_fields`, `source_document`, `bills[]`

### Historical Expense Records (`claim_history.jsonl` -> `claim_history` table)
- `history_id` (deterministic UUIDv5), `employee_id` (`SYN-EMP-001`..`SYN-EMP-050`), `expense_date` (`2025-01-01` to `2026-10-01`), `vendor`, `vendor_normalized`, `bill_number`, `amount`, `category`, `record_type` (`standard`, `historical_duplicate`, `anomalous`).

---

## 3. Category & Edge-Case Distributions

### Development Dataset (70 Claims, 72 Bills)
- **Categories**: `meals` (24), `cabs` (17), `hotels` (16), `trains` (13)
- **Expected Decisions**: `approve` (26), `needs_more_info` (25), `reject` (19)
- **Edge-Case Mix**:
  - `valid`: 26 (includes multi-bill same-day meal aggregation ≤ ₹800, late-night & airport cabs, approved >₹4,000/night hotels, aligned train trips)
  - `policy_violation`: 16 (single/cross-claim meals > ₹800, daytime non-airport cabs, unapproved >₹4,000/night hotels, out-of-window train tickets)
  - `missing_info`: 14 (missing vendor, missing bill date, missing GSTIN on GST invoice, missing cab time, missing trip purpose, missing hotel prior approval ref, missing train PNR)
  - `ambiguous_info`: 7 (multiple totals, tax-inclusive/exclusive conflict, handwritten memo, poor date format, claim-vs-bill amount mismatch)
  - `duplicate_exact`: 3 (exact duplicate `(vendor_normalized, bill_number, bill_date, amount)`)
  - `duplicate_bill_number_diff_vendor`: 2
  - `duplicate_same_vendor_date_diff_amount`: 1
  - `near_duplicate`: 1

### Sealed Evaluation Dataset (30 Claims, 31 Bills)
- **Categories**: `meals` (10), `cabs` (8), `hotels` (8), `trains` (4)
- **Expected Decisions**: `approve` (9), `needs_more_info` (13), `reject` (8)
- **Edge-Case Mix**: `valid` (9), `policy_violation` (7), `missing_info` (6), `ambiguous_info` (4), `duplicate_exact` (1), `duplicate_bill_number_diff_vendor` (1), `duplicate_same_vendor_date_diff_amount` (1), `near_duplicate` (1).

### Historical Dataset (50,000 Records)
- **Categories**: `meals` (21,022), `cabs` (12,625), `hotels` (8,879), `trains` (7,474)
- **Record Types**: `standard` (49,009), `historical_duplicate` (~1% = 500), `anomalous` (~1% = 491)

---

## 4. Sealed Evaluation Isolation & Integrity Procedure

1. **Separate Seed & Disjoint IDs**: Generated using `DEFAULT_SEALED_SEED = 20260999` with `SEAL-*` identifiers (`SEAL-CLM-*`, `SEAL-BILL-*`, `SEAL-EMP-*`) so there is zero overlap with `DEV-*` / `SYN-*`.
2. **Label Isolation**: Ground-truth labels live exclusively in `data/sealed/labels/sealed_labels.json` (ignored by `.gitignore`). Application modules under `backend/` and loader scripts never load or reference `data/sealed/labels/`.
3. **Cryptographic Sealing (`data/sealed/manifest.json`)**: Contains the seed, dataset version, policy version, counts, reference timestamp, and SHA-256 digests of all 93 sealed files.
4. **Evaluation Rule**: Future decision-engine evaluation must read only `data/sealed/claim_forms/`, `data/sealed/bill_documents/`, and `data/sealed/claims/`, write predictions to a separate `data/sealed/predictions/` output, and score against `data/sealed/labels/sealed_labels.json` only after tuning is frozen.

---

## 5. Known Assumptions & Limitations

- All currency amounts are in Indian Rupees (`INR`) using synthetic GSTIN placeholders (`<state>SYNTH<digits>F1Z5`).
- Incomplete extraction bills missing database `NOT NULL` fields (`vendor_name`, `bill_date`, or `amount`) are never fabricated in `bills`; instead, `load_synthetic_data.py` records the claim as `needs_more_info` and logs an `incomplete_bill_evidence` entry in `audit_events`.
- Historical records represent single-line legacy expense ledger entries and are stored in `claim_history` linked to `employees.employee_id`.

---

## 6. Reproducible Generation, Validation & Loading Commands

```powershell
# 1. Generate 70 dev claims + 30 sealed evaluation claims
.\.venv\Scripts\python.exe scripts\generate_synthetic_claims.py

# 2. Generate 50,000 historical expense records
.\.venv\Scripts\python.exe scripts\generate_historical_data.py

# 3. Validate schemas, policy citations, isolation, SHA-256 hashes, and seed reproducibility
.\.venv\Scripts\python.exe scripts\validate_synthetic_data.py

# 4. Load policy rules, dev claims, and 50k history into PostgreSQL
.\.venv\Scripts\python.exe scripts\load_synthetic_data.py --reset-synthetic
```
