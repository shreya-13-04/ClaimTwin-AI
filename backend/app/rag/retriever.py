
"""Retrieve applicable numbered policy clauses."""

from datetime import date

from pydantic import BaseModel

from backend.app.rules.registry import (
    normalize_policy_category,
)

from .index import IndexedRule, tokenize


class RetrievedRule(BaseModel):
    rule: IndexedRule
    score: float


def retrieve_rules(
    index: list[IndexedRule],
    *,
    category: str,
    policy_version: str,
    claim_date: date,
    query: str = "",
    employee_grade: str | None = None,
) -> list[RetrievedRule]:

    category = normalize_policy_category(category)

    query_tokens = tokenize(
        f"{category} {query} "
        f"{employee_grade or ''}"
    )

    results = []

    for rule in index:

        if rule.policy_version != policy_version:
            continue

        if rule.category not in {
            "general",
            category,
        }:
            continue

        if claim_date < rule.effective_from:
            continue

        if (
            rule.effective_to is not None
            and claim_date > rule.effective_to
        ):
            continue

        overlap = len(
            query_tokens & rule.tokens
        )

        score = overlap / max(
            len(query_tokens),
            1,
        )

        if rule.category == category:
            score += 1.0

        results.append(
            RetrievedRule(
                rule=rule,
                score=score,
            )
        )

    return sorted(
        results,
        key=lambda item: (
            -item.score,
            item.rule.rule_id,
        ),
    )
