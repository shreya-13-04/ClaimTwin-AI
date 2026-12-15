
"""Deterministic extraction of explicitly itemized receipts."""

import re
from decimal import Decimal

from .fields import normalize_money, normalize_text
from .schemas import LineItem, ParsedDocument


ITEM_PATTERN = re.compile(
    r"^[ \t]*Item[ \t]*:[ \t]*"
    r"(?P<description>[^|\r\n]+)"
    r"\|[ \t]*(?:Qty|Quantity)[ \t]*:[ \t]*"
    r"(?P<quantity>[^|\r\n]+)"
    r"\|[ \t]*Unit Price[ \t]*:[ \t]*"
    r"(?P<unit_price>[^|\r\n]+)"
    r"\|[ \t]*Amount[ \t]*:[ \t]*"
    r"(?P<amount>[^|\r\n]+)[ \t]*$",
    re.IGNORECASE,
)


def normalize_quantity(value: str) -> Decimal:
    """Parse a positive decimal quantity."""

    value = normalize_text(value)

    if not re.fullmatch(
        r"\d+(?:\.\d+)?",
        value,
    ):
        raise ValueError(
            f"Invalid item quantity: {value}"
        )

    quantity = Decimal(value)

    if quantity <= 0:
        raise ValueError(
            "Item quantity must be positive"
        )

    return quantity


def extract_line_items(
    document: ParsedDocument,
) -> tuple[list[LineItem], list[str]]:
    """Extract explicit item rows with page provenance."""

    items = []
    ambiguities = []

    for page in document.pages:

        for line in page.text.splitlines():

            match = ITEM_PATTERN.fullmatch(line)

            if match is None:

                # Ordinary descriptions are not itemized rows.
                if (
                    line.strip().lower().startswith("item:")
                    and "|" in line
                ):
                    ambiguities.append(
                        f"Malformed item row on page "
                        f"{page.page_number}: {line}"
                    )

                continue

            try:

                description = normalize_text(
                    match.group("description")
                )

                if not description:
                    raise ValueError(
                        "Missing item description"
                    )

                quantity = normalize_quantity(
                    match.group("quantity")
                )

                unit_price = normalize_money(
                    match.group("unit_price")
                )

                amount = normalize_money(
                    match.group("amount")
                )

            except ValueError as exc:

                ambiguities.append(
                    f"Invalid item evidence on page "
                    f"{page.page_number}: {line}. "
                    f"Reason: {exc}"
                )

                continue

            expected_amount = quantity * unit_price

            if abs(
                expected_amount - amount
            ) > Decimal("0.01"):

                ambiguities.append(
                    f"Line item amount mismatch on page "
                    f"{page.page_number}: {description}. "
                    f"Expected {expected_amount}, "
                    f"document states {amount}"
                )

            items.append(
                LineItem(
                    description=description,
                    quantity=quantity,
                    unit_price=unit_price,
                    amount=amount,
                    confidence=(
                        0.80
                        if page.method == "ocr"
                        else 0.95
                    ),
                    source_file=document.filename,
                    source_page=page.page_number,
                    source_text=line,
                    method=page.method,
                )
            )

    return items, ambiguities
