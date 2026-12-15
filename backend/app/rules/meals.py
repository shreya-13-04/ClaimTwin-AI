
"""Daily meal reimbursement rules."""

from decimal import Decimal

from sqlalchemy import select, func
from backend.app.models import Bill, Claim


def get_other_daily_meal_total(
    db,
    employee_id,
    bill_date,
    claim_id,
):
    statement = (
        select(func.coalesce(func.sum(Bill.amount), 0))
        .join(Claim, Bill.claim_id == Claim.claim_id)
        .where(
            Claim.employee_id == employee_id,
            Bill.bill_date == bill_date,
            func.lower(Bill.category).in_(["meal", "meals"]),
            Claim.status != "rejected",
            Claim.claim_id != claim_id,
        )
    )

    return Decimal(str(db.scalar(statement)))


def evaluate_meal(daily_total, policy):
    cap = Decimal(str(
        policy.get_rule("MEAL-01")
        .structured_conditions["daily_cap_inr"]
    ))

    if daily_total > cap:
        return (
            "reject",
            "MEAL-04",
            f"Daily meal total INR {daily_total} exceeds INR {cap}.",
        )

    return (
        "approve",
        "MEAL-04",
        f"Daily meal total INR {daily_total} is within INR {cap}.",
    )
