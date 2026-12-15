
"""Deterministic bill field extraction and evidence validation."""

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from .schemas import (
    BillFields,
    ExtractedField,
    ExtractionResult,
    ParsedDocument,
)


FIELD_PATTERNS = {
    "vendor": [
        r"^\s*(?:Vendor|Merchant Name|Merchant|Supplier)\s*:\s*(.+)$",
        r"^\s*\*{3}\s*(.+?)\s*\*{3}\s*$",
    ],
    "bill_number": [
        r"(?:Invoice Number|Invoice No\.?|Bill Number|Bill No\.?|Bill\s*#|Document Number)\s*:\s*([^|\r\n]+)",
    ],
    "bill_date": [
        r"(?:Invoice Date|Bill Date|Document Date|\bDate)\s*:\s*([^|\r\n]+)",
    ],
    "category": [
        r"^\s*(?:Service Category|Expense Category|Category)\s*:\s*(.+)$",
    ],
    "gstin": [
        r"^\s*(?:Tax ID\s*\(GSTIN\)|GST Registration|GSTIN|GST Number)\s*:\s*(.+)$",
    ],
    "amount": [
        r"^\s*(?:Grand Total|Total Amount|Amount Paid|Total|Net Amount)\s*:\s*(.+)$",
    ],
    "subtotal": [
        r"^\s*(?:Subtotal|Sub Total|Sub-total)\s*:\s*(.+)$",
    ],
    "tax": [
        r"^\s*(?:GST|Tax|GST Amount|Tax Amount)\s*:\s*(.+)$",
    ],
    "currency": [
        r"^\s*Currency\s*:\s*(.+)$",
    ],
}


MISSING_VALUES = {
    "",
    "-",
    "--",
    "n/a",
    "na",
    "none",
    "null",
    "missing",
    "unknown",
    "not available",
    "not provided",
    "unreadable",
}


REQUIRED_FIELDS = (
    "vendor",
    "bill_number",
    "bill_date",
    "amount",
    "category",
)


CATEGORY_ALIASES = {
    "meal": "meals",
    "meals": "meals",
    "food": "meals",
    "restaurant": "meals",
    "cab": "cab",
    "taxi": "cab",
    "cabs": "cab",
    "hotel": "hotel",
    "hotels": "hotel",
    "accommodation": "hotel",
    "train": "train",
    "trains": "train",
    "rail": "train",
    "railway": "train",
}


def normalize_text(value: str) -> str:
    """Remove unnecessary whitespace."""

    return " ".join(value.strip().split())


def normalize_vendor(value: str) -> str:
    """Normalize vendor names for consistent comparisons."""

    return normalize_text(value).upper()


def normalize_date(value: str) -> date:
    """Convert supported date formats to a Python date."""

    value = normalize_text(value)

    formats = (
        "%Y-%m-%d",
        "%Y/%m/%d",
        "%d-%m-%Y",
        "%d/%m/%Y",
        "%d.%m.%Y",
        "%d %b %Y",
        "%d %B %Y",
        "%d-%b-%Y",
        "%d-%B-%Y",
    )

    for fmt in formats:
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue

    raise ValueError(f"Unsupported date: {value}")


def normalize_money(value: str) -> Decimal:
    """Convert formatted monetary values into Decimal."""

    value = normalize_text(value)

    value = re.sub(
        r"(?i)\b(?:INR|RS\.?|USD|EUR|GBP)\b",
        "",
        value,
    )

    value = (
        value.replace("₹", "")
        .replace("$", "")
        .replace("€", "")
        .replace("£", "")
        .replace(",", "")
        .replace(" ", "")
        .strip()
    )

    if not re.fullmatch(r"-?\d+(?:\.\d+)?", value):
        raise ValueError(f"Invalid monetary value: {value}")

    try:
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("Invalid monetary value") from exc

    if not amount.is_finite() or amount < 0:
        raise ValueError("Amount must be finite and non-negative")

    return amount


def normalize_category(value: str) -> str:
    """Normalize known expense category names."""

    value = normalize_text(value).lower()

    if value not in CATEGORY_ALIASES:
        raise ValueError(f"Unsupported category: {value}")

    return CATEGORY_ALIASES[value]


def normalize_currency(value: str) -> str:
    """Normalize explicitly identified currencies."""

    value = normalize_text(value).upper()

    aliases = {
        "₹": "INR",
        "RS": "INR",
        "RS.": "INR",
        "INR": "INR",
        "USD": "USD",
        "EUR": "EUR",
        "GBP": "GBP",
    }

    if value not in aliases:
        raise ValueError(f"Unsupported currency: {value}")

    return aliases[value]


def normalize_field(name: str, value: str):
    """Apply the appropriate normalization function."""

    value = normalize_text(value)

    if value.lower() in MISSING_VALUES:
        raise ValueError("Field value is missing")

    if name == "vendor":
        return normalize_vendor(value)

    if name == "bill_date":
        return normalize_date(value)

    if name in {"amount", "subtotal", "tax"}:
        return normalize_money(value)

    if name == "category":
        return normalize_category(value)

    if name == "currency":
        return normalize_currency(value)

    if name == "gstin":
        return value.upper()

    return value


def extract_field(
    document: ParsedDocument,
    name: str,
    ambiguities: list[str],
    warnings: list[str],
) -> ExtractedField:
    """Extract one field while preserving its source evidence."""

    candidates = []

    for page in document.pages:

        for pattern in FIELD_PATTERNS[name]:

            for match in re.finditer(
                pattern,
                page.text,
                flags=re.IGNORECASE | re.MULTILINE,
            ):

                raw_value = match.group(1).strip()

                if raw_value.lower() in MISSING_VALUES:
                    continue

                try:
                    value = normalize_field(name, raw_value)

                except ValueError:
                    warnings.append(
                        f"Invalid {name} on page "
                        f"{page.page_number}: {raw_value}"
                    )
                    continue

                candidates.append(
                    ExtractedField(
                        value=value,
                        confidence=(
                            0.80 if page.method == "ocr"
                            else 0.95
                        ),
                        source_file=document.filename,
                        source_page=page.page_number,
                        source_text=match.group(0).strip(),
                        method=page.method,
                    )
                )

    if not candidates:
        return ExtractedField()

    unique_values = {item.value for item in candidates}

    if len(unique_values) > 1:
        ambiguities.append(
            f"Conflicting values for {name}: "
            + ", ".join(
                sorted(str(value) for value in unique_values)
            )
        )

        return ExtractedField()

    return candidates[0]


def extract_currency(
    document: ParsedDocument,
    fields: BillFields,
    ambiguities: list[str],
) -> ExtractedField:
    """Identify currency from monetary evidence."""

    if fields.currency.value is not None:
        return fields.currency

    candidates = []

    for field in (
        fields.amount,
        fields.subtotal,
        fields.tax,
    ):

        if not field.source_text:
            continue

        text = field.source_text

        currencies = []

        if "₹" in text or re.search(
            r"\b(?:INR|RS\.?)\b", text, re.IGNORECASE
        ):
            currencies.append("INR")

        if re.search(r"\bUSD\b", text, re.IGNORECASE):
            currencies.append("USD")

        if "€" in text or re.search(
            r"\bEUR\b", text, re.IGNORECASE
        ):
            currencies.append("EUR")

        if "£" in text or re.search(
            r"\bGBP\b", text, re.IGNORECASE
        ):
            currencies.append("GBP")

        for currency in currencies:
            candidates.append(
                ExtractedField(
                    value=currency,
                    confidence=field.confidence,
                    source_file=field.source_file,
                    source_page=field.source_page,
                    source_text=text,
                    method=field.method,
                )
            )

    unique_values = {item.value for item in candidates}

    if len(unique_values) > 1:
        ambiguities.append("Conflicting currencies detected")
        return ExtractedField()

    if candidates:
        return candidates[0]

    return ExtractedField()


def validate_evidence(
    fields: BillFields,
    ambiguities: list[str],
) -> list[str]:
    """Identify missing mandatory fields and inconsistent totals."""

    missing_fields = []

    for name in REQUIRED_FIELDS:
        field = getattr(fields, name)

        if field.value is None:
            missing_fields.append(name)

    subtotal = fields.subtotal.value
    tax = fields.tax.value
    total = fields.amount.value

    if (
        subtotal is not None
        and tax is not None
        and total is not None
    ):

        expected_total = subtotal + tax

        if abs(expected_total - total) > Decimal("0.01"):
            ambiguities.append(
                f"Total mismatch: subtotal {subtotal} "
                f"+ tax {tax} = {expected_total}, "
                f"but document total is {total}"
            )

    return missing_fields


def extract_fields(
    document: ParsedDocument,
    claim_code: str | None = None,
    bill_code: str | None = None,
) -> ExtractionResult:
    """Convert parsed document text into structured evidence."""

    ambiguities: list[str] = []
    warnings = list(document.warnings)

    extracted = {}

    for name in FIELD_PATTERNS:

        extracted[name] = extract_field(
            document,
            name,
            ambiguities,
            warnings,
        ).model_dump()

    fields = BillFields.model_validate(extracted)

    currency = extract_currency(
        document,
        fields,
        ambiguities,
    )

    fields.currency = ExtractedField[str].model_validate(
        currency.model_dump()
    )

    missing_fields = validate_evidence(
        fields,
        ambiguities,
    )

    return ExtractionResult(
        claim_code=claim_code,
        bill_code=bill_code,
        document=document,
        fields=fields,
        missing_fields=missing_fields,
        ambiguities=ambiguities,
        warnings=warnings,
    )
