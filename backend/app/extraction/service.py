
"""High-level document extraction service."""

from pathlib import Path

from .fields import extract_fields
from .line_items import extract_line_items
from .ocr import OCRAdapter, OCRUnavailableError
from .parser import parse_document
from .schemas import DocumentPage, ExtractionResult


def extract_bill(
    file_path: str | Path,
    *,
    claim_code: str | None = None,
    bill_code: str | None = None,
    ocr_adapter: OCRAdapter | None = None,
) -> ExtractionResult:
    """Parse a bill and return validated structured evidence."""

    path = Path(file_path)

    document = parse_document(path)

    # Optional OCR fallback for unreadable pages.

    for index, page in enumerate(document.pages):

        if page.text.strip():
            continue

        if ocr_adapter is None:
            continue

        try:
            text = ocr_adapter.extract_page(
                path,
                page.page_number,
            )

        except OCRUnavailableError as exc:
            document.warnings.append(str(exc))
            continue

        if text.strip():

            document.pages[index] = DocumentPage(
                page_number=page.page_number,
                text=text,
                method="ocr",
            )

        else:

            document.warnings.append(
                f"OCR returned no text for "
                f"page {page.page_number}"
            )

    # Extract general and category-specific fields.

    result = extract_fields(
        document,
        claim_code=claim_code,
        bill_code=bill_code or path.stem,
    )

    # Extract explicitly itemized receipt rows.

    items, item_ambiguities = extract_line_items(
        document
    )

    result.fields.line_items = items

    result.ambiguities.extend(
        item_ambiguities
    )

    # Flag any remaining unreadable pages.

    for page in document.pages:

        if not page.text.strip():

            result.ambiguities.append(
                f"Unreadable document page: "
                f"{page.page_number}"
            )

    return result
