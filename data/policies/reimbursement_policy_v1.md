# ClaimTwin Corporate Expense Reimbursement Policy (Version v1)

**Policy Identifier:** `reimbursement_policy_v1`  
**Policy Version:** `v1`  
**Effective From:** `2026-01-01`  
**Status:** Active Baseline Policy  

---

## 1. Policy Scope & Purpose

This policy governs employee travel and business expense reimbursements evaluated by **ClaimTwin AI**. All reimbursements apply strictly to legitimate, documented business expenses incurred during authorized corporate activities. Personal expenses, undocumented charges, and duplicate submissions are ineligible.

Every reimbursement determination must produce one of three deterministic outcomes—`approve`, `reject`, or `needs_more_info`—and must cite every applicable numbered rule ID from this document.

---

## 2. General Compliance Rules (`GEN`)

- **GEN-01 (Duplicate & Near-Duplicate Prevention):** Exact duplicate bills sharing the same normalized vendor, bill number, bill date, and amount across claims must be **rejected** (`reject`). Conflicting anomalies—such as the same bill number submitted under different vendors, the same vendor and date with different amounts, or near-duplicate receipts—must be held for verification (`needs_more_info`).
- **GEN-02 (Mandatory Bill Identifiers):** Every supporting bill must contain a readable vendor name, a valid bill date, an unambiguous total amount, and a valid GSTIN whenever GST is itemized on the invoice.
- **GEN-03 (No Silent Fabrication on Missing or Ambiguous Evidence):** Missing critical fields must never be silently guessed or fabricated. Bills with missing required fields, unparseable or ambiguous dates, multiple conflicting totals, tax-inclusive versus tax-exclusive discrepancies, unclear handwritten-style text, or mismatches between the claim form amount and the bill total must result in `needs_more_info`.
- **GEN-04 (Mandatory Rule Citation & Auditability):** Every compliance decision (`approve`, `reject`, `needs_more_info`) must cite at least one numbered policy rule ID and record an auditable rationale.
- **GEN-05 (Policy Versioning Isolation):** Claims are evaluated strictly against the rules associated with their declared `policy_version`. Future policy updates (e.g., `v2`) must be registered as new versioned rule sets without altering `v1` records.

---

## 3. Category-Specific Rules

### A. Meals (`meals`)

- **MEAL-01 (Daily Meal Cap):** Meal expenses are reimbursable up to a maximum of **₹800.00 per employee per calendar day** (`bill_date`).
- **MEAL-02 (Cross-Claim Daily Meal Aggregation):** Multiple meal bills submitted by the same employee on the same `bill_date`—whether within a single claim or across multiple non-rejected claims—must be aggregated before applying the ₹800.00 daily limit.
- **MEAL-03 (Meal Evidence Completeness):** Meal claims missing a readable vendor name, bill date, or unambiguous total amount (including conflicting totals or unclear handwritten totals) must result in `needs_more_info`.
- **MEAL-04 (Meal Cap Decision Rule):** When all required evidence is complete and unambiguous, meal claims whose aggregated daily total is **≤ ₹800.00** are eligible for approval (`approve`), whereas aggregated daily totals **> ₹800.00** must be rejected (`reject`).

### B. Cabs & Local Transit (`cabs`)

- **CAB-01 (Cab Eligibility Window & Airport Exception):** Local cab expenses are reimbursable only when the trip pickup time is **at or after 21:00 (9:00 PM)** (up to 04:59) OR when the trip is explicitly documented as **airport-related travel** (airport pickup or drop-off).
- **CAB-02 (Business Purpose Requirement):** Every cab claim must state a valid business travel purpose on the claim form.
- **CAB-03 (Cab Evidence Completeness):** Cab claims missing the pickup/travel time (when airport travel is not established), missing a business travel purpose, or missing readable bill identifiers/totals must result in `needs_more_info`.
- **CAB-04 (Ineligible Daytime Cab Rejection):** Cab claims with a documented pickup time **before 21:00 (05:00–20:59)** and **no airport-related travel justification** must be rejected (`reject`).

### C. Hotels & Lodging (`hotels`)

- **HOTEL-01 (Standard Nightly Lodging Cap):** Hotel room charges up to **₹4,000.00 per night** are eligible without prior approval when supported by an authorized business trip.
- **HOTEL-02 (Prior Approval Threshold):** Hotel expenses with a nightly rate **strictly above ₹4,000.00 per night** require prior management approval documented via a `prior_approval_ref`.
- **HOTEL-03 (Hotel Stay Evidence Completeness):** Hotel claims must include `check_in_date`, `check_out_date` (`check_out_date > check_in_date`), and an unambiguous nightly rate. Missing check-in/check-out dates, missing nightly rate, or an omitted `prior_approval_ref` when prior approval is claimed/pending must result in `needs_more_info`.
- **HOTEL-04 (Unapproved High-Rate Lodging Rejection):** Hotel claims exceeding **₹4,000.00 per night** where prior approval was explicitly not obtained (`prior_approval_status = "none"`) must be rejected (`reject`).

### D. Train Travel (`trains`)

- **TRAIN-01 (Approved Trip & Date Alignment):** Train tickets must support a documented business trip (`trip_purpose` present) and the ticket travel date must fall within the claim's `[travel_start_date, travel_end_date]` window.
- **TRAIN-02 (Unrelated or Out-of-Window Train Rejection):** Train bills with a travel date outside the declared `[travel_start_date, travel_end_date]` window or associated with personal/non-business travel must be rejected (`reject`).
- **TRAIN-03 (Train Ticket Evidence Completeness):** Train claims missing ticket details (PNR/ticket number, travel date, route, or unambiguous fare total) or missing a valid business trip purpose must result in `needs_more_info`.

---

## 4. Decision & Exception Handling Summary

| Outcome | Triggering Conditions |
| :--- | :--- |
| `approve` | All required claim and bill fields are complete and unambiguous, no duplicate conflict exists, and all category caps/eligibility checks pass. |
| `reject` | Deterministic policy limit or eligibility violation (e.g., daily meals > ₹800, daytime non-airport cab, hotel > ₹4,000/night without prior approval, out-of-trip train ticket, or exact duplicate bill). |
| `needs_more_info` | Missing required fields, ambiguous/conflicting totals, poorly formatted dates, claim-vs-bill amount mismatch, missing GSTIN on a GST invoice, or near-duplicate anomaly requiring verification. |

---

## 5. Reference Examples

- **Compliant Meal (`approve`, `MEAL-01`, `MEAL-02`, `MEAL-04`):** Two meal receipts on `2026-10-12` totaling ₹380.00 and ₹390.00 (₹770.00 ≤ ₹800.00) with clear vendors, dates, and GSTINs.
- **Non-Compliant Meal (`reject`, `MEAL-01`, `MEAL-02`, `MEAL-04`):** Two meal receipts on `2026-10-12` totaling ₹460.00 and ₹450.00 (₹910.00 > ₹800.00).
- **Incomplete Cab (`needs_more_info`, `CAB-01`, `CAB-03`):** Cab receipt for ₹620.00 with no pickup timestamp and no airport reference.
- **Non-Compliant Cab (`reject`, `CAB-01`, `CAB-04`):** Local office-to-client cab at `14:30` with no airport travel justification.
- **Compliant High-Rate Hotel (`approve`, `HOTEL-01`, `HOTEL-02`):** Two-night hotel stay at ₹4,600.00/night accompanied by valid `prior_approval_ref: "APR-2026-041"`.
- **Non-Compliant Train (`reject`, `TRAIN-01`, `TRAIN-02`):** Train ticket dated `2026-10-25` submitted under a business trip spanning `2026-10-10` to `2026-10-12`.
