
"""Tests for final extraction evidence validation."""

import pytest

from backend.app.extraction import extract_bill


BASE_RECEIPT = (
    "Vendor: Test Restaurant\n"
    "Bill Number: TEST-001\n"
    "Date: 2026-10-07\n"
    "Category: meals\n"
)


def extract_text(tmp_path, content):

    path = tmp_path / "receipt.txt"

    path.write_text(
        BASE_RECEIPT + content,
        encoding="utf-8",
    )

    return extract_bill(path)


def test_explicit_currency_conflict(tmp_path):

    result = extract_text(
        tmp_path,
        "Currency: INR\n"
        "Total: USD 100.00\n",
    )

    assert result.fields.currency.value is None

    assert any(
        "Conflicting currencies" in message
        for message in result.ambiguities
    )

    assert result.needs_more_info is True


def test_consistent_explicit_currency(tmp_path):

    result = extract_text(
        tmp_path,
        "Currency: INR\n"
        "Total: INR 100.00\n",
    )

    assert result.fields.currency.value == "INR"
    assert result.needs_more_info is False


def test_currency_conflict_between_amounts(tmp_path):

    result = extract_text(
        tmp_path,
        "Subtotal: USD 100.00\n"
        "Total: INR 100.00\n",
    )

    assert result.fields.currency.value is None
    assert result.needs_more_info is True


def test_invalid_gstin_format(tmp_path):

    result = extract_text(
        tmp_path,
        "GSTIN: INVALID123\n"
        "Subtotal: INR 100.00\n"
        "GST: INR 5.00\n"
        "Total: INR 105.00\n",
    )

    assert any(
        "Invalid GSTIN format" in message
        for message in result.ambiguities
    )

    assert result.needs_more_info is True


def test_valid_synthetic_gstin(tmp_path):

    result = extract_text(
        tmp_path,
        "GSTIN: 29SYNTH6435F1Z5\n"
        "Subtotal: INR 100.00\n"
        "GST: INR 5.00\n"
        "Total: INR 105.00\n",
    )

    assert result.needs_more_info is False


def test_zero_gst_requires_gstin(tmp_path):

    result = extract_text(
        tmp_path,
        "Subtotal: INR 100.00\n"
        "GST: INR 0.00\n"
        "Total: INR 100.00\n",
    )

    assert "gstin" in result.missing_fields
    assert result.needs_more_info is True


@pytest.mark.parametrize(
    "subtotal,expected",
    [
        ("100.00", False),
        ("120.00", True),
    ],
)
def test_line_item_subtotal(
    tmp_path,
    subtotal,
    expected,
):

    result = extract_text(
        tmp_path,
        "Item: Coffee | Qty: 2 | "
        "Unit Price: INR 50.00 | "
        "Amount: INR 100.00\n"
        f"Subtotal: INR {subtotal}\n"
        f"Total: INR {subtotal}\n",
    )

    assert len(result.fields.line_items) == 1

    assert result.needs_more_info is expected

    if expected:
        assert any(
            "Line item subtotal mismatch" in message
            for message in result.ambiguities
        )
