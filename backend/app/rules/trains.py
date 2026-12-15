
"""Train reimbursement rules."""

import re


def is_personal_trip(purpose):
    return bool(re.search(
        r"\b(personal|vacation|holiday|non-business)\b",
        purpose or "",
        flags=re.IGNORECASE,
    ))


def evaluate_train(fields, context, policy):
    purpose = context.trip_purpose
    travel_date = fields.travel_date.value

    if (
        not purpose
        or not purpose.strip()
        or not fields.pnr.value
        or not fields.route.value
        or travel_date is None
        or fields.amount.value is None
    ):
        return (
            "needs_more_info",
            "TRAIN-03",
            "Required train ticket details or trip purpose are missing.",
        )

    if is_personal_trip(purpose):
        return (
            "reject",
            "TRAIN-02",
            "Declared trip purpose indicates personal travel.",
        )

    if not (
        context.travel_start_date
        <= travel_date
        <= context.travel_end_date
    ):
        return (
            "reject",
            "TRAIN-02",
            "Ticket travel date is outside the declared trip window.",
        )

    return (
        "approve",
        "TRAIN-01",
        "Train ticket matches the declared business trip window.",
    )
