
"""Rule-level lexical policy index."""

import re
from datetime import date

from pydantic import BaseModel

from backend.app.rules.registry import PolicyDefinition


def tokenize(text: str) -> set[str]:
    return set(
        re.findall(
            r"[a-z0-9]+",
            text.lower(),
        )
    )


class IndexedRule(BaseModel):
    policy_version: str
    rule_id: str
    category: str
    description: str
    rule_text: str
    effective_from: date
    effective_to: date | None = None
    structured_conditions: dict
    tokens: set[str]


def build_policy_index(
    policy: PolicyDefinition,
) -> list[IndexedRule]:

    return [
        IndexedRule(
            policy_version=policy.policy_version,
            rule_id=rule.rule_number,
            category=rule.category,
            description=rule.description,
            rule_text=rule.rule_text,
            effective_from=policy.effective_from,
            effective_to=policy.effective_to,
            structured_conditions=(
                rule.structured_conditions
            ),
            tokens=tokenize(
                f"{rule.rule_number} "
                f"{rule.category} "
                f"{rule.description} "
                f"{rule.rule_text}"
            ),
        )
        for rule in policy.rules
    ]
