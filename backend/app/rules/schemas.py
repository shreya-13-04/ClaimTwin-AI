
"""Typed compliance decision contracts."""

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


DecisionOutcome = Literal[
    "approve",
    "reject",
    "needs_more_info",
]


class RuleCheck(BaseModel):
    rule_id: str
    inputs: dict[str, Any] = Field(
        default_factory=dict
    )
    result: Literal[
        "pass",
        "fail",
        "review",
        "not_applicable",
    ]
    explanation: str


class EvidenceReference(BaseModel):
    bill_code: str | None = None
    source_file: str | None = None
    source_page: int | None = None
    field_name: str | None = None
    audit_event_id: str | None = None


class DecisionResult(BaseModel):
    claim_id: str

    decision: DecisionOutcome

    primary_rule_id: str = Field(min_length=1)

    supporting_rule_ids: list[str] = Field(
        default_factory=list
    )

    reason: str = Field(min_length=1)

    policy_version: str

    evaluated_at: datetime = Field(
        default_factory=lambda: datetime.now(
            timezone.utc
        )
    )

    evidence_refs: list[EvidenceReference] = Field(
        default_factory=list
    )

    checks: list[RuleCheck] = Field(
        default_factory=list
    )

    requires_human_review: bool = False

    @model_validator(mode="after")
    def validate_review(self):

        if self.decision == "needs_more_info":
            self.requires_human_review = True

        return self

    @property
    def rule_ids(self) -> list[str]:
        return list(
            dict.fromkeys([
                self.primary_rule_id,
                *self.supporting_rule_ids,
            ])
        )

    @property
    def database_status(self) -> str:
        return {
            "approve": "approved",
            "reject": "rejected",
            "needs_more_info": "needs_more_info",
        }[self.decision]
