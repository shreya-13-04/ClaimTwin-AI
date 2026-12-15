
"""Versioned reimbursement policy registry."""

import json
from datetime import date
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


POLICY_ROOT = (
    Path(__file__).resolve().parents[3]
    / "data"
    / "policies"
)

CATEGORY_ALIASES = {
    "general": "general",
    "meal": "meals",
    "meals": "meals",
    "cab": "cabs",
    "cabs": "cabs",
    "hotel": "hotels",
    "hotels": "hotels",
    "train": "trains",
    "trains": "trains",
}

VALID_OUTCOMES = {
    "approve",
    "reject",
    "needs_more_info",
}


def normalize_policy_category(category: str) -> str:
    normalized = category.strip().lower()

    if normalized not in CATEGORY_ALIASES:
        raise ValueError(
            f"Unsupported policy category: {category}"
        )

    return CATEGORY_ALIASES[normalized]


class PolicyRuleDefinition(BaseModel):
    rule_number: str = Field(min_length=1)
    category: Literal[
        "general",
        "meals",
        "cabs",
        "hotels",
        "trains",
    ]
    description: str = Field(min_length=1)
    rule_text: str = Field(min_length=1)
    structured_conditions: dict[str, Any]

    @model_validator(mode="after")
    def validate_outcomes(self):
        for key, value in self.structured_conditions.items():
            if (
                key.endswith("_decision")
                or key.startswith("on_")
            ):
                if (
                    not isinstance(value, str)
                    or value not in VALID_OUTCOMES
                ):
                    raise ValueError(
                        f"Invalid outcome in "
                        f"{self.rule_number}: {key}"
                    )

        return self


class PolicyDefinition(BaseModel):
    policy_version: str = Field(min_length=1)
    effective_from: date
    effective_to: date | None = None
    rules: list[PolicyRuleDefinition] = Field(
        min_length=1
    )

    @model_validator(mode="after")
    def validate_policy(self):
        rule_ids = [
            rule.rule_number
            for rule in self.rules
        ]

        if len(rule_ids) != len(set(rule_ids)):
            raise ValueError("Duplicate policy rule IDs")

        if (
            self.effective_to is not None
            and self.effective_to < self.effective_from
        ):
            raise ValueError(
                "Invalid policy effective dates"
            )

        return self

    def is_effective(self, claim_date: date) -> bool:
        return (
            claim_date >= self.effective_from
            and (
                self.effective_to is None
                or claim_date <= self.effective_to
            )
        )

    def get_rule(
        self,
        rule_number: str,
    ) -> PolicyRuleDefinition:
        for rule in self.rules:
            if rule.rule_number == rule_number:
                return rule

        raise ValueError(
            f"Unknown rule {rule_number} "
            f"in policy {self.policy_version}"
        )

    def applicable_rules(
        self,
        category: str,
        claim_date: date,
    ) -> list[PolicyRuleDefinition]:

        if not self.is_effective(claim_date):
            return []

        category = normalize_policy_category(category)

        return [
            rule
            for rule in self.rules
            if rule.category in {"general", category}
        ]


def load_policy(
    version: str = "v1",
    *,
    policy_root: Path | None = None,
) -> PolicyDefinition:

    if not version.isalnum():
        raise ValueError("Invalid policy version")

    root = policy_root or POLICY_ROOT

    path = root / f"reimbursement_policy_{version}.json"

    if not path.is_file():
        raise ValueError(
            f"Policy version unavailable: {version}"
        )

    payload = json.loads(
        path.read_text(encoding="utf-8-sig")
    )

    policy = PolicyDefinition.model_validate(payload)

    if policy.policy_version != version:
        raise ValueError("Policy version mismatch")

    return policy
