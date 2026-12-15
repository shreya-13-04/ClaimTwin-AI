
"""Exact and conflicting bill fingerprint detection."""

from sqlalchemy import select, and_, or_, func

from backend.app.models import Bill, Claim


def detect_duplicate(db, item):
    fields = item.extraction.fields

    vendor = fields.vendor.value
    number = fields.bill_number.value
    bill_date = fields.bill_date.value
    amount = fields.amount.value

    if any(
        value is None
        for value in (vendor, number, bill_date, amount)
    ):
        return None

    vendor = " ".join(vendor.lower().split())
    bill_uuid = item.bill_context.bill_uuid
    current_bill = db.get(Bill, bill_uuid)

    def earlier_candidates(statement):
        statement = statement.join(
            Claim, Bill.claim_id == Claim.claim_id
        )

        if current_bill is not None:
            statement = statement.where(
                Claim.submitted_at <=
                current_bill.claim.submitted_at
            )

        return statement

    exact = db.scalars(
        select(Bill).where(
            Bill.bill_id != bill_uuid,
            Bill.vendor_normalized == vendor,
            Bill.bill_number == number,
            Bill.bill_date == bill_date,
            Bill.amount == amount,
        )
    ).first()

    if exact is not None:
        return (
            "reject",
            "GEN-01",
            f"Exact duplicate of existing bill {exact.bill_id}.",
        )

    conflicting = db.scalars(
        earlier_candidates(select(Bill)).where(
            Bill.bill_id != bill_uuid,
            or_(
                and_(
                    Bill.bill_number == number,
                    Bill.vendor_normalized != vendor,
                ),
                and_(
                    Bill.vendor_normalized == vendor,
                    Bill.bill_date == bill_date,
                    Bill.bill_number == number,
                    Bill.amount != amount,
                ),
            ),
        )
    ).first()

    if conflicting is not None:
        return (
            "needs_more_info",
            "GEN-01",
            f"Conflicting fingerprint with bill {conflicting.bill_id}.",
        )

    pnr = fields.pnr.value

    if pnr:
        stored_pnr = Bill.raw_extraction[
            "latest_extraction"
        ][
            "extraction"
        ][
            "fields"
        ][
            "pnr"
        ][
            "value"
        ].astext

        match = db.scalars(
            earlier_candidates(select(Bill)).where(
                Bill.bill_id != bill_uuid,
                func.upper(stored_pnr) == pnr.upper(),
            )
        ).first()

        if match is not None:
            return (
                "needs_more_info",
                "GEN-01",
                f"Repeated train PNR associated with bill {match.bill_id}.",
            )

    return None
