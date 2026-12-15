
"""Cab reimbursement rules."""


def evaluate_cab(fields, trip_purpose, policy):
    if not trip_purpose or not trip_purpose.strip():
        return (
            "needs_more_info",
            "CAB-03",
            "Business travel purpose is missing.",
        )

    conditions = policy.get_rule(
        "CAB-01"
    ).structured_conditions

    airport = fields.airport_travel.value
    pickup = fields.pickup_time.value

    if airport is True and conditions["allow_airport_travel"]:
        return (
            "approve",
            "CAB-01",
            "Airport-related travel is documented.",
        )

    if pickup is None:
        return (
            "needs_more_info",
            "CAB-03",
            "Pickup time is missing and airport travel is not established.",
        )

    if (
        pickup.hour >= conditions["eligible_after_hour"]
        or pickup.hour < conditions["eligible_before_hour"]
    ):
        return (
            "approve",
            "CAB-01",
            f"Pickup time {pickup} falls within eligible night hours.",
        )

    return (
        "reject",
        "CAB-04",
        f"Daytime pickup at {pickup} without airport justification.",
    )
