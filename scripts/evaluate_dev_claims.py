
"""Evaluate development claims against the versioned policy."""

import argparse
import json

from pathlib import Path
from collections import Counter

from sqlalchemy import select, func

from backend.app.models import Decision
from backend.app.database import get_session_factory
from backend.app.extraction.claim_service import extract_claim
from backend.app.rules.engine import evaluate_claim

from backend.app.services.decision_service import (
    persist_decision,
)


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--persist",
        action="store_true",
        help="Persist decisions and update claim statuses",
    )

    args = parser.parse_args()

    root = Path("data/synthetic")

    files = sorted(
        (root / "claims/claim_forms").glob("*.json")
    )

    if len(files) != 70:
        raise RuntimeError(
            f"Expected 70 claims, found {len(files)}"
        )

    counts = Counter()
    results = []

    with get_session_factory()() as db:

        with db.begin():

            if args.persist:
                existing = db.scalar(
                    select(func.count())
                    .select_from(Decision)
                )

                if existing:
                    raise RuntimeError(
                        "Decisions already exist. "
                        "Refusing to repeat the batch."
                    )

            # Evaluate against one unchanged ledger state.
            for path in files:

                payload = json.loads(
                    path.read_text(encoding="utf-8-sig")
                )

                approval_statuses = {
                    bill["bill_id"]: (
                        bill.get("supporting_info") or {}
                    ).get("prior_approval_status")
                    for bill in payload["bills"]
                }

                extraction = extract_claim(path, root)

                result = evaluate_claim(
                    db,
                    extraction,
                    approval_statuses=approval_statuses,
                )

                results.append((extraction, result))

                counts[result.decision] += 1

                print(
                    result.claim_id,
                    result.decision,
                    result.primary_rule_id,
                    sep=" | ",
                )

            # Persist only after every evaluation succeeds.
            if args.persist:
                for extraction, result in results:
                    persist_decision(
                        db,
                        extraction,
                        result,
                    )

    print()
    print("Mode:", "persist" if args.persist else "read-only")
    print("Total claims:", sum(counts.values()))
    print("Approved:", counts["approve"])
    print("Rejected:", counts["reject"])
    print("Needs more info:", counts["needs_more_info"])


if __name__ == "__main__":
    main()
