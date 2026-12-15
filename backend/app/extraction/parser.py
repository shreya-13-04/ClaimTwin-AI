
"""Read TXT and PDF bill documents with page-level provenance."""

from pathlib import Path

import pymupdf

from .schemas import DocumentPage, ParsedDocument


SUPPORTED_EXTENSIONS = {".txt", ".pdf"}
MAX_FILE_SIZE = 20 * 1024 * 1024


class DocumentParseError(ValueError):
    """Raised when a document cannot be parsed safely."""


def _validate_file(file_path: Path) -> None:
    """Validate document existence, type and size."""

    if not file_path.is_file():
        raise FileNotFoundError(
            f"Document not found: {file_path}"
        )

    if file_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        raise DocumentParseError(
            f"Unsupported document type: {file_path.suffix}"
        )

    size = file_path.stat().st_size

    if size == 0:
        raise DocumentParseError("Document is empty.")

    if size > MAX_FILE_SIZE:
        raise DocumentParseError(
            "Document exceeds the 20 MB size limit."
        )


def _parse_txt(file_path: Path) -> ParsedDocument:
    """Read a UTF-8 text document."""

    try:
        text = file_path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise DocumentParseError(
            "TXT document is not valid UTF-8."
        ) from exc

    warnings = []

    if not text.strip():
        warnings.append("Document contains no usable text.")

    return ParsedDocument(
        filename=file_path.name,
        page_count=1,
        pages=[
            DocumentPage(
                page_number=1,
                text=text,
                method="text",
            )
        ],
        warnings=warnings,
    )


def _parse_pdf(file_path: Path) -> ParsedDocument:
    """Extract text from each PDF page."""

    pages: list[DocumentPage] = []
    warnings: list[str] = []

    try:
        with pymupdf.open(str(file_path)) as document:

            if document.needs_pass:
                raise DocumentParseError(
                    "Password-protected PDF is unsupported."
                )

            if document.page_count == 0:
                raise DocumentParseError(
                    "PDF contains no pages."
                )

            for index, page in enumerate(document, start=1):

                text = page.get_text("text")

                if not text.strip():
                    warnings.append(
                        f"Page {index} has no usable text; "
                        "OCR may be required."
                    )

                pages.append(
                    DocumentPage(
                        page_number=index,
                        text=text,
                        method="pdf",
                    )
                )

    except DocumentParseError:
        raise

    except (RuntimeError, ValueError, OSError) as exc:
        raise DocumentParseError(
            f"Unable to parse PDF: {file_path.name}"
        ) from exc

    return ParsedDocument(
        filename=file_path.name,
        page_count=len(pages),
        pages=pages,
        warnings=warnings,
    )


def parse_document(
    file_path: str | Path,
) -> ParsedDocument:
    """Parse a supported bill document."""

    path = Path(file_path)

    _validate_file(path)

    extension = path.suffix.lower()

    if extension == ".txt":
        return _parse_txt(path)

    if extension == ".pdf":
        return _parse_pdf(path)

    raise DocumentParseError(
        f"Unsupported document type: {extension}"
    )
