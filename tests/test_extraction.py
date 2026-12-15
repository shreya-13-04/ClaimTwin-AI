
"""Tests for deterministic document extraction."""

from datetime import date
from decimal import Decimal

import pytest

from backend.app.extraction import extract_bill
from backend.app.extraction.fields import (
    normalize_date,
    normalize_money,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-10-07", date(2026, 10, 7)),
        ("13/10/26", date(2026, 10, 13)),
        ("10/13/26", date(2026, 10, 13)),
        ("12/12/26", date(2026, 12, 12)),
        ("07 Oct 2026", date(2026, 10, 7)),
    ],
)
def test_normalize_valid_dates(raw, expected):
    assert normalize_date(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "10/11/26",
        "10/11/2026",
        "31/02/26",
        "1?/10/26",
    ],
)
def test_reject_ambiguous_or_invalid_dates(raw):
    with pytest.raises(ValueError):
        normalize_date(raw)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("₹319.86", Decimal("319.86")),
        ("INR 1,200.50", Decimal("1200.50")),
        ("Rs. 540.00", Decimal("540.00")),
        ("₹1,25,000.00", Decimal("125000.00")),
        ("1,234,567.89", Decimal("1234567.89")),
        ("500 INR", Decimal("500")),
        ("0.00", Decimal("0.00")),
    ],
)
def test_normalize_valid_money(raw, expected):
    assert normalize_money(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "540 or 640",
        "12,34",
        "-100",
        "NaN",
        "Infinity",
        "100.999",
    ],
)
def test_reject_invalid_money(raw):
    with pytest.raises(ValueError):
        normalize_money(raw)


def write_receipt(tmp_path, content):
    path = tmp_path / "receipt.txt"
    path.write_text(content, encoding="utf-8")
    return path


def test_complete_text_receipt(tmp_path):
    path = write_receipt(
        tmp_path,
        """*** Metro Food Services ***
Bill #: TEST-001 | Date: 2026-10-07
GSTIN: 29SYNTH6435F1Z5
Service Category: MEALS
Subtotal: INR 100.00
GST: INR 5.00
Total: INR 105.00
""",
    )

    result = extract_bill(
        path,
        claim_code="TEST-CLAIM",
        bill_code="TEST-BILL",
    )

    assert result.claim_code == "TEST-CLAIM"
    assert result.bill_code == "TEST-BILL"
    assert result.fields.vendor.value == "METRO FOOD SERVICES"
    assert result.fields.amount.value == Decimal("105.00")
    assert result.fields.bill_date.value == date(2026, 10, 7)
    assert result.fields.category.value == "meals"
    assert result.fields.currency.value == "INR"
    assert result.fields.amount.source_page == 1
    assert result.fields.amount.source_file == "receipt.txt"
    assert result.fields.amount.method == "text"
    assert result.fields.amount.source_text
    assert result.extraction_version == "extractor-v2"
    assert not result.needs_more_info


def test_missing_vendor(tmp_path):
    path = write_receipt(
        tmp_path,
        """Vendor: [MISSING]
Bill Number: TEST-002
Date: 2026-10-07
Category: MEALS
Total: INR 100.00
""",
    )

    result = extract_bill(path)

    assert result.fields.vendor.value is None
    assert "vendor" in result.missing_fields
    assert result.needs_more_info


def test_conflicting_totals(tmp_path):
    path = write_receipt(
        tmp_path,
        """Vendor: Test Restaurant
Bill Number: TEST-003
Date: 2026-10-07
Category: MEALS
Printed Total: INR 504.00
Hand-noted Final Paid?: INR 552.00
""",
    )

    result = extract_bill(path)

    assert result.fields.amount.value is None
    assert "amount" in result.missing_fields
    assert any(
        "Conflicting values for amount" in message
        for message in result.ambiguities
    )
    assert result.needs_more_info


def test_inconsistent_tax_total(tmp_path):
    path = write_receipt(
        tmp_path,
        """Vendor: Test Restaurant
Bill Number: TEST-004
Date: 2026-10-07
Category: MEALS
GSTIN: 29SYNTH6435F1Z5
Subtotal: INR 500.00
GST: INR 25.00
Total: INR 500.00
""",
    )

    result = extract_bill(path)

    assert any(
        "Total mismatch" in message
        for message in result.ambiguities
    )
    assert result.needs_more_info


def test_missing_gstin_when_tax_is_charged(tmp_path):
    path = write_receipt(
        tmp_path,
        """Vendor: Test Restaurant
Bill Number: TEST-005
Date: 2026-10-07
Category: MEALS
Subtotal: INR 100.00
GST: INR 5.00
Total: INR 105.00
""",
    )

    result = extract_bill(path)

    assert "gstin" in result.missing_fields
    assert result.needs_more_info


def test_ambiguous_receipt_date(tmp_path):
    path = write_receipt(
        tmp_path,
        """Vendor: Test Restaurant
Bill Number: TEST-006
Date: 10/11/26
Category: MEALS
Total: INR 100.00
""",
    )

    result = extract_bill(path)

    assert result.fields.bill_date.value is None
    assert "bill_date" in result.missing_fields
    assert any(
        "Ambiguous numeric date" in message
        for message in result.ambiguities
    )
    assert result.needs_more_info


def test_cab_false_airport_value_preserved(tmp_path):
    path = write_receipt(
        tmp_path,
        """Vendor: Test Cabs
Bill Number: TEST-007
Date: 2026-10-07
Category: CABS
Pickup Time: 14:30
Airport Travel: No
Route: Office to Client
Total: INR 300.00
""",
    )

    result = extract_bill(path)

    assert result.fields.category.value == "cab"
    assert result.fields.airport_travel.value is False
    assert result.fields.pickup_time.value is not None
    assert not result.needs_more_info


def test_cab_missing_pickup_time(tmp_path):
    path = write_receipt(
        tmp_path,
        """Vendor: Test Cabs
Bill Number: TEST-008
Date: 2026-10-07
Category: CABS
Airport Travel: No
Total: INR 300.00
""",
    )

    result = extract_bill(path)

    assert "pickup_time" in result.missing_fields
    assert result.needs_more_info


def test_airport_cab_without_pickup_time(tmp_path):
    path = write_receipt(
        tmp_path,
        """Vendor: Test Cabs
Bill Number: TEST-009
Date: 2026-10-07
Category: CABS
Airport Travel: Yes
Total: INR 300.00
""",
    )

    result = extract_bill(path)

    assert result.fields.airport_travel.value is True
    assert "pickup_time" not in result.missing_fields
    assert not result.needs_more_info


def test_hotel_nights_mismatch(tmp_path):
    path = write_receipt(
        tmp_path,
        """Vendor: Test Hotel
Bill Number: TEST-010
Date: 2026-10-07
Category: HOTELS
Check-in: 2026-10-05
Check-out: 2026-10-07
Nights: 3
Nightly Rate: INR 2000.00
Total: INR 6000.00
""",
    )

    result = extract_bill(path)

    assert any(
        "Hotel nights mismatch" in message
        for message in result.ambiguities
    )
    assert result.needs_more_info


def test_train_missing_pnr(tmp_path):
    path = write_receipt(
        tmp_path,
        """Vendor: Test Railways
Bill Number: TEST-011
Date: 2026-10-07
Category: TRAINS
Travel Date: 2026-10-10
Route: BLR to HYD
Total: INR 900.00
""",
    )

    result = extract_bill(path)

    assert "pnr" in result.missing_fields
    assert result.needs_more_info
