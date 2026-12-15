
"""Hotel reimbursement rules."""

from decimal import Decimal


def evaluate_hotel(
    fields,
    trip_purpose,
    policy,
    approval_status=None,
):
    check_in = fields.check_in.value
    check_out = fields.check_out.value
    rate = fields.nightly_rate.value
    approval_ref = fields.prior_approval_ref.value

    if (
        check_in is None
        or check_out is None
        or rate is None
        or check_out <= check_in
    ):
        return (
            "needs_more_info",
            "HOTEL-03",
            "Valid stay dates and nightly rate are required.",
        )

    if not trip_purpose or not trip_purpose.strip():
        return (
            "needs_more_info",
            "GEN-03",
            "Business trip purpose is missing.",
        )

    cap = Decimal(str(
        policy.get_rule("HOTEL-01")
        .structured_conditions[
            "nightly_cap_without_approval_inr"
        ]
    ))

    if rate <= cap:
        return (
            "approve",
            "HOTEL-01",
            f"Nightly rate INR {rate} is within INR {cap}.",
        )

    status = (approval_status or "").strip().lower()

    if approval_ref and status == "none":
        return (
            "needs_more_info",
            "HOTEL-03",
            "Approval reference conflicts with declared approval status.",
        )

    if approval_ref:
        return (
            "approve",
            "HOTEL-02",
            f"Prior approval reference documented: {approval_ref}.",
        )

    if status == "none":
        return (
            "reject",
            "HOTEL-04",
            f"Nightly rate INR {rate} exceeds INR {cap} without prior approval.",
        )

    return (
        "needs_more_info",
        "HOTEL-03",
        "Prior approval reference is required.",
    )
