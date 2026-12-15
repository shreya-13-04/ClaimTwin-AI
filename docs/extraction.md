
# Milestone 4 — Document Extraction

## Overview

ClaimTwin AI uses deterministic document extraction to
convert expense receipts into structured, typed evidence.

## Supported documents

- UTF-8 TXT receipts
- Text-based PDF receipts using PyMuPDF
- Optional OCR adapter for unreadable pages

Actual OCR recognition is not configured by default.
The fallback interface is verified using a simulated adapter.

## Extracted fields

- Vendor and bill number
- Bill date and amount
- Expense category
- GSTIN, currency, subtotal and tax
- Explicitly itemized receipt rows
- Cab pickup time, route and airport travel
- Hotel stay dates, nights and nightly rate
- Train PNR, route and travel date

## Evidence provenance

Extracted fields retain source filename, page number,
source text, extraction method and confidence.

Money uses Decimal and dates use typed date values.

## Claim reconciliation

Claim declarations are kept separate from receipt evidence.

The service supports multi-bill claims, category fallback,
amount reconciliation and currency conflict detection.

Missing or conflicting evidence is flagged as
needs_more_info rather than fabricated.

## PostgreSQL persistence

Existing bill records retain the latest structured extraction
in raw_extraction.latest_extraction.

Audit events retain versioned receipt evidence, including
documents without corresponding bill records.

Claim-level summaries are stored separately.

Persistence is transactional and does not modify original
ledger amounts or bypass duplicate constraints.

## Extraction versions

- Receipt extraction: extractor-v4
- Claim reconciliation: claim-extractor-v2

## Run development extraction persistence

    python -m scripts.persist_dev_extractions

Run against the loaded development database.

Repeated executions create additional audit history.

## Run tests

    python -m pytest -q -k "not test_repo_generated_datasets_and_50k_history_present"

The dataset-presence test requires separately provisioned
sealed labels and historical data.

## Verified development baseline

- 70 claims processed
- 72 receipt documents processed
- 0 document processing errors
- 51 claims with complete evidence
- 19 claims requiring additional information
- 57 bills with complete evidence
- 15 bills requiring additional information

These counts describe evidence completeness, not policy
approval accuracy.

## Limitations

- Actual OCR engine configuration is optional and deferred.
- Itemization supports explicitly labeled receipt rows.
- GSTIN validation checks structure, not live registration.
- Currency conversion is not performed.
- Missing or malformed document files raise parsing errors.
- Policy approval and rejection are handled in Milestone 5.
