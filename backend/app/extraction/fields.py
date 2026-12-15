
"""Deterministic bill field extraction and evidence validation."""

import re
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation

from .schemas import (
    BillFields,
    ExtractedField,
    ExtractionResult,
    ParsedDocument,
)



FIELD_PATTERNS = {
    "vendor": [
        r"^[ \t]*(?:Vendor|Merchant Name|Merchant|Supplier|Shop)[ \t]*:[ \t]*(.+)$",
        r"^[ \t]*\*{3}[ \t]*(.+?)[ \t]*\*{3}[ \t]*$",
        r"^[ \t]*={3}[ \t]*(.+?)[ \t]*={3}[ \t]*$",
    ],
    "bill_number": [
        r"(?:^|\|)[ \t]*(?:Invoice Number|Invoice No\.?|Bill Number|Bill No\.?|Bill[ \t]*#|Document Number|Receipt No\.?|Receipt Number|Memo[ \t]*#)[ \t]*:[ \t]*([^|\r\n]+)",
    ],
    "bill_date": [
        r"(?:^|\|)[ \t]*(?:Invoice Date|Bill Date|Document Date|Receipt Date|Date)[ \t]*:[ \t]*([^|\r\n]+)",
    ],
    "category": [
        r"^[ \t]*(?:Service Category|Expense Category|Category)[ \t]*:[ \t]*(.+)$",
    ],
    "gstin": [
        r"^[ \t]*(?:Tax ID[ \t]*\(GSTIN\)|GST Registration|GSTIN|GST Number)[ \t]*:[ \t]*(.+)$",
    ],
    "amount": [
        r"^[ \t]*(?:Grand Total|Total Amount|Amount Paid|Total|Net Amount|Printed Total|Hand-noted Final Paid\??|Total Marked[ \t]*\([^)\r\n]+\))[ \t]*:[ \t]*(.+)$",
    ],
    "subtotal": [
        r"^[ \t]*(?:Subtotal|Sub Total|Sub-total)(?:[ \t]*\([^)\r\n]+\))?[ \t]*:[ \t]*(.+)$",
    ],
    "tax": [
        r"^[ \t]*(?:GST|Tax|GST Amount|Tax Amount|CGST[ \t]*\+[ \t]*SGST)(?:[ \t]*\([^)\r\n]+\))?[ \t]*:[ \t]*(.+)$",
    ],
    "currency": [
        r"^[ \t]*Currency[ \t]*:[ \t]*(.+)$",
    ],

    "purpose_ref": [
        r"^[ \t]*Purpose Ref[ \t]*:[ \t]*([^\r\n]+)$",
    ],
    "description": [
        r"^[ \t]*(?:Description|Item)[ \t]*:[ \t]*([^|\r\n]+)$",
    ],
    "service_charge": [
        r"^[ \t]*Service Charge(?:[ \t]*\([^)\r\n]+\))?[ \t]*:[ \t]*([^\r\n]+)$",
    ],
    "pickup_time": [
        r"^[ \t]*Pickup Time[ \t]*:[ \t]*([^\r\n]+)$",
    ],
    "route": [
        r"^[ \t]*Route[ \t]*:[ \t]*([^\r\n]+)$",
    ],
    "airport_travel": [
        r"^[ \t]*Airport Travel[ \t]*:[ \t]*([^\r\n]+)$",
    ],
    "check_in": [
        r"(?:^|\|)[ \t]*Check[- ]?In(?: Date)?[ \t]*:[ \t]*([^|\r\n]+)",
    ],
    "check_out": [
        r"(?:^|\|)[ \t]*Check[- ]?Out(?: Date)?[ \t]*:[ \t]*([^|\r\n]+)",
    ],
    "nights": [
        r"(?:^|\|)[ \t]*Nights[ \t]*:[ \t]*([^|\r\n]+)",
    ],
    "nightly_rate": [
        r"(?:^|\|)[ \t]*Nightly Rate[ \t]*:[ \t]*([^|\r\n]+)",
    ],
    "prior_approval_ref": [
        r"^[ \t]*Prior Approval Ref[ \t]*:[ \t]*([^\r\n]+)$",
    ],
    "pnr": [
        r"^[ \t]*(?:Ticket[ \t]*/[ \t]*PNR|PNR Number|PNR)[ \t]*:[ \t]*([^\r\n]+)$",
    ],
    "travel_date": [
        r"^[ \t]*Travel Date[ \t]*:[ \t]*([^\r\n]+)$",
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


def is_missing_value(value: str) -> bool:
    """Recognize explicit missing or unreadable evidence."""

    cleaned = normalize_text(value).lower()

    if cleaned in MISSING_VALUES:
        return True

    if cleaned.startswith("[") and cleaned.endswith("]"):
        inner = cleaned[1:-1].strip()

        return bool(
            re.search(
                r"\b(?:missing|illegible|unreadable|"
                r"not provided|not recorded|"
                r"not available|unknown)\b",
                inner,
            )
        )

    return False

def normalize_vendor(value: str) -> str:
    """Normalize vendor names for consistent comparisons."""

    return normalize_text(value).upper()




def normalize_date(value: str) -> date:
    """Normalize dates without guessing ambiguous numeric dates."""

    value = normalize_text(value)

    numeric_date = re.fullmatch(
        r"(\d{1,2})([/.-])(\d{1,2})\2(\d{2}|\d{4})",
        value,
    )

    if numeric_date:
        first = int(numeric_date.group(1))
        second = int(numeric_date.group(3))
        year_text = numeric_date.group(4)

        year = int(year_text)

        if len(year_text) == 2:
            year += 2000

        candidates = set()

        # Day-first interpretation.
        try:
            candidates.add(date(year, second, first))
        except ValueError:
            pass

        # Month-first interpretation.
        try:
            candidates.add(date(year, first, second))
        except ValueError:
            pass

        if len(candidates) > 1:
            raise ValueError(
                f"Ambiguous numeric date: {value}"
            )

        if len(candidates) == 1:
            return next(iter(candidates))

        raise ValueError(f"Invalid date: {value}")

    formats = (
        "%Y-%m-%d",
        "%Y/%m/%d",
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
    """Normalize monetary values without guessing malformed amounts."""

    value = normalize_text(value)

    value = re.sub(
        r"(?i)^(?:INR|RS|USD|EUR|GBP)\b\.?[ \t]*",
        "",
        value,
    )

    value = re.sub(
        r"(?i)[ \t]*(?:INR|RS|USD|EUR|GBP)\.?$",
        "",
        value,
    )

    value = value.strip()

    if value.startswith(("₹", "$", "€", "£")):
        value = value[1:].strip()

    plain_pattern = r"\d+(?:\.\d{1,2})?"

    western_pattern = (
        r"\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?"
    )

    indian_pattern = (
        r"\d{1,2}(?:,\d{2})*,\d{3}(?:\.\d{1,2})?"
    )

    if not any(
        re.fullmatch(pattern, value)
        for pattern in (
            plain_pattern,
            western_pattern,
            indian_pattern,
        )
    ):
        raise ValueError(
            f"Invalid monetary value: {value}"
        )

    try:
        amount = Decimal(value.replace(",", ""))
    except InvalidOperation as exc:
        raise ValueError(
            "Invalid monetary value"
        ) from exc

    if not amount.is_finite() or amount < 0:
        raise ValueError(
            "Amount must be finite and non-negative"
        )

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


def normalize_time(value: str) -> time:
    """Normalize supported receipt time formats."""

    value = normalize_text(value)

    formats = (
        "%H:%M",
        "%H:%M:%S",
        "%I:%M %p",
    )

    for fmt in formats:
        try:
            return datetime.strptime(
                value, fmt
            ).time()
        except ValueError:
            continue

    raise ValueError(
        f"Unsupported time: {value}"
    )


def normalize_boolean(value: str) -> bool:
    """Normalize explicit yes/no evidence."""

    value = normalize_text(value).lower()

    if value in {"yes", "true", "1"}:
        return True

    if value in {"no", "false", "0"}:
        return False

    raise ValueError(
        f"Unsupported boolean value: {value}"
    )


def normalize_positive_integer(value: str) -> int:
    """Normalize positive integer evidence."""

    value = normalize_text(value)

    if not re.fullmatch(r"\d+", value):
        raise ValueError(
            f"Invalid integer: {value}"
        )

    number = int(value)

    if number <= 0:
        raise ValueError(
            "Value must be greater than zero"
        )

    return number




def normalize_field(name: str, value: str):
    """Apply field-specific normalization."""

    value = normalize_text(value)

    if is_missing_value(value):
        raise ValueError("Field value is missing")

    if name == "vendor":
        return normalize_vendor(value)

    if name in {
        "bill_date",
        "check_in",
        "check_out",
        "travel_date",
    }:
        return normalize_date(value)

    if name in {
        "amount",
        "subtotal",
        "tax",
        "nightly_rate",
        "service_charge",
    }:
        return normalize_money(value)

    if name == "category":
        return normalize_category(value)

    if name == "currency":
        return normalize_currency(value)

    if name == "pickup_time":
        return normalize_time(value)

    if name == "airport_travel":
        return normalize_boolean(value)

    if name == "nights":
        return normalize_positive_integer(value)

    if name in {"gstin", "pnr"}:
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

                if is_missing_value(raw_value):
                    warnings.append(
                        f"Missing {name} evidence on page "
                        f"{page.page_number}: {raw_value}"
                    )
                    continue

                try:
                    value = normalize_field(name, raw_value)



                except ValueError as exc:
                    warnings.append(
                        f"Invalid {name} on page "
                        f"{page.page_number}: {raw_value}. "
                        f"Reason: {exc}"
                    )

                    if name in {
                        "amount",
                        "bill_date",
                        "subtotal",
                        "tax",
                        "pickup_time",
                        "airport_travel",
                        "check_in",
                        "check_out",
                        "travel_date",
                        "nights",
                        "nightly_rate",
                        "service_charge",
                    }:
                        ambiguities.append(
                            f"Unusable {name} evidence on page "
                            f"{page.page_number}: {raw_value}. "
                            f"Reason: {exc}"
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
    """Identify currency and detect conflicting evidence."""

    candidates = []

    if fields.currency.value is not None:
        candidates.append(fields.currency)

    for field in (
        fields.amount,
        fields.subtotal,
        fields.tax,
        fields.service_charge,
        fields.nightly_rate,
    ):

        if not field.source_text:
            continue

        text = field.source_text
        currencies = []

        if "₹" in text or re.search(
            r"\b(?:INR|RS)\b",
            text,
            re.IGNORECASE,
        ):
            currencies.append("INR")

        if re.search(
            r"\bUSD\b",
            text,
            re.IGNORECASE,
        ):
            currencies.append("USD")

        if "€" in text or re.search(
            r"\bEUR\b",
            text,
            re.IGNORECASE,
        ):
            currencies.append("EUR")

        if "£" in text or re.search(
            r"\bGBP\b",
            text,
            re.IGNORECASE,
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

    unique_values = {
        item.value for item in candidates
    }

    existing_conflict = any(
        message.startswith(
            "Conflicting values for currency"
        )
        for message in ambiguities
    )

    if len(unique_values) > 1 or existing_conflict:

        ambiguities.append(
            "Conflicting currencies detected: "
            + ", ".join(sorted(unique_values))
        )

        return ExtractedField()

    if candidates:
        return candidates[0]

    return ExtractedField()



def infer_category(
    document: ParsedDocument,
    ambiguities: list[str],
) -> ExtractedField[str]:
    """Infer category only from identifiable document evidence."""

    patterns = {
        "meals": [
            r"^[ \t]*(?:Description|Item)[ \t]*:[^\r\n]*\b(?:meals?|lunch|dinner|breakfast|food)\b[^\r\n]*",
        ],
        "cab": [
            r"^[ \t]*Airport Travel[ \t]*:[ \t]*(?:Yes|No)[ \t]*$",
            r"^[ \t]*Pickup Time[ \t]*:[ \t]*[^\r\n]+",
        ],
        "hotel": [
            r"^[ \t]*Check[- ]?in(?: Date)?[ \t]*:[ \t]*[^\r\n]+",
            r"^[ \t]*Check[- ]?out(?: Date)?[ \t]*:[ \t]*[^\r\n]+",
            r"^[ \t]*Room(?: Number| Rate| Tariff)[ \t]*:[ \t]*[^\r\n]+",
        ],
        "train": [
            r"^[ \t]*(?:Ticket[ \t]*/[ \t]*PNR|PNR|PNR Number)[ \t]*:[ \t]*[^\r\n]+",
            r"^[ \t]*Train(?: Number| No\.?)[ \t]*:[ \t]*[^\r\n]+",
        ],
    }

    candidates = []

    for page in document.pages:
        for category, category_patterns in patterns.items():
            for pattern in category_patterns:
                match = re.search(
                    pattern,
                    page.text,
                    flags=re.IGNORECASE | re.MULTILINE,
                )

                if match:
                    candidates.append(
                        ExtractedField[str](
                            value=category,
                            confidence=(
                                0.65 if page.method == "ocr"
                                else 0.75
                            ),
                            source_file=document.filename,
                            source_page=page.page_number,
                            source_text=match.group(0).strip(),
                            method=page.method,
                        )
                    )

    categories = {
        candidate.value for candidate in candidates
    }

    if len(categories) > 1:
        ambiguities.append(
            "Conflicting category evidence: "
            + ", ".join(sorted(categories))
        )
        return ExtractedField[str]()

    if candidates:
        return candidates[0]

    return ExtractedField[str]()


def validate_category_evidence(
    fields: BillFields,
    missing_fields: list[str],
    ambiguities: list[str],
) -> None:
    """Validate category-specific receipt evidence."""

    def require(name: str) -> None:
        field = getattr(fields, name)

        if field.value is None:
            if name not in missing_fields:
                missing_fields.append(name)

    category = fields.category.value

    if category == "cab":

        if fields.airport_travel.value is not True:
            require("pickup_time")

    elif category == "hotel":

        require("check_in")
        require("check_out")
        require("nightly_rate")

        check_in = fields.check_in.value
        check_out = fields.check_out.value
        nights = fields.nights.value

        if check_in is not None and check_out is not None:

            actual_nights = (check_out - check_in).days

            if actual_nights <= 0:
                ambiguities.append(
                    "Hotel check-out must be after check-in"
                )

            elif (
                nights is not None
                and nights != actual_nights
            ):
                ambiguities.append(
                    f"Hotel nights mismatch: "
                    f"document states {nights}, "
                    f"stay dates indicate {actual_nights}"
                )

    elif category == "train":

        require("pnr")
        require("travel_date")
        require("route")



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

    gstin = fields.gstin.value

    if tax is not None:
        if gstin is None:
            if "gstin" not in missing_fields:
                missing_fields.append("gstin")

    if gstin is not None:
        if not re.fullmatch(
            r"[0-9]{2}[A-Z]{5}[0-9]{4}"
            r"[A-Z][1-9A-Z]Z[0-9A-Z]",
            gstin,
        ):
            ambiguities.append(
                f"Invalid GSTIN format: {gstin}"
            )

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

    validate_category_evidence(
        fields,
        missing_fields,
        ambiguities,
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
    inferred_category = infer_category(
        document,
        ambiguities,
    )

    if fields.category.value is None:
        if not any(
            message.startswith("Conflicting values for category:")
            for message in ambiguities
        ):
            fields.category = inferred_category

    elif (
        inferred_category.value is not None
        and inferred_category.value != fields.category.value
    ):
        ambiguities.append(
            "Explicit category conflicts with document evidence"
        )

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
