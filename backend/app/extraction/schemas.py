
"""Typed schemas for document extraction and evidence validation."""

from datetime import date, time
from decimal import Decimal
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, Field


T = TypeVar("T")

ExtractionMethod = Literal[
    "text",
    "pdf",
    "ocr",
    "not_found",
]

ExpenseCategory = Literal[
    "meals",
    "cab",
    "hotel",
    "train",
]


class DocumentPage(BaseModel):
    """Text extracted from one document page."""

    page_number: int = Field(ge=1)
    text: str
    method: ExtractionMethod


class ParsedDocument(BaseModel):
    """Raw document content with page-level provenance."""

    filename: str
    page_count: int = Field(ge=1)
    pages: list[DocumentPage]
    warnings: list[str] = Field(default_factory=list)

    @property
    def raw_text(self) -> str:
        return "\n\n".join(page.text for page in self.pages)


class ExtractedField(BaseModel, Generic[T]):
    """A typed field and its supporting evidence."""

    value: T | None = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)

    source_file: str | None = None
    source_page: int | None = Field(default=None, ge=1)
    source_text: str | None = None

    method: ExtractionMethod = "not_found"


class LineItem(BaseModel):
    """An item extracted from explicit receipt evidence."""

    description: str

    quantity: Decimal | None = Field(
        default=None,
        gt=0,
    )

    unit_price: Decimal | None = Field(
        default=None,
        ge=0,
    )

    amount: Decimal | None = Field(
        default=None,
        ge=0,
    )

    confidence: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
    )

    source_file: str | None = None

    source_page: int | None = Field(
        default=None,
        ge=1,
    )

    source_text: str | None = None

    method: ExtractionMethod = "not_found"


class BillFields(BaseModel):
    """Normalized fields extracted from a bill."""

    vendor: ExtractedField[str] = Field(
        default_factory=ExtractedField[str]
    )

    bill_number: ExtractedField[str] = Field(
        default_factory=ExtractedField[str]
    )

    bill_date: ExtractedField[date] = Field(
        default_factory=ExtractedField[date]
    )

    amount: ExtractedField[Decimal] = Field(
        default_factory=ExtractedField[Decimal]
    )

    category: ExtractedField[ExpenseCategory] = Field(
        default_factory=ExtractedField[ExpenseCategory]
    )

    gstin: ExtractedField[str] = Field(
        default_factory=ExtractedField[str]
    )

    currency: ExtractedField[str] = Field(
        default_factory=ExtractedField[str]
    )

    subtotal: ExtractedField[Decimal] = Field(
        default_factory=ExtractedField[Decimal]
    )

    tax: ExtractedField[Decimal] = Field(
        default_factory=ExtractedField[Decimal]
    )


    # General supporting evidence

    purpose_ref: ExtractedField[str] = Field(
        default_factory=ExtractedField[str]
    )

    description: ExtractedField[str] = Field(
        default_factory=ExtractedField[str]
    )

    service_charge: ExtractedField[Decimal] = Field(
        default_factory=ExtractedField[Decimal]
    )

    # Cab-specific evidence

    pickup_time: ExtractedField[time] = Field(
        default_factory=ExtractedField[time]
    )

    route: ExtractedField[str] = Field(
        default_factory=ExtractedField[str]
    )

    airport_travel: ExtractedField[bool] = Field(
        default_factory=ExtractedField[bool]
    )

    # Hotel-specific evidence

    check_in: ExtractedField[date] = Field(
        default_factory=ExtractedField[date]
    )

    check_out: ExtractedField[date] = Field(
        default_factory=ExtractedField[date]
    )

    nights: ExtractedField[int] = Field(
        default_factory=ExtractedField[int]
    )

    nightly_rate: ExtractedField[Decimal] = Field(
        default_factory=ExtractedField[Decimal]
    )

    prior_approval_ref: ExtractedField[str] = Field(
        default_factory=ExtractedField[str]
    )

    # Train-specific evidence

    pnr: ExtractedField[str] = Field(
        default_factory=ExtractedField[str]
    )

    travel_date: ExtractedField[date] = Field(
        default_factory=ExtractedField[date]
    )


    line_items: list[LineItem] = Field(default_factory=list)


class ExtractionResult(BaseModel):
    """Versioned extraction result for a claim bill."""

    claim_code: str | None = None
    bill_code: str | None = None

    document: ParsedDocument
    fields: BillFields

    missing_fields: list[str] = Field(default_factory=list)
    ambiguities: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    extraction_version: str = "extractor-v4"

    @property
    def needs_more_info(self) -> bool:
        return bool(self.missing_fields or self.ambiguities)
