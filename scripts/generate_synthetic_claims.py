"""Deterministic synthetic claims, bill documents, and sealed dataset generator.

Generates:
1. 70 development claims under data/synthetic/claims/ and data/synthetic/dev/.
2. 30 separately seeded, sealed evaluation claims under data/sealed/ with SHA-256 manifest.

All records use purely synthetic employee IDs, vendors, GSTINs, and deterministic
reference dates (never system wall-clock dates).
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
import random
from typing import Any
import uuid

REPO_ROOT = Path(__file__).resolve().parent.parent
POLICY_PATH = REPO_ROOT / "data" / "policies" / "reimbursement_policy_v1.json"

DEFAULT_DEV_SEED = 20260101
DEFAULT_SEALED_SEED = 20260999
DATASET_VERSION = "1.0.0"
POLICY_VERSION = "v1"
REFERENCE_TIMESTAMP = "2026-10-31T00:00:00Z"
BASE_TRIP_DATE = date(2026, 10, 1)

UUID_NAMESPACE = uuid.UUID("a3e7c2d0-8f4b-4b65-9c12-7d3e9f8a1024")

GRADES = ("L2", "L3", "L4", "M1", "M2")
DEPARTMENTS = ("Engineering", "Operations", "Sales", "Finance", "Product")
TRIP_PURPOSES = (
    "Client onboarding workshop in Bengaluru",
    "Regional compliance audit in Mumbai",
    "Partner integration review in Hyderabad",
    "Enterprise customer QBR in Pune",
    "Vendor infrastructure inspection in Chennai",
)

VENDORS = {
    "meals": (
        "Saffron Spice Bistro",
        "Metro Food Services",
        "Deccan Tiffin Co.",
        "GreenLeaf Diner",
        "SpiceRoute Kitchen",
    ),
    "cabs": (
        "QuickRide Cabs",
        "UrbanLink Mobility",
        "Horizon Airport Shuttle",
        "MetroWay Fleet",
    ),
    "hotels": (
        "Crestline Residency",
        "Deccan Crest Inn",
        "Emerald Business Suites",
        "HarborView Suites",
    ),
    "trains": (
        "RailConnect Express",
        "Southern Rail Desk",
        "InterCity Rail Booking",
    ),
}


@dataclass(frozen=True)
class ScenarioSpec:
    """Deterministic blueprint for generating one synthetic claim."""

    category: str
    scenario: str
    expected_decision: str
    applicable_rule_ids: tuple[str, ...]
    edge_case_type: str
    expected_missing_fields: tuple[str, ...]


DEV_SCENARIO_PLAN: tuple[ScenarioSpec, ...] = (
    # --- Meals (22 claims) ---
    *((ScenarioSpec("meals", "valid_meal_single", "approve", ("MEAL-01", "MEAL-04", "GEN-02", "GEN-04"), "valid", ()),) * 6),
    *((ScenarioSpec("meals", "valid_meal_multi_bill_under_cap", "approve", ("MEAL-01", "MEAL-02", "MEAL-04", "GEN-02", "GEN-04"), "valid", ()),) * 2),
    *((ScenarioSpec("meals", "violation_meal_single_over_cap", "reject", ("MEAL-01", "MEAL-04", "GEN-04"), "policy_violation", ()),) * 3),
    ScenarioSpec("meals", "cross_claim_meal_base", "approve", ("MEAL-01", "MEAL-02", "MEAL-04", "GEN-02", "GEN-04"), "valid", ()),
    ScenarioSpec("meals", "cross_claim_meal_over_cap", "reject", ("MEAL-01", "MEAL-02", "MEAL-04", "GEN-04"), "policy_violation", ()),
    ScenarioSpec("meals", "cross_claim_meal_base", "approve", ("MEAL-01", "MEAL-02", "MEAL-04", "GEN-02", "GEN-04"), "valid", ()),
    ScenarioSpec("meals", "cross_claim_meal_over_cap", "reject", ("MEAL-01", "MEAL-02", "MEAL-04", "GEN-04"), "policy_violation", ()),
    *((ScenarioSpec("meals", "missing_vendor_name", "needs_more_info", ("MEAL-03", "GEN-02", "GEN-03", "GEN-04"), "missing_info", ("vendor",)),) * 1),
    *((ScenarioSpec("meals", "missing_bill_date", "needs_more_info", ("MEAL-03", "GEN-02", "GEN-03", "GEN-04"), "missing_info", ("bill_date",)),) * 2),
    *((ScenarioSpec("meals", "missing_gst_number", "needs_more_info", ("GEN-02", "GEN-03", "GEN-04"), "missing_info", ("gst_number",)),) * 1),
    *((ScenarioSpec("meals", "ambiguous_multiple_totals", "needs_more_info", ("MEAL-03", "GEN-03", "GEN-04"), "ambiguous_info", ("amount",)),) * 1),
    *((ScenarioSpec("meals", "ambiguous_tax_conflict", "needs_more_info", ("MEAL-03", "GEN-03", "GEN-04"), "ambiguous_info", ("amount",)),) * 1),
    *((ScenarioSpec("meals", "ambiguous_handwritten_bill", "needs_more_info", ("MEAL-03", "GEN-03", "GEN-04"), "ambiguous_info", ("amount", "bill_date")),) * 1),

    # --- Cabs (16 claims) ---
    *((ScenarioSpec("cabs", "valid_cab_late_night", "approve", ("CAB-01", "CAB-02", "GEN-02", "GEN-04"), "valid", ()),) * 3),
    *((ScenarioSpec("cabs", "valid_cab_airport", "approve", ("CAB-01", "CAB-02", "GEN-02", "GEN-04"), "valid", ()),) * 3),
    *((ScenarioSpec("cabs", "violation_cab_daytime_non_airport", "reject", ("CAB-01", "CAB-04", "GEN-04"), "policy_violation", ()),) * 4),
    *((ScenarioSpec("cabs", "missing_cab_travel_time", "needs_more_info", ("CAB-01", "CAB-03", "GEN-03", "GEN-04"), "missing_info", ("cab_travel_time",)),) * 2),
    *((ScenarioSpec("cabs", "missing_travel_purpose", "needs_more_info", ("CAB-02", "CAB-03", "GEN-03", "GEN-04"), "missing_info", ("trip_purpose",)),) * 2),
    *((ScenarioSpec("cabs", "ambiguous_poor_date_format", "needs_more_info", ("CAB-03", "GEN-02", "GEN-03", "GEN-04"), "ambiguous_info", ("bill_date",)),) * 2),

    # --- Hotels (16 claims) ---
    *((ScenarioSpec("hotels", "valid_hotel_within_cap", "approve", ("HOTEL-01", "GEN-02", "GEN-04"), "valid", ()),) * 3),
    *((ScenarioSpec("hotels", "valid_hotel_approved_above_cap", "approve", ("HOTEL-01", "HOTEL-02", "GEN-02", "GEN-04"), "valid", ()),) * 3),
    *((ScenarioSpec("hotels", "violation_hotel_unapproved_above_cap", "reject", ("HOTEL-02", "HOTEL-04", "GEN-04"), "policy_violation", ()),) * 4),
    *((ScenarioSpec("hotels", "missing_hotel_approval_ref", "needs_more_info", ("HOTEL-02", "HOTEL-03", "GEN-03", "GEN-04"), "missing_info", ("prior_approval_ref",)),) * 2),
    *((ScenarioSpec("hotels", "ambiguous_claim_bill_mismatch", "needs_more_info", ("HOTEL-03", "GEN-03", "GEN-04"), "ambiguous_info", ("amount",)),) * 2),
    *((ScenarioSpec("hotels", "missing_gst_number", "needs_more_info", ("GEN-02", "GEN-03", "GEN-04"), "missing_info", ("gst_number",)),) * 2),

    # --- Trains (16 claims, including duplicate scenarios across categories) ---
    *((ScenarioSpec("trains", "valid_train_trip", "approve", ("TRAIN-01", "GEN-02", "GEN-04"), "valid", ()),) * 4),
    *((ScenarioSpec("trains", "violation_train_unrelated_trip", "reject", ("TRAIN-01", "TRAIN-02", "GEN-04"), "policy_violation", ()),) * 3),
    *((ScenarioSpec("trains", "missing_train_ticket_details", "needs_more_info", ("TRAIN-03", "GEN-03", "GEN-04"), "missing_info", ("ticket_number",)),) * 2),

    # --- Explicit Duplicate & Near-Duplicate Scenarios (7 claims across categories) ---
    # Seed records + duplicate targets
    ScenarioSpec("meals", "duplicate_exact_target", "reject", ("GEN-01", "GEN-04"), "duplicate_exact", ()),
    ScenarioSpec("cabs", "duplicate_exact_target", "reject", ("GEN-01", "GEN-04"), "duplicate_exact", ()),
    ScenarioSpec("trains", "duplicate_exact_target", "reject", ("GEN-01", "GEN-04"), "duplicate_exact", ()),
    ScenarioSpec("meals", "duplicate_bill_number_diff_vendor", "needs_more_info", ("GEN-01", "GEN-04"), "duplicate_bill_number_diff_vendor", ()),
    ScenarioSpec("trains", "duplicate_bill_number_diff_vendor", "needs_more_info", ("GEN-01", "GEN-04"), "duplicate_bill_number_diff_vendor", ()),
    ScenarioSpec("trains", "duplicate_same_vendor_date_diff_amount", "needs_more_info", ("GEN-01", "GEN-04"), "duplicate_same_vendor_date_diff_amount", ()),
    ScenarioSpec("trains", "near_duplicate_document", "needs_more_info", ("GEN-01", "GEN-04"), "near_duplicate", ()),
)


SEALED_SCENARIO_PLAN: tuple[ScenarioSpec, ...] = (
    # --- Meals (9 claims) ---
    *((ScenarioSpec("meals", "valid_meal_single", "approve", ("MEAL-01", "MEAL-04", "GEN-02", "GEN-04"), "valid", ()),) * 2),
    ScenarioSpec("meals", "valid_meal_multi_bill_under_cap", "approve", ("MEAL-01", "MEAL-02", "MEAL-04", "GEN-02", "GEN-04"), "valid", ()),
    ScenarioSpec("meals", "violation_meal_single_over_cap", "reject", ("MEAL-01", "MEAL-04", "GEN-04"), "policy_violation", ()),
    ScenarioSpec("meals", "cross_claim_meal_base", "approve", ("MEAL-01", "MEAL-02", "MEAL-04", "GEN-02", "GEN-04"), "valid", ()),
    ScenarioSpec("meals", "cross_claim_meal_over_cap", "reject", ("MEAL-01", "MEAL-02", "MEAL-04", "GEN-04"), "policy_violation", ()),
    ScenarioSpec("meals", "missing_bill_date", "needs_more_info", ("MEAL-03", "GEN-02", "GEN-03", "GEN-04"), "missing_info", ("bill_date",)),
    ScenarioSpec("meals", "ambiguous_multiple_totals", "needs_more_info", ("MEAL-03", "GEN-03", "GEN-04"), "ambiguous_info", ("amount",)),
    ScenarioSpec("meals", "ambiguous_handwritten_bill", "needs_more_info", ("MEAL-03", "GEN-03", "GEN-04"), "ambiguous_info", ("amount", "bill_date")),

    # --- Cabs (7 claims) ---
    ScenarioSpec("cabs", "valid_cab_late_night", "approve", ("CAB-01", "CAB-02", "GEN-02", "GEN-04"), "valid", ()),
    ScenarioSpec("cabs", "valid_cab_airport", "approve", ("CAB-01", "CAB-02", "GEN-02", "GEN-04"), "valid", ()),
    *((ScenarioSpec("cabs", "violation_cab_daytime_non_airport", "reject", ("CAB-01", "CAB-04", "GEN-04"), "policy_violation", ()),) * 2),
    ScenarioSpec("cabs", "missing_cab_travel_time", "needs_more_info", ("CAB-01", "CAB-03", "GEN-03", "GEN-04"), "missing_info", ("cab_travel_time",)),
    ScenarioSpec("cabs", "missing_travel_purpose", "needs_more_info", ("CAB-02", "CAB-03", "GEN-03", "GEN-04"), "missing_info", ("trip_purpose",)),
    ScenarioSpec("cabs", "ambiguous_poor_date_format", "needs_more_info", ("CAB-03", "GEN-02", "GEN-03", "GEN-04"), "ambiguous_info", ("bill_date",)),

    # --- Hotels (7 claims) ---
    ScenarioSpec("hotels", "valid_hotel_within_cap", "approve", ("HOTEL-01", "GEN-02", "GEN-04"), "valid", ()),
    ScenarioSpec("hotels", "valid_hotel_approved_above_cap", "approve", ("HOTEL-01", "HOTEL-02", "GEN-02", "GEN-04"), "valid", ()),
    *((ScenarioSpec("hotels", "violation_hotel_unapproved_above_cap", "reject", ("HOTEL-02", "HOTEL-04", "GEN-04"), "policy_violation", ()),) * 2),
    ScenarioSpec("hotels", "missing_hotel_approval_ref", "needs_more_info", ("HOTEL-02", "HOTEL-03", "GEN-03", "GEN-04"), "missing_info", ("prior_approval_ref",)),
    ScenarioSpec("hotels", "ambiguous_claim_bill_mismatch", "needs_more_info", ("HOTEL-03", "GEN-03", "GEN-04"), "ambiguous_info", ("amount",)),
    ScenarioSpec("hotels", "missing_gst_number", "needs_more_info", ("GEN-02", "GEN-03", "GEN-04"), "missing_info", ("gst_number",)),

    # --- Trains + Duplicates (7 claims) ---
    ScenarioSpec("trains", "valid_train_trip", "approve", ("TRAIN-01", "GEN-02", "GEN-04"), "valid", ()),
    ScenarioSpec("trains", "violation_train_unrelated_trip", "reject", ("TRAIN-01", "TRAIN-02", "GEN-04"), "policy_violation", ()),
    ScenarioSpec("trains", "missing_train_ticket_details", "needs_more_info", ("TRAIN-03", "GEN-03", "GEN-04"), "missing_info", ("ticket_number",)),
    ScenarioSpec("meals", "duplicate_exact_target", "reject", ("GEN-01", "GEN-04"), "duplicate_exact", ()),
    ScenarioSpec("cabs", "duplicate_bill_number_diff_vendor", "needs_more_info", ("GEN-01", "GEN-04"), "duplicate_bill_number_diff_vendor", ()),
    ScenarioSpec("hotels", "duplicate_same_vendor_date_diff_amount", "needs_more_info", ("GEN-01", "GEN-04"), "duplicate_same_vendor_date_diff_amount", ()),
    ScenarioSpec("trains", "near_duplicate_document", "needs_more_info", ("GEN-01", "GEN-04"), "near_duplicate", ()),
)


def normalize_vendor(name: str | None) -> str | None:
    """Normalize vendor text for deterministic fingerprint comparisons."""
    if not name:
        return None
    return " ".join(name.lower().strip().split())


def deterministic_uuid(key: str) -> str:
    """Return a deterministic UUID string derived from a stable key."""
    return str(uuid.uuid5(UUID_NAMESPACE, key))


def make_synthetic_gstin(rng: random.Random) -> str:
    """Build a clearly synthetic 15-character GSTIN placeholder."""
    state_code = rng.choice(("27", "29", "33", "07"))
    digits = rng.randint(1000, 9999)
    return f"{state_code}SYNTH{digits}F1Z5"


def build_employee_pool(
    rng: random.Random,
    prefix: str,
    count: int,
) -> list[dict[str, str]]:
    """Create deterministic synthetic employee profiles."""
    employees: list[dict[str, str]] = []
    for idx in range(1, count + 1):
        emp_code = f"{prefix}-EMP-{idx:03d}"
        employees.append(
            {
                "employee_id": emp_code,
                "employee_uuid": deterministic_uuid(emp_code),
                "grade": rng.choice(GRADES),
                "department": rng.choice(DEPARTMENTS),
            }
        )
    return employees


def render_bill_text(
    *,
    bill_record: dict[str, Any],
    style: int,
    scenario: str,
    trip_purpose: str,
) -> str:
    """Render a realistic synthetic invoice/receipt in plain text with varied formats."""
    vendor = bill_record["vendor_name"] or "[VENDOR ILLEGIBLE / MISSING]"
    bill_no = bill_record["bill_number"] or "[MISSING]"
    bill_date_text = bill_record["bill_date_raw"] or "[DATE MISSING]"
    gst_line = bill_record["gst_number"] or "[NOT PROVIDED]"
    amount = bill_record["amount"]
    support = bill_record["supporting_info"]
    category = bill_record["category"]

    if scenario == "ambiguous_handwritten_bill":
        return (
            "--- HANDWRITTEN CASH MEMO (SCANNED TRANSCRIPT) ---\n"
            f"Shop: {vendor}\n"
            f"Memo#: {bill_no}\n"
            "Date: 1?/10/26 (smudged)\n"
            f"Item: {category} - team dinner\n"
            "Total: Rs. 540 or 640 ??? (overwritten)\n"
            f"GSTIN: {gst_line}\n"
        )

    if scenario == "ambiguous_multiple_totals":
        return (
            f"=== {vendor.upper()} ===\n"
            f"Receipt No: {bill_no}\n"
            f"Date: {bill_date_text}\n"
            f"GSTIN: {gst_line}\n"
            f"Description: Business {category}\n"
            "Subtotal: INR 480.00\n"
            "Service Charge (optional): INR 48.00\n"
            "Printed Total: INR 504.00\n"
            "Hand-noted Final Paid?: INR 552.00\n"
        )

    if scenario == "ambiguous_tax_conflict":
        return (
            f"Vendor: {vendor}\n"
            f"Invoice Number: {bill_no}\n"
            f"Invoice Date: {bill_date_text}\n"
            f"GSTIN: {gst_line}\n"
            "Description: Business lunch (tax-inclusive vs tax-exclusive conflict)\n"
            "Subtotal (Tax-Excl): ₹500.00\n"
            "CGST + SGST (5%): ₹25.00\n"
            "Total Marked (Tax-Incl?): ₹500.00\n"
        )

    if style % 3 == 0:
        lines = [
            f"Vendor: {vendor}",
            f"Invoice Number: {bill_no}",
            f"Invoice Date: {bill_date_text}",
            f"GSTIN: {gst_line}",
            f"Category: {category}",
            f"Purpose Ref: {trip_purpose or '[MISSING]'}",
        ]
    elif style % 3 == 1:
        lines = [
            f"*** {vendor} ***",
            f"Bill #: {bill_no} | Date: {bill_date_text}",
            f"Tax ID (GSTIN): {gst_line}",
            f"Service Category: {category.upper()}",
        ]
    else:
        lines = [
            "TAX INVOICE (SYNTHETIC)",
            f"Merchant Name   : {vendor}",
            f"Document Number : {bill_no}",
            f"Document Date   : {bill_date_text}",
            f"GST Registration: {gst_line}",
        ]

    if category == "cabs":
        lines.append(f"Pickup Time: {support.get('pickup_time') or '[NOT RECORDED]'}")
        lines.append(f"Route: {support.get('route', 'City transit')}")
        lines.append(f"Airport Travel: {'Yes' if support.get('is_airport_travel') else 'No'}")
    elif category == "hotels":
        lines.append(f"Check-In: {support.get('check_in_date')} | Check-Out: {support.get('check_out_date')}")
        lines.append(f"Nights: {support.get('nights')} | Nightly Rate: ₹{support.get('nightly_rate'):.2f}")
        lines.append(f"Prior Approval Ref: {support.get('prior_approval_ref') or '[NOT PROVIDED]'}")
    elif category == "trains":
        lines.append(f"Ticket / PNR: {support.get('ticket_number') or '[MISSING]'}")
        lines.append(f"Route: {support.get('route') or '[MISSING]'}")
        lines.append(f"Travel Date: {support.get('ticket_travel_date') or '[MISSING]'}")

    if amount is not None:
        subtotal = round(amount / 1.05, 2)
        gst_amt = round(amount - subtotal, 2)
        lines.append(f"Subtotal: ₹{subtotal:.2f}")
        lines.append(f"GST: ₹{gst_amt:.2f}")
        lines.append(f"Total: ₹{amount:.2f}")
    else:
        lines.append("Total: [UNREADABLE]")

    return "\n".join(lines) + "\n"


def _build_reason(spec: ScenarioSpec, details: str) -> str:
    rules_str = ", ".join(spec.applicable_rule_ids)
    return f"{details} (Cited rules: {rules_str})."


def generate_dataset_split(
    *,
    split_name: str,
    prefix: str,
    seed: int,
    plan: tuple[ScenarioSpec, ...],
    employee_count: int,
    claim_forms_dir: Path,
    bill_docs_dir: Path,
    extractions_dir: Path,
) -> tuple[list[dict[str, str]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Generate deterministic claim forms, TXT bill documents, extraction JSONs, and labels."""
    rng = random.Random(seed)
    claim_forms_dir.mkdir(parents=True, exist_ok=True)
    bill_docs_dir.mkdir(parents=True, exist_ok=True)
    extractions_dir.mkdir(parents=True, exist_ok=True)

    employees = build_employee_pool(rng, prefix=prefix, count=employee_count)
    claims_index: list[dict[str, str]] = []
    labels: list[dict[str, Any]] = []

    # Track prior compliant claims so cross-claim and duplicate scenarios link cleanly.
    cross_claim_context: dict[str, Any] = {}
    duplicate_seeds_by_category: dict[str, dict[str, Any]] = {}
    bill_counter = 0

    for idx, spec in enumerate(plan, start=1):
        claim_id = f"{prefix}-CLM-{idx:04d}"
        claim_uuid = deterministic_uuid(claim_id)

        if spec.scenario == "cross_claim_meal_over_cap" and "last_base" in cross_claim_context:
            base_ctx = cross_claim_context.pop("last_base")
            emp = base_ctx["employee"]
            trip_start = base_ctx["trip_start"]
            trip_end = base_ctx["trip_end"]
            bill_date = base_ctx["bill_date"]
        else:
            emp = employees[(idx - 1) % len(employees)]
            offset_days = rng.randint(0, 20)
            trip_start = BASE_TRIP_DATE + timedelta(days=offset_days)
            trip_end = trip_start + timedelta(days=rng.randint(1, 3))
            bill_date = trip_start + timedelta(days=rng.randint(0, (trip_end - trip_start).days))

        submitted_date = trip_end + timedelta(days=rng.randint(1, 3))
        trip_purpose = rng.choice(TRIP_PURPOSES)
        if spec.scenario == "missing_travel_purpose":
            trip_purpose = ""

        bills_for_claim: list[dict[str, Any]] = []
        missing_fields: list[str] = list(spec.expected_missing_fields)
        reason_detail = ""

        def next_bill_id() -> str:
            nonlocal bill_counter
            bill_counter += 1
            return f"{prefix}-BILL-{bill_counter:04d}"

        # Build bill(s) per scenario
        if spec.scenario == "valid_meal_multi_bill_under_cap":
            amt1 = round(rng.uniform(220.0, 360.0), 2)
            amt2 = round(rng.uniform(220.0, 380.0), 2)
            for sub_i, amt in enumerate((amt1, amt2), start=1):
                vendor = rng.choice(VENDORS["meals"])
                b_id = next_bill_id()
                bills_for_claim.append(
                    {
                        "bill_id": b_id,
                        "bill_uuid": deterministic_uuid(b_id),
                        "vendor_name": vendor,
                        "vendor_normalized": normalize_vendor(vendor),
                        "bill_number": f"INV-{prefix}-{idx:03d}-{sub_i}",
                        "bill_date": bill_date.isoformat(),
                        "bill_date_raw": bill_date.isoformat(),
                        "amount": amt,
                        "category": "meals",
                        "gst_number": make_synthetic_gstin(rng),
                        "currency": "INR",
                        "supporting_info": {"meal_type": "Business meal"},
                    }
                )
            reason_detail = (
                f"Two meal bills on {bill_date.isoformat()} aggregate to "
                f"₹{amt1 + amt2:.2f}, within the ₹800.00 daily cap."
            )
        elif spec.scenario == "cross_claim_meal_base":
            amt = 430.00
            vendor = rng.choice(VENDORS["meals"])
            b_id = next_bill_id()
            bills_for_claim.append(
                {
                    "bill_id": b_id,
                    "bill_uuid": deterministic_uuid(b_id),
                    "vendor_name": vendor,
                    "vendor_normalized": normalize_vendor(vendor),
                    "bill_number": f"INV-{prefix}-{idx:03d}",
                    "bill_date": bill_date.isoformat(),
                    "bill_date_raw": bill_date.isoformat(),
                    "amount": amt,
                    "category": "meals",
                    "gst_number": make_synthetic_gstin(rng),
                    "currency": "INR",
                    "supporting_info": {"meal_type": "Lunch"},
                }
            )
            cross_claim_context["last_base"] = {
                "employee": emp,
                "trip_start": trip_start,
                "trip_end": trip_end,
                "bill_date": bill_date,
                "amount": amt,
            }
            reason_detail = (
                f"Initial meal claim of ₹{amt:.2f} on {bill_date.isoformat()} "
                "is within the ₹800.00 daily limit."
            )
        elif spec.scenario == "cross_claim_meal_over_cap":
            amt = 460.00
            vendor = rng.choice(VENDORS["meals"])
            b_id = next_bill_id()
            bills_for_claim.append(
                {
                    "bill_id": b_id,
                    "bill_uuid": deterministic_uuid(b_id),
                    "vendor_name": vendor,
                    "vendor_normalized": normalize_vendor(vendor),
                    "bill_number": f"INV-{prefix}-{idx:03d}",
                    "bill_date": bill_date.isoformat(),
                    "bill_date_raw": bill_date.isoformat(),
                    "amount": amt,
                    "category": "meals",
                    "gst_number": make_synthetic_gstin(rng),
                    "currency": "INR",
                    "supporting_info": {"meal_type": "Dinner"},
                }
            )
            reason_detail = (
                f"Cross-claim daily meal aggregation on {bill_date.isoformat()} reaches "
                "₹890.00 (₹430.00 + ₹460.00), exceeding the ₹800.00 daily cap."
            )
        elif spec.scenario == "duplicate_exact_target":
            source_bill = duplicate_seeds_by_category[spec.category]
            b_id = next_bill_id()
            bills_for_claim.append(
                {
                    "bill_id": b_id,
                    "bill_uuid": deterministic_uuid(b_id),
                    "vendor_name": source_bill["vendor_name"],
                    "vendor_normalized": source_bill["vendor_normalized"],
                    "bill_number": source_bill["bill_number"],
                    "bill_date": source_bill["bill_date"],
                    "bill_date_raw": source_bill["bill_date"],
                    "amount": source_bill["amount"],
                    "category": spec.category,
                    "gst_number": source_bill["gst_number"],
                    "currency": "INR",
                    "supporting_info": dict(source_bill["supporting_info"]),
                }
            )
            reason_detail = (
                f"Exact duplicate of bill {source_bill['bill_number']} from "
                f"{source_bill['vendor_name']} on {source_bill['bill_date']} "
                f"for ₹{source_bill['amount']:.2f}."
            )
        elif spec.scenario == "duplicate_bill_number_diff_vendor":
            source_bill = duplicate_seeds_by_category[spec.category]
            alt_vendor = next(
                v for v in VENDORS[spec.category] if v != source_bill["vendor_name"]
            )
            b_id = next_bill_id()
            bills_for_claim.append(
                {
                    "bill_id": b_id,
                    "bill_uuid": deterministic_uuid(b_id),
                    "vendor_name": alt_vendor,
                    "vendor_normalized": normalize_vendor(alt_vendor),
                    "bill_number": source_bill["bill_number"],
                    "bill_date": bill_date.isoformat(),
                    "bill_date_raw": bill_date.isoformat(),
                    "amount": source_bill["amount"],
                    "category": spec.category,
                    "gst_number": make_synthetic_gstin(rng),
                    "currency": "INR",
                    "supporting_info": dict(source_bill["supporting_info"]),
                }
            )
            reason_detail = (
                f"Bill number {source_bill['bill_number']} collides with an earlier "
                "submission from a different vendor; manual verification required."
            )
        elif spec.scenario == "duplicate_same_vendor_date_diff_amount":
            source_bill = duplicate_seeds_by_category[spec.category]
            b_id = next_bill_id()
            alt_amount = round(float(source_bill["amount"]) + 75.00, 2)
            bills_for_claim.append(
                {
                    "bill_id": b_id,
                    "bill_uuid": deterministic_uuid(b_id),
                    "vendor_name": source_bill["vendor_name"],
                    "vendor_normalized": source_bill["vendor_normalized"],
                    "bill_number": f"INV-{prefix}-{idx:03d}-ALT",
                    "bill_date": source_bill["bill_date"],
                    "bill_date_raw": source_bill["bill_date"],
                    "amount": alt_amount,
                    "category": spec.category,
                    "gst_number": source_bill["gst_number"],
                    "currency": "INR",
                    "supporting_info": dict(source_bill["supporting_info"]),
                }
            )
            reason_detail = (
                f"Same vendor ({source_bill['vendor_name']}) and date "
                f"({source_bill['bill_date']}) submitted with conflicting amount ₹{alt_amount:.2f}."
            )
        elif spec.scenario == "near_duplicate_document":
            source_bill = duplicate_seeds_by_category[spec.category]
            b_id = next_bill_id()
            bills_for_claim.append(
                {
                    "bill_id": b_id,
                    "bill_uuid": deterministic_uuid(b_id),
                    "vendor_name": source_bill["vendor_name"],
                    "vendor_normalized": source_bill["vendor_normalized"],
                    "bill_number": f"{source_bill['bill_number']}-A",
                    "bill_date": source_bill["bill_date"],
                    "bill_date_raw": source_bill["bill_date"],
                    "amount": source_bill["amount"],
                    "category": spec.category,
                    "gst_number": source_bill["gst_number"],
                    "currency": "INR",
                    "supporting_info": dict(source_bill["supporting_info"]),
                }
            )
            reason_detail = (
                "Near-duplicate document sharing vendor, date, and amount with only a "
                "minor bill number suffix variation; verification required."
            )
        else:
            vendor = rng.choice(VENDORS[spec.category])
            b_id = next_bill_id()
            bill_number = f"INV-{prefix}-{idx:03d}"
            bill_date_iso: str | None = bill_date.isoformat()
            bill_date_raw: str | None = bill_date.isoformat()
            gst_number: str | None = make_synthetic_gstin(rng)
            amount: float | None = None
            support: dict[str, Any] = {}

            if spec.category == "meals":
                if spec.scenario == "valid_meal_single":
                    amount = round(rng.uniform(280.0, 740.0), 2)
                    reason_detail = f"Single meal expense ₹{amount:.2f} is within the ₹800.00 daily limit."
                elif spec.scenario == "violation_meal_single_over_cap":
                    amount = round(rng.uniform(860.0, 1450.0), 2)
                    reason_detail = f"Single meal expense ₹{amount:.2f} exceeds the ₹800.00 daily cap."
                elif spec.scenario == "missing_vendor_name":
                    vendor = None
                    amount = 420.00
                    reason_detail = "Meal receipt is missing a readable vendor name."
                elif spec.scenario == "missing_bill_date":
                    bill_date_iso = None
                    bill_date_raw = None
                    amount = 510.00
                    reason_detail = "Meal receipt is missing the bill date required for daily aggregation."
                elif spec.scenario == "missing_gst_number":
                    gst_number = None
                    amount = 525.00
                    reason_detail = "Meal invoice itemizes GST without a vendor GSTIN."
                elif spec.scenario == "ambiguous_multiple_totals":
                    amount = None
                    reason_detail = "Meal receipt contains multiple conflicting totals (₹504.00 vs ₹552.00)."
                elif spec.scenario == "ambiguous_tax_conflict":
                    amount = None
                    reason_detail = "Meal invoice subtotal + GST conflicts with printed final total."
                elif spec.scenario == "ambiguous_handwritten_bill":
                    amount = None
                    bill_date_iso = None
                    bill_date_raw = "1?/10/26"
                    reason_detail = "Handwritten meal memo has illegible date and overwritten total."

            elif spec.category == "cabs":
                amount = round(rng.uniform(320.0, 890.0), 2)
                if spec.scenario == "valid_cab_late_night":
                    support = {"pickup_time": "22:15", "route": "Office to Residence", "is_airport_travel": False}
                    reason_detail = "Cab taken after 21:00 (22:15) with valid business travel purpose."
                elif spec.scenario == "valid_cab_airport":
                    support = {"pickup_time": "10:40", "route": "Airport Terminal 2 to Hotel", "is_airport_travel": True}
                    reason_detail = "Daytime cab qualifies under explicit airport-related travel exception."
                elif spec.scenario == "violation_cab_daytime_non_airport":
                    support = {"pickup_time": "14:20", "route": "Office to City Center", "is_airport_travel": False}
                    reason_detail = "Cab taken at 14:20 (before 21:00) without airport travel justification."
                elif spec.scenario == "missing_cab_travel_time":
                    support = {"pickup_time": None, "route": "Local client visit", "is_airport_travel": False}
                    reason_detail = "Cab receipt omits pickup time and shows no airport travel justification."
                elif spec.scenario == "missing_travel_purpose":
                    support = {"pickup_time": "22:30", "route": "Client site to Hotel", "is_airport_travel": False}
                    reason_detail = "Claim form is missing the required business travel purpose."
                elif spec.scenario == "ambiguous_poor_date_format":
                    bill_date_iso = None
                    bill_date_raw = "10/11/26"
                    support = {"pickup_time": "21:45", "route": "Airport Pickup", "is_airport_travel": True}
                    reason_detail = "Cab receipt contains ambiguous slash-formatted date '10/11/26'."

            elif spec.category == "hotels":
                nights = rng.randint(1, 2)
                check_in = trip_start
                check_out = trip_start + timedelta(days=nights)
                if spec.scenario == "valid_hotel_within_cap":
                    nightly = round(rng.uniform(2600.0, 3850.0), 2)
                    amount = round(nightly * nights, 2)
                    support = {
                        "check_in_date": check_in.isoformat(),
                        "check_out_date": check_out.isoformat(),
                        "nights": nights,
                        "nightly_rate": nightly,
                        "prior_approval_ref": None,
                        "prior_approval_status": "not_required",
                    }
                    reason_detail = f"Hotel nightly rate ₹{nightly:.2f} is within the ₹4,000.00 cap."
                elif spec.scenario == "valid_hotel_approved_above_cap":
                    nightly = round(rng.uniform(4300.0, 5600.0), 2)
                    amount = round(nightly * nights, 2)
                    approval_ref = f"APR-{prefix}-{idx:03d}"
                    support = {
                        "check_in_date": check_in.isoformat(),
                        "check_out_date": check_out.isoformat(),
                        "nights": nights,
                        "nightly_rate": nightly,
                        "prior_approval_ref": approval_ref,
                        "prior_approval_status": "approved",
                    }
                    reason_detail = (
                        f"Hotel nightly rate ₹{nightly:.2f} exceeds ₹4,000.00 and has valid "
                        f"prior approval reference {approval_ref}."
                    )
                elif spec.scenario == "violation_hotel_unapproved_above_cap":
                    nightly = round(rng.uniform(4400.0, 6200.0), 2)
                    amount = round(nightly * nights, 2)
                    support = {
                        "check_in_date": check_in.isoformat(),
                        "check_out_date": check_out.isoformat(),
                        "nights": nights,
                        "nightly_rate": nightly,
                        "prior_approval_ref": None,
                        "prior_approval_status": "none",
                    }
                    reason_detail = (
                        f"Hotel nightly rate ₹{nightly:.2f} exceeds ₹4,000.00 without prior approval."
                    )
                elif spec.scenario == "missing_hotel_approval_ref":
                    nightly = 4750.00
                    amount = round(nightly * nights, 2)
                    support = {
                        "check_in_date": check_in.isoformat(),
                        "check_out_date": check_out.isoformat(),
                        "nights": nights,
                        "nightly_rate": nightly,
                        "prior_approval_ref": None,
                        "prior_approval_status": "claimed_but_reference_missing",
                    }
                    reason_detail = (
                        "Hotel nightly rate exceeds ₹4,000.00 and claims prior approval, "
                        "but prior_approval_ref is missing."
                    )
                elif spec.scenario == "ambiguous_claim_bill_mismatch":
                    nightly = 3200.00
                    amount = round(nightly * nights, 2)
                    support = {
                        "check_in_date": check_in.isoformat(),
                        "check_out_date": check_out.isoformat(),
                        "nights": nights,
                        "nightly_rate": nightly,
                        "prior_approval_ref": None,
                        "prior_approval_status": "not_required",
                        "claimed_form_amount_override": round(amount + 550.00, 2),
                    }
                    reason_detail = (
                        f"Claim form amount (₹{amount + 550.00:.2f}) does not match hotel bill "
                        f"total (₹{amount:.2f})."
                    )
                elif spec.scenario == "missing_gst_number":
                    nightly = 3100.00
                    amount = round(nightly * nights, 2)
                    gst_number = None
                    support = {
                        "check_in_date": check_in.isoformat(),
                        "check_out_date": check_out.isoformat(),
                        "nights": nights,
                        "nightly_rate": nightly,
                        "prior_approval_ref": None,
                        "prior_approval_status": "not_required",
                    }
                    reason_detail = "Hotel tax invoice itemizes GST without a valid vendor GSTIN."

            elif spec.category == "trains":
                amount = round(rng.uniform(650.0, 2400.0), 2)
                pnr = f"PNR{rng.randint(4000000, 9999999)}"
                route = rng.choice(("BLR -> HYD", "BOM -> PNQ", "MAS -> BLR", "DEL -> JAI"))
                if spec.scenario == "valid_train_trip":
                    support = {
                        "ticket_number": pnr,
                        "route": route,
                        "ticket_travel_date": bill_date.isoformat(),
                    }
                    reason_detail = (
                        f"Train ticket {pnr} ({route}) on {bill_date.isoformat()} aligns with "
                        f"trip window [{trip_start.isoformat()}, {trip_end.isoformat()}]."
                    )
                elif spec.scenario == "violation_train_unrelated_trip":
                    outside_date = trip_end + timedelta(days=12)
                    bill_date_iso = outside_date.isoformat()
                    bill_date_raw = outside_date.isoformat()
                    support = {
                        "ticket_number": pnr,
                        "route": route,
                        "ticket_travel_date": outside_date.isoformat(),
                    }
                    reason_detail = (
                        f"Train ticket travel date {outside_date.isoformat()} falls outside trip "
                        f"window [{trip_start.isoformat()}, {trip_end.isoformat()}]."
                    )
                elif spec.scenario == "missing_train_ticket_details":
                    support = {
                        "ticket_number": None,
                        "route": route,
                        "ticket_travel_date": bill_date.isoformat(),
                    }
                    reason_detail = "Train claim is missing the PNR/ticket number required for verification."

            bill_entry = {
                "bill_id": b_id,
                "bill_uuid": deterministic_uuid(b_id),
                "vendor_name": vendor,
                "vendor_normalized": normalize_vendor(vendor),
                "bill_number": bill_number,
                "bill_date": bill_date_iso,
                "bill_date_raw": bill_date_raw,
                "amount": amount,
                "category": spec.category,
                "gst_number": gst_number,
                "currency": "INR",
                "supporting_info": support,
            }
            bills_for_claim.append(bill_entry)

            # Register first compliant bill per category as a clean seed for duplicate tests.
            if (
                spec.expected_decision == "approve"
                and spec.category not in duplicate_seeds_by_category
                and len(bills_for_claim) == 1
            ):
                duplicate_seeds_by_category[spec.category] = bill_entry

        # Compute claim form total (with explicit mismatch override when testing ambiguity).
        numeric_amounts = [b["amount"] for b in bills_for_claim if b["amount"] is not None]
        claimed_amount: float | None = round(sum(numeric_amounts), 2) if numeric_amounts else None
        if bills_for_claim and "claimed_form_amount_override" in bills_for_claim[0]["supporting_info"]:
            claimed_amount = bills_for_claim[0]["supporting_info"]["claimed_form_amount_override"]

        # Write TXT bill documents
        source_docs: list[str] = []
        for b_idx, bill_entry in enumerate(bills_for_claim):
            txt_path = bill_docs_dir / f"{bill_entry['bill_id']}.txt"
            txt_content = render_bill_text(
                bill_record=bill_entry,
                style=idx + b_idx,
                scenario=spec.scenario,
                trip_purpose=trip_purpose,
            )
            txt_path.write_text(txt_content, encoding="utf-8")
            rel_txt = str(txt_path.relative_to(bill_docs_dir.parent.parent))
            bill_entry["source_document"] = rel_txt.replace("\\", "/")
            source_docs.append(bill_entry["source_document"])

        # Write JSON claim form
        claim_form = {
            "claim_id": claim_id,
            "claim_uuid": claim_uuid,
            "dataset_split": split_name,
            "policy_version": POLICY_VERSION,
            "synthetic_employee_id": emp["employee_id"],
            "employee_uuid": emp["employee_uuid"],
            "employee_grade": emp["grade"],
            "department": emp["department"],
            "trip_purpose": trip_purpose,
            "travel_start_date": trip_start.isoformat(),
            "travel_end_date": trip_end.isoformat(),
            "submission_date": submitted_date.isoformat(),
            "claimed_amount": claimed_amount,
            "currency": "INR",
            "category": spec.category,
            "bills": bills_for_claim,
        }
        claim_form_path = claim_forms_dir / f"{claim_id}.json"
        claim_form_path.write_text(json.dumps(claim_form, indent=2), encoding="utf-8")

        # Write extraction-style JSON record per claim
        primary_bill = bills_for_claim[0]
        extraction_status = "complete" if not missing_fields else "incomplete"
        extraction_record = {
            "claim_id": claim_id,
            "vendor": primary_bill["vendor_name"],
            "date": primary_bill["bill_date"],
            "amount": primary_bill["amount"],
            "category": spec.category,
            "gst_number": primary_bill["gst_number"],
            "extraction_status": extraction_status,
            "missing_fields": missing_fields,
            "source_document": source_docs[0],
            "bills": [
                {
                    "bill_id": b["bill_id"],
                    "vendor": b["vendor_name"],
                    "date": b["bill_date"],
                    "amount": b["amount"],
                    "category": b["category"],
                    "gst_number": b["gst_number"],
                    "bill_number": b["bill_number"],
                    "source_document": b["source_document"],
                }
                for b in bills_for_claim
            ],
        }
        extraction_path = extractions_dir / f"{claim_id}_extraction.json"
        extraction_path.write_text(json.dumps(extraction_record, indent=2), encoding="utf-8")

        claims_index.append(
            {
                "claim_id": claim_id,
                "claim_uuid": claim_uuid,
                "category": spec.category,
                "claim_form_path": str(claim_form_path.relative_to(claim_forms_dir.parent.parent)).replace("\\", "/"),
                "extraction_path": str(extraction_path.relative_to(extractions_dir.parent.parent)).replace("\\", "/"),
            }
        )

        labels.append(
            {
                "claim_id": claim_id,
                "expected_decision": spec.expected_decision,
                "applicable_rule_ids": list(spec.applicable_rule_ids),
                "expected_reason": _build_reason(spec, reason_detail),
                "edge_case_type": spec.edge_case_type,
                "expected_missing_fields": missing_fields,
            }
        )

    return employees, claims_index, labels


def sha256_file(path: Path) -> str:
    """Compute hex SHA-256 digest of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_sealed_manifest(
    *,
    sealed_root: Path,
    seed: int,
    claim_count: int,
    bill_count: int,
    labels: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build manifest with SHA-256 digests for all sealed dataset artifacts."""
    file_hashes: dict[str, str] = {}
    for file_path in sorted(sealed_root.rglob("*")):
        if file_path.is_file() and file_path.name != "manifest.json":
            rel = file_path.relative_to(sealed_root).as_posix()
            file_hashes[rel] = sha256_file(file_path)

    return {
        "dataset_name": "ClaimTwin AI Sealed Evaluation Dataset",
        "dataset_version": DATASET_VERSION,
        "policy_version": POLICY_VERSION,
        "seed": seed,
        "generation_timestamp": REFERENCE_TIMESTAMP,
        "claim_count": claim_count,
        "bill_count": bill_count,
        "decision_counts": dict(Counter(item["expected_decision"] for item in labels)),
        "edge_case_counts": dict(Counter(item["edge_case_type"] for item in labels)),
        "isolation_policy": (
            "Ground-truth labels under labels/sealed_labels.json must never be loaded "
            "during development, prompt tuning, RAG retrieval, or rule calibration."
        ),
        "file_count": len(file_hashes),
        "sha256_hashes": file_hashes,
    }


def summarize_dataset(
    claims_dir: Path,
    labels: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compute category, decision, and edge-case counts for reporting."""
    category_counts: Counter[str] = Counter()
    bill_count = 0
    for form_file in sorted(claims_dir.glob("*.json")):
        form = json.loads(form_file.read_text(encoding="utf-8"))
        category_counts[form["category"]] += 1
        bill_count += len(form["bills"])

    return {
        "claim_count": len(labels),
        "bill_count": bill_count,
        "category_counts": dict(sorted(category_counts.items())),
        "decision_counts": dict(sorted(Counter(l["expected_decision"] for l in labels).items())),
        "edge_case_counts": dict(sorted(Counter(l["edge_case_type"] for l in labels).items())),
    }


def generate_all(
    *,
    synthetic_dir: Path,
    sealed_dir: Path,
    dev_seed: int = DEFAULT_DEV_SEED,
    sealed_seed: int = DEFAULT_SEALED_SEED,
) -> dict[str, Any]:
    """Generate both the 70-claim development dataset and 30-claim sealed dataset."""
    dev_claims_root = synthetic_dir / "claims"
    dev_out_root = synthetic_dir / "dev"
    dev_out_root.mkdir(parents=True, exist_ok=True)

    dev_employees, dev_claims_index, dev_labels = generate_dataset_split(
        split_name="dev",
        prefix="DEV",
        seed=dev_seed,
        plan=DEV_SCENARIO_PLAN,
        employee_count=25,
        claim_forms_dir=dev_claims_root / "claim_forms",
        bill_docs_dir=dev_claims_root / "bill_documents",
        extractions_dir=dev_claims_root / "extraction_records",
    )

    (dev_out_root / "employees.json").write_text(
        json.dumps(dev_employees, indent=2), encoding="utf-8"
    )
    (dev_out_root / "dev_claims.json").write_text(
        json.dumps(dev_claims_index, indent=2), encoding="utf-8"
    )
    (dev_out_root / "dev_labels.json").write_text(
        json.dumps(dev_labels, indent=2), encoding="utf-8"
    )

    dev_summary = summarize_dataset(dev_claims_root / "claim_forms", dev_labels)
    dev_summary.update(
        {
            "seed": dev_seed,
            "dataset_version": DATASET_VERSION,
            "policy_version": POLICY_VERSION,
            "generation_timestamp": REFERENCE_TIMESTAMP,
        }
    )
    (dev_out_root / "generation_summary.json").write_text(
        json.dumps(dev_summary, indent=2), encoding="utf-8"
    )

    # Sealed evaluation dataset (independent seed, disjoint IDs, isolated labels/)
    sealed_dir.mkdir(parents=True, exist_ok=True)
    sealed_labels_dir = sealed_dir / "labels"
    sealed_labels_dir.mkdir(parents=True, exist_ok=True)

    sealed_employees, sealed_claims_index, sealed_labels = generate_dataset_split(
        split_name="sealed",
        prefix="SEAL",
        seed=sealed_seed,
        plan=SEALED_SCENARIO_PLAN,
        employee_count=15,
        claim_forms_dir=sealed_dir / "claim_forms",
        bill_docs_dir=sealed_dir / "bill_documents",
        extractions_dir=sealed_dir / "claims",
    )

    (sealed_labels_dir / "sealed_employees.json").write_text(
        json.dumps(sealed_employees, indent=2), encoding="utf-8"
    )
    (sealed_labels_dir / "sealed_labels.json").write_text(
        json.dumps(sealed_labels, indent=2), encoding="utf-8"
    )

    sealed_summary = summarize_dataset(sealed_dir / "claim_forms", sealed_labels)
    manifest = build_sealed_manifest(
        sealed_root=sealed_dir,
        seed=sealed_seed,
        claim_count=sealed_summary["claim_count"],
        bill_count=sealed_summary["bill_count"],
        labels=sealed_labels,
    )
    (sealed_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )

    return {
        "dev": dev_summary,
        "sealed": {
            "claim_count": manifest["claim_count"],
            "bill_count": manifest["bill_count"],
            "seed": sealed_seed,
            "decision_counts": manifest["decision_counts"],
            "edge_case_counts": manifest["edge_case_counts"],
            "category_counts": sealed_summary["category_counts"],
            "file_count": manifest["file_count"],
        },
    }


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments for synthetic claims generation."""
    parser = argparse.ArgumentParser(
        description="Generate deterministic development and sealed synthetic claims."
    )
    parser.add_argument(
        "--synthetic-dir",
        type=Path,
        default=REPO_ROOT / "data" / "synthetic",
        help="Output directory for development claims and labels.",
    )
    parser.add_argument(
        "--sealed-dir",
        type=Path,
        default=REPO_ROOT / "data" / "sealed",
        help="Output directory for sealed evaluation claims and manifest.",
    )
    parser.add_argument("--dev-seed", type=int, default=DEFAULT_DEV_SEED)
    parser.add_argument("--sealed-seed", type=int, default=DEFAULT_SEALED_SEED)
    return parser.parse_args()


def main() -> None:
    """Entrypoint for generating synthetic dev and sealed datasets."""
    args = parse_args()
    summary = generate_all(
        synthetic_dir=args.synthetic_dir,
        sealed_dir=args.sealed_dir,
        dev_seed=args.dev_seed,
        sealed_seed=args.sealed_seed,
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
