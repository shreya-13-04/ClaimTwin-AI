
"""Optional OCR interface for scanned documents."""

from pathlib import Path
from typing import Protocol


class OCRAdapter(Protocol):
    """Interface for replaceable OCR implementations."""

    def extract_page(
        self,
        file_path: Path,
        page_number: int,
    ) -> str:
        """Extract text from a scanned document page."""
        ...


class OCRUnavailableError(RuntimeError):
    """Raised when OCR is required but not configured."""


class DisabledOCRAdapter:
    """Default adapter when OCR is not installed."""

    def extract_page(
        self,
        file_path: Path,
        page_number: int,
    ) -> str:

        raise OCRUnavailableError(
            f"OCR is not configured for "
            f"{file_path.name}, page {page_number}"
        )
