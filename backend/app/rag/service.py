
"""Policy retrieval service."""

from datetime import date

from backend.app.rules.registry import load_policy

from .index import build_policy_index
from .retriever import RetrievedRule, retrieve_rules


def get_policy_context(
    *,
    category: str,
    policy_version: str,
    claim_date: date,
    query: str = "",
    employee_grade: str | None = None,
) -> list[RetrievedRule]:

    policy = load_policy(policy_version)

    index = build_policy_index(policy)

    return retrieve_rules(
        index,
        category=category,
        policy_version=policy_version,
        claim_date=claim_date,
        query=query,
        employee_grade=employee_grade,
    )
