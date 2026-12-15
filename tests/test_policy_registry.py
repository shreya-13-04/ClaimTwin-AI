
"""Policy registry and retrieval tests."""

from datetime import date

import pytest

from backend.app.rules.registry import (
    load_policy,
    PolicyDefinition,
    normalize_policy_category,
)

from backend.app.rag.index import build_policy_index
from backend.app.rag.service import get_policy_context


def test_load_policy_v1():
    policy = load_policy("v1")

    assert policy.policy_version == "v1"
    assert len(policy.rules) == 20

    assert len({
        rule.rule_number
        for rule in policy.rules
    }) == 20


def test_policy_conditions():
    policy = load_policy()

    assert policy.get_rule(
        "MEAL-01"
    ).structured_conditions[
        "daily_cap_inr"
    ] == 800

    assert policy.get_rule(
        "HOTEL-01"
    ).structured_conditions[
        "nightly_cap_without_approval_inr"
    ] == 4000


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("meal", "meals"),
        ("meals", "meals"),
        ("cab", "cabs"),
        ("cabs", "cabs"),
        ("hotel", "hotels"),
        ("hotels", "hotels"),
        ("train", "trains"),
        ("trains", "trains"),
    ],
)
def test_category_normalization(raw, expected):
    assert normalize_policy_category(raw) == expected


def test_unknown_category():
    with pytest.raises(ValueError):
        normalize_policy_category("shopping")


def test_unknown_version():
    with pytest.raises(ValueError):
        load_policy("v999")


def test_unknown_rule():
    with pytest.raises(ValueError):
        load_policy().get_rule("UNKNOWN-01")


def test_duplicate_rule_ids():
    payload = load_policy().model_dump()

    payload["rules"].append(
        payload["rules"][0]
    )

    with pytest.raises(ValueError):
        PolicyDefinition.model_validate(payload)


def test_invalid_rule_outcome():
    payload = load_policy().model_dump()

    payload["rules"][0][
        "structured_conditions"
    ]["exact_duplicate_decision"] = "maybe"

    with pytest.raises(ValueError):
        PolicyDefinition.model_validate(payload)


def test_rule_level_index():
    index = build_policy_index(load_policy())

    assert len(index) == 20

    assert all(
        item.policy_version == "v1"
        for item in index
    )


@pytest.mark.parametrize(
    ("category", "prefix", "expected_count"),
    [
        ("meals", "MEAL", 9),
        ("cab", "CAB", 9),
        ("hotel", "HOTEL", 9),
        ("train", "TRAIN", 8),
    ],
)
def test_category_retrieval(
    category,
    prefix,
    expected_count,
):
    results = get_policy_context(
        category=category,
        policy_version="v1",
        claim_date=date(2026, 10, 7),
    )

    ids = {
        result.rule.rule_id
        for result in results
    }

    assert len(ids) == expected_count

    assert "GEN-01" in ids
    assert "GEN-02" in ids
    assert "GEN-03" in ids
    assert "GEN-04" in ids
    assert "GEN-05" in ids

    assert all(
        rule_id.startswith("GEN-")
        or rule_id.startswith(prefix + "-")
        for rule_id in ids
    )


def test_policy_before_effective_date():
    results = get_policy_context(
        category="meals",
        policy_version="v1",
        claim_date=date(2025, 12, 31),
    )

    assert results == []


def test_lexical_relevance():
    results = get_policy_context(
        category="cab",
        policy_version="v1",
        claim_date=date(2026, 10, 7),
        query="airport pickup travel time",
    )

    assert results[0].rule.category == "cabs"

    assert any(
        item.rule.rule_id == "CAB-01"
        for item in results
    )
