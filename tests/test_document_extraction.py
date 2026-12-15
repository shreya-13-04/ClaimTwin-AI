
"""Tests for line items, PDF parsing and OCR fallback."""

from decimal import Decimal

import pymupdf
import pytest

from backend.app.extraction import extract_bill

from backend.app.extraction.parser import (
    DocumentParseError,
    parse_document,
)

from backend.app.extraction.ocr import (
    DisabledOCRAdapter,
)


BASE_RECEIPT = (
    "Vendor: Test Restaurant\n"
    "Bill Number: TEST-001\n"
    "Date: 2026-10-07\n"
    "Category: meals\n"
)


def make_text(tmp_path, content):

    path = tmp_path / "receipt.txt"

    path.write_text(
        content,
        encoding="utf-8",
    )

    return path


def make_pdf(tmp_path, pages):

    path = tmp_path / "receipt.pdf"

    with pymupdf.open() as document:

        for text in pages:

            page = document.new_page()

            if text:
                page.insert_text(
                    (50, 50),
                    text,
                    fontsize=10,
                )

        document.save(str(path))

    return path


class FakeOCRAdapter:
    """Test adapter that returns predetermined text."""

    def __init__(self, text):
        self.text = text
        self.calls = []

    def extract_page(
        self,
        file_path,
        page_number,
    ):

        self.calls.append(page_number)

        return self.text


def test_extract_explicit_line_items(tmp_path):

    path = make_text(
        tmp_path,
        BASE_RECEIPT
        + "Item: Sandwich | Qty: 2 | "
          "Unit Price: INR 150.00 | "
          "Amount: INR 300.00\n"
        + "Item: Coffee | Qty: 2 | "
          "Unit Price: INR 50.00 | "
          "Amount: INR 100.00\n"
        + "Total: INR 400.00\n",
    )

    result = extract_bill(path)

    items = result.fields.line_items

    assert len(items) == 2

    assert items[0].description == "Sandwich"
    assert items[0].quantity == Decimal("2")
    assert items[0].unit_price == Decimal("150.00")
    assert items[0].amount == Decimal("300.00")

    assert items[0].source_file == "receipt.txt"
    assert items[0].source_page == 1
    assert items[0].method == "text"
    assert items[0].source_text

    assert result.needs_more_info is False


def test_no_fabricated_line_items(tmp_path):

    path = make_text(
        tmp_path,
        BASE_RECEIPT
        + "Description: Business lunch\n"
        + "Total: INR 100.00\n",
    )

    result = extract_bill(path)

    assert result.fields.line_items == []
    assert result.needs_more_info is False


def test_line_item_amount_mismatch(tmp_path):

    path = make_text(
        tmp_path,
        BASE_RECEIPT
        + "Item: Coffee | Qty: 2 | "
          "Unit Price: INR 50.00 | "
          "Amount: INR 120.00\n"
        + "Total: INR 120.00\n",
    )

    result = extract_bill(path)

    assert len(result.fields.line_items) == 1

    assert any(
        "Line item amount mismatch" in message
        for message in result.ambiguities
    )

    assert result.needs_more_info is True


def test_invalid_line_item_quantity(tmp_path):

    path = make_text(
        tmp_path,
        BASE_RECEIPT
        + "Item: Coffee | Qty: zero | "
          "Unit Price: INR 50.00 | "
          "Amount: INR 100.00\n"
        + "Total: INR 100.00\n",
    )

    result = extract_bill(path)

    assert result.fields.line_items == []
    assert result.needs_more_info is True


def test_malformed_line_item(tmp_path):

    path = make_text(
        tmp_path,
        BASE_RECEIPT
        + "Item: Coffee | Qty: 2\n"
        + "Total: INR 100.00\n",
    )

    result = extract_bill(path)

    assert any(
        "Malformed item row" in message
        for message in result.ambiguities
    )

    assert result.needs_more_info is True


def test_pdf_page_provenance(tmp_path):

    path = make_pdf(
        tmp_path,
        [
            BASE_RECEIPT,
            "Total: INR 100.00\n",
        ],
    )

    result = extract_bill(path)

    assert result.document.page_count == 2

    assert result.fields.vendor.source_page == 1
    assert result.fields.amount.source_page == 2

    assert result.fields.amount.method == "pdf"

    assert result.fields.amount.value == Decimal(
        "100.00"
    )

    assert result.needs_more_info is False


def test_pdf_line_item_provenance(tmp_path):

    path = make_pdf(
        tmp_path,
        [
            BASE_RECEIPT,
            "Item: Coffee | Qty: 2 | "
            "Unit Price: INR 50.00 | "
            "Amount: INR 100.00\n"
            "Total: INR 100.00\n",
        ],
    )

    result = extract_bill(path)

    assert len(result.fields.line_items) == 1

    item = result.fields.line_items[0]

    assert item.source_page == 2
    assert item.method == "pdf"
    assert item.source_file == "receipt.pdf"


def test_blank_pdf_page_without_ocr(tmp_path):

    path = make_pdf(
        tmp_path,
        [
            BASE_RECEIPT
            + "Total: INR 100.00\n",
            "",
        ],
    )

    result = extract_bill(path)

    assert result.document.page_count == 2

    assert any(
        "Unreadable document page: 2" in message
        for message in result.ambiguities
    )

    assert result.needs_more_info is True


def test_ocr_fallback_on_empty_page(tmp_path):

    path = make_pdf(
        tmp_path,
        [
            BASE_RECEIPT,
            "",
        ],
    )

    adapter = FakeOCRAdapter(
        "Total: INR 100.00\n"
    )

    result = extract_bill(
        path,
        ocr_adapter=adapter,
    )

    assert adapter.calls == [2]

    assert result.fields.amount.value == Decimal(
        "100.00"
    )

    assert result.fields.amount.method == "ocr"
    assert result.fields.amount.source_page == 2

    assert result.needs_more_info is False


def test_ocr_not_called_for_readable_pdf(tmp_path):

    path = make_pdf(
        tmp_path,
        [
            BASE_RECEIPT
            + "Total: INR 100.00\n"
        ],
    )

    adapter = FakeOCRAdapter(
        "Unexpected OCR output"
    )

    result = extract_bill(
        path,
        ocr_adapter=adapter,
    )

    assert adapter.calls == []
    assert result.needs_more_info is False


def test_disabled_ocr_adapter(tmp_path):

    path = make_pdf(
        tmp_path,
        [""],
    )

    result = extract_bill(
        path,
        ocr_adapter=DisabledOCRAdapter(),
    )

    assert result.needs_more_info is True

    assert any(
        "OCR is not configured" in warning
        for warning in result.warnings
    )


def test_empty_ocr_result(tmp_path):

    path = make_pdf(
        tmp_path,
        [""],
    )

    result = extract_bill(
        path,
        ocr_adapter=FakeOCRAdapter(""),
    )

    assert result.needs_more_info is True

    assert any(
        "OCR returned no text" in warning
        for warning in result.warnings
    )


def test_malformed_pdf(tmp_path):

    path = tmp_path / "invalid.pdf"

    path.write_bytes(
        b"This is not a valid PDF document."
    )

    with pytest.raises(DocumentParseError):
        parse_document(path)


def test_empty_text_file(tmp_path):

    path = tmp_path / "empty.txt"
    path.write_bytes(b"")

    with pytest.raises(DocumentParseError):
        parse_document(path)


def test_unsupported_document_type(tmp_path):

    path = tmp_path / "receipt.csv"

    path.write_text(
        "vendor,amount",
        encoding="utf-8",
    )

    with pytest.raises(DocumentParseError):
        parse_document(path)


def test_invalid_utf8_document(tmp_path):

    path = tmp_path / "invalid.txt"

    path.write_bytes(b"\xff\xfe\xff")

    with pytest.raises(DocumentParseError):
        parse_document(path)


def test_missing_document(tmp_path):

    path = tmp_path / "missing.pdf"

    with pytest.raises(FileNotFoundError):
        parse_document(path)
