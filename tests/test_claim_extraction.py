
"""Tests for claim-aware extraction and reconciliation."""

import json
from decimal import Decimal
from uuid import uuid4

import pytest

from backend.app.extraction.claim_context import (
    load_claim_context,
    get_bill_context,
)

from backend.app.extraction.claim_service import (
    extract_claim,
)


def make_claim(
    tmp_path,
    *,
    category="meals",
    bill_category=None,
    claimed_amount="100.00",
    trip_purpose="Client meeting",
    receipts=None,
):
    """Create isolated claim and receipt fixtures."""

    if receipts is None:
        receipts = [
            "Vendor: Test Restaurant\n"
            "Bill Number: INV-001\n"
            "Date: 2026-10-07\n"
            "Category: meals\n"
            "Total: INR 100.00\n"
        ]

    root = tmp_path / "synthetic"

    documents = root / "claims" / "bill_documents"
    documents.mkdir(parents=True)

    forms = root / "claims" / "claim_forms"
    forms.mkdir(parents=True)

    bills = []

    for index, receipt in enumerate(receipts, start=1):

        bill_id = f"TEST-BILL-{index:04d}"
        filename = f"{bill_id}.txt"

        (documents / filename).write_text(
            receipt,
            encoding="utf-8",
        )

        bills.append(
            {
                "bill_id": bill_id,
                "bill_uuid": str(uuid4()),
                "category": bill_category or category,
                "source_document": (
                    f"claims/bill_documents/{filename}"
                ),
            }
        )

    payload = {
        "claim_id": "TEST-CLM-0001",
        "claim_uuid": str(uuid4()),
        "employee_uuid": str(uuid4()),
        "policy_version": "v1",
        "category": category,
        "trip_purpose": trip_purpose,
        "travel_start_date": "2026-10-06",
        "travel_end_date": "2026-10-08",
        "submission_date": "2026-10-09",
        "currency": "INR",
        "claimed_amount": claimed_amount,
        "bills": bills,
    }

    claim_file = forms / "TEST-CLM-0001.json"

    claim_file.write_text(
        json.dumps(payload),
        encoding="utf-8",
    )

    return claim_file, root


@pytest.mark.parametrize(
    "original,expected",
    [
        ("meals", "meals"),
        ("cabs", "cab"),
        ("hotels", "hotel"),
        ("trains", "train"),
    ],
)
def test_claim_category_normalization(
    tmp_path,
    original,
    expected,
):
    claim_file, _ = make_claim(
        tmp_path,
        category=original,
    )

    claim = load_claim_context(claim_file)

    assert claim.category == expected
    assert claim.bills[0].category == expected


def test_complete_claim_extraction(tmp_path):

    claim_file, root = make_claim(tmp_path)

    result = extract_claim(claim_file, root)

    assert result.extracted_total == Decimal("100.00")
    assert result.needs_more_info is False
    assert len(result.bills) == 1

    bill = result.bills[0]

    assert bill.effective_category == "meals"
    assert bill.category_source == "receipt"


def test_claim_category_fallback_preserves_receipt(
    tmp_path,
):
    claim_file, root = make_claim(
        tmp_path,
        receipts=[
            "Vendor: Test Restaurant\n"
            "Bill Number: INV-001\n"
            "Date: 2026-10-07\n"
            "Total: INR 100.00\n"
        ],
    )

    result = extract_claim(claim_file, root)
    bill = result.bills[0]

    assert bill.extraction.fields.category.value is None

    assert "category" in bill.extraction.missing_fields

    assert bill.effective_category == "meals"
    assert bill.category_source == "claim_form"

    assert bill.category_source_file == claim_file.name

    assert "category" not in bill.missing_fields
    assert result.needs_more_info is False


def test_conflicting_receipt_category(tmp_path):

    claim_file, root = make_claim(
        tmp_path,
        category="meals",
        receipts=[
            "Vendor: Test Transport\n"
            "Bill Number: INV-001\n"
            "Date: 2026-10-07\n"
            "Category: cab\n"
            "Pickup Time: 22:30\n"
            "Total: INR 100.00\n"
        ],
    )

    result = extract_claim(claim_file, root)
    bill = result.bills[0]

    assert bill.effective_category is None
    assert bill.category_source == "unresolved"
    assert bill.extraction.fields.category.value == "cab"

    assert bill.ambiguities
    assert result.needs_more_info is True


def test_conflicting_claim_and_bill_category(tmp_path):

    claim_file, root = make_claim(
        tmp_path,
        category="meals",
        bill_category="cabs",
    )

    result = extract_claim(claim_file, root)

    assert result.bills[0].effective_category is None
    assert result.needs_more_info is True


def test_multi_bill_claim_total(tmp_path):

    claim_file, root = make_claim(
        tmp_path,
        claimed_amount="300.00",
        receipts=[
            "Vendor: Restaurant A\n"
            "Bill Number: INV-001\n"
            "Date: 2026-10-07\n"
            "Category: meals\n"
            "Total: INR 100.00\n",

            "Vendor: Restaurant B\n"
            "Bill Number: INV-002\n"
            "Date: 2026-10-07\n"
            "Category: meals\n"
            "Total: INR 200.00\n",
        ],
    )

    result = extract_claim(claim_file, root)

    assert len(result.bills) == 2
    assert result.extracted_total == Decimal("300.00")
    assert result.needs_more_info is False


def test_claim_amount_mismatch(tmp_path):

    claim_file, root = make_claim(
        tmp_path,
        claimed_amount="150.00",
    )

    result = extract_claim(claim_file, root)

    assert result.extracted_total == Decimal("100.00")

    assert result.claim_context.claimed_amount == Decimal(
        "150.00"
    )

    assert result.ambiguities
    assert result.needs_more_info is True


def test_missing_claim_amount(tmp_path):

    claim_file, root = make_claim(
        tmp_path,
        claimed_amount=None,
    )

    result = extract_claim(claim_file, root)

    assert "claimed_amount" in result.missing_fields
    assert result.needs_more_info is True


def test_missing_trip_purpose(tmp_path):

    claim_file, root = make_claim(
        tmp_path,
        trip_purpose=None,
    )

    result = extract_claim(claim_file, root)

    assert "trip_purpose" in result.missing_fields
    assert result.needs_more_info is True


def test_ambiguous_date_not_overwritten(tmp_path):

    claim_file, root = make_claim(
        tmp_path,
        receipts=[
            "Vendor: Test Restaurant\n"
            "Bill Number: INV-001\n"
            "Date: 10/11/26\n"
            "Category: meals\n"
            "Total: INR 100.00\n"
        ],
    )

    result = extract_claim(claim_file, root)
    bill = result.bills[0]

    assert bill.extraction.fields.bill_date.value is None
    assert "bill_date" in bill.missing_fields
    assert bill.ambiguities
    assert result.needs_more_info is True


def test_missing_receipt_amount(tmp_path):

    claim_file, root = make_claim(
        tmp_path,
        receipts=[
            "Vendor: Test Restaurant\n"
            "Bill Number: INV-001\n"
            "Date: 2026-10-07\n"
            "Category: meals\n"
        ],
    )

    result = extract_claim(claim_file, root)

    assert result.extracted_total is None
    assert "amount" in result.bills[0].missing_fields
    assert result.needs_more_info is True


def test_cab_category_fallback_requires_pickup_time(
    tmp_path,
):
    claim_file, root = make_claim(
        tmp_path,
        category="cabs",
        receipts=[
            "Vendor: Test Transport\n"
            "Bill Number: INV-001\n"
            "Date: 2026-10-07\n"
            "Total: INR 100.00\n"
        ],
    )

    result = extract_claim(claim_file, root)
    bill = result.bills[0]

    assert bill.effective_category == "cab"
    assert bill.category_source == "claim_form"
    assert "pickup_time" in bill.missing_fields
    assert result.needs_more_info is True


def test_unknown_bill_lookup(tmp_path):

    claim_file, _ = make_claim(tmp_path)
    claim = load_claim_context(claim_file)

    with pytest.raises(ValueError):
        get_bill_context(claim, "UNKNOWN-BILL")


def test_duplicate_bill_identifiers(tmp_path):

    claim_file, _ = make_claim(tmp_path)

    payload = json.loads(
        claim_file.read_text(encoding="utf-8")
    )

    payload["bills"].append(payload["bills"][0].copy())

    claim_file.write_text(
        json.dumps(payload),
        encoding="utf-8",
    )

    with pytest.raises(
        ValueError,
        match="Duplicate bill identifiers",
    ):
        load_claim_context(claim_file)


def test_invalid_claim_travel_window(tmp_path):

    claim_file, _ = make_claim(tmp_path)

    payload = json.loads(
        claim_file.read_text(encoding="utf-8")
    )

    payload["travel_end_date"] = "2026-10-01"

    claim_file.write_text(
        json.dumps(payload),
        encoding="utf-8",
    )

    with pytest.raises(
        ValueError,
        match="travel end date precedes",
    ):
        load_claim_context(claim_file)


def test_document_path_escape_rejected(tmp_path):

    claim_file, root = make_claim(tmp_path)

    payload = json.loads(
        claim_file.read_text(encoding="utf-8")
    )

    payload["bills"][0]["source_document"] = (
        "../outside.txt"
    )

    claim_file.write_text(
        json.dumps(payload),
        encoding="utf-8",
    )

    with pytest.raises(
        ValueError,
        match="Document path escapes",
    ):
        extract_claim(claim_file, root)


def test_claim_receipt_currency_mismatch(tmp_path):

    claim_file, root = make_claim(
        tmp_path,
        receipts=[
            "Vendor: Test Restaurant\n"
            "Bill Number: INV-001\n"
            "Date: 2026-10-07\n"
            "Category: meals\n"
            "Total: USD 100.00\n"
        ],
    )

    result = extract_claim(claim_file, root)

    assert result.extracted_total is None
    assert result.needs_more_info is True

    assert any(
        "conflicts with claim currency" in message
        for message in result.ambiguities
    )


def test_mixed_currency_multi_bill_claim(tmp_path):

    claim_file, root = make_claim(
        tmp_path,
        claimed_amount="200.00",
        receipts=[
            "Vendor: Restaurant A\n"
            "Bill Number: INV-001\n"
            "Date: 2026-10-07\n"
            "Category: meals\n"
            "Total: INR 100.00\n",

            "Vendor: Restaurant B\n"
            "Bill Number: INV-002\n"
            "Date: 2026-10-07\n"
            "Category: meals\n"
            "Total: USD 100.00\n",
        ],
    )

    result = extract_claim(claim_file, root)

    assert result.extracted_total is None
    assert result.needs_more_info is True

    assert any(
        "Multiple receipt currencies" in message
        for message in result.ambiguities
    )
