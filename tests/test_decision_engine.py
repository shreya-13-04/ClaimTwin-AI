
"""Deterministic policy boundary tests."""

from datetime import date, time
from decimal import Decimal
from types import SimpleNamespace

import pytest

from backend.app.rules.registry import load_policy
from backend.app.rules.meals import evaluate_meal
from backend.app.rules.cabs import evaluate_cab
from backend.app.rules.hotels import evaluate_hotel
from backend.app.rules.trains import evaluate_train


def fields(**values):
    return SimpleNamespace(**{
        key: SimpleNamespace(value=value)
        for key, value in values.items()
    })


@pytest.mark.parametrize(
    ("amount", "expected"),
    [
        ("799.99", "approve"),
        ("800.00", "approve"),
        ("800.01", "reject"),
        ("1200.00", "reject"),
    ],
)
def test_meal_limit(amount, expected):
    assert evaluate_meal(
        Decimal(amount),
        load_policy(),
    )[0] == expected


@pytest.mark.parametrize(
    ("pickup", "airport", "expected"),
    [
        (time(20, 59), False, "reject"),
        (time(21, 0), False, "approve"),
        (time(4, 59), False, "approve"),
        (time(5, 0), False, "reject"),
        (time(12, 0), True, "approve"),
        (None, True, "approve"),
        (None, False, "needs_more_info"),
    ],
)
def test_cab_boundaries(pickup, airport, expected):
    evidence = fields(
        pickup_time=pickup,
        airport_travel=airport,
    )

    assert evaluate_cab(
        evidence,
        "Client meeting",
        load_policy(),
    )[0] == expected


def test_cab_missing_purpose():
    evidence = fields(
        pickup_time=time(22, 0),
        airport_travel=False,
    )

    assert evaluate_cab(
        evidence,
        None,
        load_policy(),
    )[0] == "needs_more_info"


@pytest.mark.parametrize(
    ("rate", "ref", "status", "expected"),
    [
        ("3999.99", None, None, "approve"),
        ("4000.00", None, None, "approve"),
        ("4000.01", None, "none", "reject"),
        ("4500.00", "APR-001", "approved", "approve"),
        ("4500.00", None, "approved", "needs_more_info"),
        ("4500.00", None, None, "needs_more_info"),
        ("4500.00", "APR-001", "none", "needs_more_info"),
    ],
)
def test_hotel_boundaries(rate, ref, status, expected):
    evidence = fields(
        check_in=date(2026, 10, 5),
        check_out=date(2026, 10, 7),
        nightly_rate=Decimal(rate),
        prior_approval_ref=ref,
    )

    assert evaluate_hotel(
        evidence,
        "Business workshop",
        load_policy(),
        approval_status=status,
    )[0] == expected


@pytest.mark.parametrize(
    ("travel_date", "purpose", "pnr", "expected"),
    [
        (date(2026, 10, 5), "Client visit", "1234567890", "approve"),
        (date(2026, 10, 7), "Client visit", "1234567890", "approve"),
        (date(2026, 10, 8), "Client visit", "1234567890", "reject"),
        (date(2026, 10, 6), "Personal vacation", "1234567890", "reject"),
        (date(2026, 10, 6), "Client visit", None, "needs_more_info"),
        (date(2026, 10, 6), None, "1234567890", "needs_more_info"),
    ],
)
def test_train_rules(travel_date, purpose, pnr, expected):
    evidence = fields(
        travel_date=travel_date,
        pnr=pnr,
        route="Bengaluru to Hyderabad",
        amount=Decimal("900.00"),
    )

    context = SimpleNamespace(
        trip_purpose=purpose,
        travel_start_date=date(2026, 10, 5),
        travel_end_date=date(2026, 10, 7),
    )

    assert evaluate_train(
        evidence,
        context,
        load_policy(),
    )[0] == expected
