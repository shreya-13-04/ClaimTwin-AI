"""Automated data quality, policy alignment, and sealed manifest validator.

Validates development, sealed, and historical synthetic datasets without modifying
any source dataset artifacts.
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import date
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.generate_synthetic_claims import (  # noqa: E402
    DEFAULT_DEV_SEED,
    DEFAULT_SEALED_SEED,
    generate_all,
)

VALID_CATEGORIES = {"meals", "cabs", "hotels", "trains"}
VALID_DECISIONS = {"approve", "reject", "needs_more_info"}
REQUIRED_MANIFEST_FIELDS = {
    "dataset_name",
    "dataset_version",
    "policy_version",
    "seed",
    "generation_timestamp",
    "claim_count",
    "bill_count",
    "sha256_hashes",
}


def sha256_file(path: Path) -> str:
    """Compute hex SHA-256 digest of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_policy_rule_ids(policy_json_path: Path, policy_md_path: Path) -> set[str]:
    """Load and cross-check policy rule IDs between JSON registry and Markdown policy."""
    policy_data = json.loads(policy_json_path.read_text(encoding="utf-8"))
    json_rule_ids = {r["rule_number"] for r in policy_data["rules"]}
    md_text = policy_md_path.read_text(encoding="utf-8")
    md_rule_ids = set(re.findall(r"\b(?:GEN|MEAL|CAB|HOTEL|TRAIN)-\d{2}\b", md_text))

    missing_in_md = json_rule_ids - md_rule_ids
    if missing_in_md:
        raise ValueError(f"Policy rules present in JSON but missing in Markdown: {sorted(missing_in_md)}")
    return json_rule_ids


def _validate_claim_split(
    *,
    split_label: str,
    claim_forms_dir: Path,
    extractions_dir: Path,
    labels_path: Path,
    valid_rule_ids: set[str],
    expected_min_claims: int,
    expected_exact_claims: int | None = None,
) -> dict[str, Any]:
    """Validate claim forms, extraction records, bills, and expected labels for one split."""
    errors: list[str] = []
    claim_ids: list[str] = []
    bill_ids: list[str] = []
    employee_ids: set[str] = set()
    category_counts: Counter[str] = Counter()

    form_files = sorted(claim_forms_dir.glob("*.json"))
    if expected_exact_claims is not None and len(form_files) != expected_exact_claims:
        errors.append(
            f"{split_label}: expected {expected_exact_claims} claim forms, found {len(form_files)}"
        )
    if len(form_files) < expected_min_claims:
        errors.append(
            f"{split_label}: expected at least {expected_min_claims} claim forms, found {len(form_files)}"
        )

    for form_file in form_files:
        form = json.loads(form_file.read_text(encoding="utf-8"))
        cid = form["claim_id"]
        claim_ids.append(cid)
        employee_ids.add(form["synthetic_employee_id"])

        cat = form["category"]
        if cat not in VALID_CATEGORIES:
            errors.append(f"{split_label} {cid}: invalid category {cat!r}")
        category_counts[cat] += 1

        start_d = date.fromisoformat(form["travel_start_date"])
        end_d = date.fromisoformat(form["travel_end_date"])
        sub_d = date.fromisoformat(form["submission_date"])
        if end_d < start_d:
            errors.append(f"{split_label} {cid}: travel_end_date precedes travel_start_date")
        if sub_d < start_d:
            errors.append(f"{split_label} {cid}: submission_date precedes travel_start_date")

        if form["claimed_amount"] is not None and form["claimed_amount"] < 0:
            errors.append(f"{split_label} {cid}: negative claimed_amount {form['claimed_amount']}")

        ext_file = extractions_dir / f"{cid}_extraction.json"
        if not ext_file.exists():
            errors.append(f"{split_label} {cid}: missing extraction record {ext_file.name}")

        for bill in form["bills"]:
            bid = bill["bill_id"]
            bill_ids.append(bid)
            if bill["category"] not in VALID_CATEGORIES:
                errors.append(f"{split_label} {bid}: invalid bill category {bill['category']!r}")
            if bill["bill_date"] is not None:
                date.fromisoformat(bill["bill_date"])
            if bill["amount"] is not None and bill["amount"] < 0:
                errors.append(f"{split_label} {bid}: negative bill amount {bill['amount']}")

    if len(claim_ids) != len(set(claim_ids)):
        errors.append(f"{split_label}: duplicate claim_id values detected")
    if len(bill_ids) != len(set(bill_ids)):
        errors.append(f"{split_label}: duplicate bill_id values detected")

    labels = json.loads(labels_path.read_text(encoding="utf-8"))
    if len(labels) != len(form_files):
        errors.append(
            f"{split_label}: label count ({len(labels)}) does not match claim count ({len(form_files)})"
        )

    decision_counts: Counter[str] = Counter()
    edge_case_counts: Counter[str] = Counter()
    labelled_ids: set[str] = set()

    for label in labels:
        l_cid = label["claim_id"]
        labelled_ids.add(l_cid)
        decision = label["expected_decision"]
        if decision not in VALID_DECISIONS:
            errors.append(f"{split_label} {l_cid}: invalid decision {decision!r}")
        decision_counts[decision] += 1
        edge_case_counts[label["edge_case_type"]] += 1

        rule_ids = label.get("applicable_rule_ids", [])
        if not rule_ids:
            errors.append(f"{split_label} {l_cid}: empty applicable_rule_ids")
        for rid in rule_ids:
            if rid not in valid_rule_ids:
                errors.append(f"{split_label} {l_cid}: unknown policy rule ID {rid!r}")

    if labelled_ids != set(claim_ids):
        errors.append(f"{split_label}: mismatch between claim_forms IDs and label IDs")

    for required_cat in VALID_CATEGORIES:
        if category_counts[required_cat] == 0:
            errors.append(f"{split_label}: category {required_cat!r} has zero claims")

    for required_outcome in VALID_DECISIONS:
        if decision_counts[required_outcome] == 0:
            errors.append(f"{split_label}: decision {required_outcome!r} has zero claims")

    if edge_case_counts["valid"] == 0 or (
        edge_case_counts["missing_info"] + edge_case_counts["ambiguous_info"]
    ) == 0:
        errors.append(f"{split_label}: missing mix of clean and messy claims")

    return {
        "claim_count": len(claim_ids),
        "bill_count": len(bill_ids),
        "claim_ids": set(claim_ids),
        "bill_ids": set(bill_ids),
        "employee_ids": employee_ids,
        "category_counts": dict(sorted(category_counts.items())),
        "decision_counts": dict(sorted(decision_counts.items())),
        "edge_case_counts": dict(sorted(edge_case_counts.items())),
        "errors": errors,
    }


def validate_all(
    *,
    synthetic_dir: Path = REPO_ROOT / "data" / "synthetic",
    sealed_dir: Path = REPO_ROOT / "data" / "sealed",
    policy_json_path: Path = REPO_ROOT / "data" / "policies" / "reimbursement_policy_v1.json",
    policy_md_path: Path = REPO_ROOT / "data" / "policies" / "reimbursement_policy_v1.md",
    expected_dev_count: int = 70,
    min_sealed_count: int = 30,
    expected_historical_count: int = 50_000,
    verify_reproducibility: bool = True,
) -> dict[str, Any]:
    """Run all Milestone 3 data quality, isolation, and reproducibility checks."""
    errors: list[str] = []
    valid_rule_ids = load_policy_rule_ids(policy_json_path, policy_md_path)

    dev_res = _validate_claim_split(
        split_label="dev",
        claim_forms_dir=synthetic_dir / "claims" / "claim_forms",
        extractions_dir=synthetic_dir / "claims" / "extraction_records",
        labels_path=synthetic_dir / "dev" / "dev_labels.json",
        valid_rule_ids=valid_rule_ids,
        expected_min_claims=expected_dev_count,
        expected_exact_claims=expected_dev_count,
    )
    errors.extend(dev_res["errors"])

    sealed_res = _validate_claim_split(
        split_label="sealed",
        claim_forms_dir=sealed_dir / "claim_forms",
        extractions_dir=sealed_dir / "claims",
        labels_path=sealed_dir / "labels" / "sealed_labels.json",
        valid_rule_ids=valid_rule_ids,
        expected_min_claims=min_sealed_count,
    )
    errors.extend(sealed_res["errors"])

    # Dev / Sealed isolation checks
    overlap_claims = dev_res["claim_ids"] & sealed_res["claim_ids"]
    overlap_bills = dev_res["bill_ids"] & sealed_res["bill_ids"]
    overlap_emps = dev_res["employee_ids"] & sealed_res["employee_ids"]
    if overlap_claims:
        errors.append(f"Dev/sealed claim_id overlap: {sorted(overlap_claims)}")
    if overlap_bills:
        errors.append(f"Dev/sealed bill_id overlap: {sorted(overlap_bills)}")
    if overlap_emps:
        errors.append(f"Dev/sealed employee_id overlap: {sorted(overlap_emps)}")

    # Sealed manifest & SHA-256 verification
    manifest_path = sealed_dir / "manifest.json"
    if not manifest_path.exists():
        errors.append("Missing sealed manifest.json")
        manifest_info: dict[str, Any] = {}
    else:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        missing_meta = REQUIRED_MANIFEST_FIELDS - set(manifest.keys())
        if missing_meta:
            errors.append(f"Manifest missing required metadata fields: {sorted(missing_meta)}")
        hashes = manifest.get("sha256_hashes", {})
        verified_hashes = 0
        for rel_path, expected_hash in hashes.items():
            target = sealed_dir / rel_path
            if not target.exists():
                errors.append(f"Manifest references missing sealed file: {rel_path}")
                continue
            actual_hash = sha256_file(target)
            if actual_hash != expected_hash:
                errors.append(f"SHA-256 mismatch for sealed file: {rel_path}")
            else:
                verified_hashes += 1
        manifest_info = {
            "seed": manifest.get("seed"),
            "dataset_version": manifest.get("dataset_version"),
            "verified_file_hashes": verified_hashes,
        }

    # Historical dataset streaming validation
    hist_path = synthetic_dir / "historical" / "claim_history.jsonl"
    hist_count = 0
    hist_ids: set[str] = set()
    hist_categories: Counter[str] = Counter()
    hist_min_date: str | None = None
    hist_max_date: str | None = None

    if not hist_path.exists():
        errors.append(f"Missing historical JSONL file: {hist_path}")
    else:
        with hist_path.open("r", encoding="utf-8") as fh:
            for line_no, raw_line in enumerate(fh, start=1):
                if not raw_line.strip():
                    continue
                rec = json.loads(raw_line)
                hist_count += 1
                hid = rec["history_id"]
                if hid in hist_ids:
                    errors.append(f"Duplicate history_id at line {line_no}: {hid}")
                hist_ids.add(hid)
                if rec["category"] not in VALID_CATEGORIES:
                    errors.append(f"Historical line {line_no}: invalid category {rec['category']!r}")
                hist_categories[rec["category"]] += 1
                date.fromisoformat(rec["expense_date"])
                if hist_min_date is None or rec["expense_date"] < hist_min_date:
                    hist_min_date = rec["expense_date"]
                if hist_max_date is None or rec["expense_date"] > hist_max_date:
                    hist_max_date = rec["expense_date"]
                if rec["amount"] < 0:
                    errors.append(f"Historical line {line_no}: negative amount {rec['amount']}")

        if hist_count != expected_historical_count:
            errors.append(
                f"Historical count mismatch: expected {expected_historical_count}, found {hist_count}"
            )

    # Seed reproducibility verification in temporary directory
    reproducible = None
    if verify_reproducibility and manifest_path.exists():
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp_dir = Path(tmp_str)
            generate_all(
                synthetic_dir=tmp_dir / "synthetic",
                sealed_dir=tmp_dir / "sealed",
                dev_seed=DEFAULT_DEV_SEED,
                sealed_seed=DEFAULT_SEALED_SEED,
            )
            repro_manifest = json.loads(
                (tmp_dir / "sealed" / "manifest.json").read_text(encoding="utf-8")
            )
            orig_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            reproducible = repro_manifest["sha256_hashes"] == orig_manifest["sha256_hashes"]
            if not reproducible:
                errors.append("Seed reproducibility check failed: regenerated hashes differ")

    return {
        "status": "passed" if not errors else "failed",
        "error_count": len(errors),
        "errors": errors,
        "policy_rule_count": len(valid_rule_ids),
        "dev": {
            "claim_count": dev_res["claim_count"],
            "bill_count": dev_res["bill_count"],
            "category_counts": dev_res["category_counts"],
            "decision_counts": dev_res["decision_counts"],
            "edge_case_counts": dev_res["edge_case_counts"],
        },
        "sealed": {
            "claim_count": sealed_res["claim_count"],
            "bill_count": sealed_res["bill_count"],
            "category_counts": sealed_res["category_counts"],
            "decision_counts": sealed_res["decision_counts"],
            "edge_case_counts": sealed_res["edge_case_counts"],
            "manifest": manifest_info,
        },
        "historical": {
            "record_count": hist_count,
            "unique_history_ids": len(hist_ids),
            "category_counts": dict(sorted(hist_categories.items())),
            "date_range": {"min_date": hist_min_date, "max_date": hist_max_date},
        },
        "seed_reproducible": reproducible,
    }


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(description="Validate generated Milestone 3 datasets.")
    parser.add_argument("--synthetic-dir", type=Path, default=REPO_ROOT / "data" / "synthetic")
    parser.add_argument("--sealed-dir", type=Path, default=REPO_ROOT / "data" / "sealed")
    parser.add_argument(
        "--report-path",
        type=Path,
        default=REPO_ROOT / "data" / "synthetic" / "dev" / "validation_report.json",
    )
    parser.add_argument("--skip-reproducibility", action="store_true")
    return parser.parse_args()


def main() -> None:
    """Run validation, write JSON report, and exit non-zero on failure."""
    args = parse_args()
    report = validate_all(
        synthetic_dir=args.synthetic_dir,
        sealed_dir=args.sealed_dir,
        verify_reproducibility=not args.skip_reproducibility,
    )
    args.report_path.parent.mkdir(parents=True, exist_ok=True)
    args.report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(json.dumps(report, indent=2))
    if report["status"] != "passed":
        sys.exit(1)


if __name__ == "__main__":
    main()
