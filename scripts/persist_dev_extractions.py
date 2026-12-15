
"""Persist all development claim extraction results."""

from pathlib import Path

from backend.app.database import get_session_factory

from backend.app.extraction.claim_service import extract_claim

from backend.app.extraction.persistence import (
    persist_claim_extraction,
)


def main():

    root = Path("data/synthetic")

    files = sorted(
        (root / "claims/claim_forms").glob("*.json")
    )

    if len(files) != 70:
        raise RuntimeError(
            f"Expected 70 development claims, found {len(files)}"
        )

    # Extract everything before starting database writes.
    results = [
        extract_claim(path, root)
        for path in files
    ]

    total_bills = sum(len(r.bills) for r in results)

    if total_bills != 72:
        raise RuntimeError(
            f"Expected 72 bills, found {total_bills}"
        )

    session_factory = get_session_factory()

    linked = 0
    audit_only = 0

    with session_factory() as db:

        # All database changes commit together.
        # Any exception rolls back the batch.

        with db.begin():

            for result in results:

                summary = persist_claim_extraction(
                    db,
                    result,
                )

                linked += summary["linked_bills"]
                audit_only += summary["audit_only_bills"]

    print("Persistence completed successfully")
    print("Claims persisted:", len(results))
    print("Receipt evidence persisted:", total_bills)
    print("Linked bill records:", linked)
    print("Audit-only bill records:", audit_only)
    print("Complete claims:",
          sum(not r.needs_more_info for r in results))
    print("Needs more information:",
          sum(r.needs_more_info for r in results))


if __name__ == "__main__":
    main()
