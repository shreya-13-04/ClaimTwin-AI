"""Memory-conscious, deterministic generator for 50,000 synthetic historical expense records."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, timedelta
import json
from pathlib import Path
import random
from typing import Any, Iterator
import uuid

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT_DIR = REPO_ROOT / "data" / "synthetic" / "historical"
DEFAULT_SEED = 20260555
DEFAULT_COUNT = 50_000
DEFAULT_BATCH_SIZE = 2_000
HISTORICAL_START_DATE = date(2025, 1, 1)
HISTORICAL_SPAN_DAYS = 638  # 2025-01-01 through 2026-09-30
REFERENCE_TIMESTAMP = "2026-10-31T00:00:00Z"

HIST_UUID_NAMESPACE = uuid.UUID("71d4b8c2-3e19-4c9a-9f11-8b2a5c4d9012")

CATEGORIES = ("meals", "cabs", "hotels", "trains")
CATEGORY_WEIGHTS = (0.42, 0.25, 0.18, 0.15)

VENDORS_BY_CATEGORY = {
    "meals": (
        "Saffron Spice Bistro",
        "Metro Food Services",
        "Deccan Tiffin Co.",
        "GreenLeaf Diner",
        "SpiceRoute Kitchen",
        "Dakshin Curry House",
    ),
    "cabs": (
        "QuickRide Cabs",
        "UrbanLink Mobility",
        "Horizon Airport Shuttle",
        "MetroWay Fleet",
    ),
    "hotels": (
        "Crestline Residency",
        "Deccan Crest Inn",
        "Emerald Business Suites",
        "HarborView Suites",
    ),
    "trains": (
        "RailConnect Express",
        "Southern Rail Desk",
        "InterCity Rail Booking",
    ),
}


def deterministic_history_uuid(index: int, seed: int) -> str:
    """Return a deterministic UUID string for a historical record index."""
    return str(uuid.uuid5(HIST_UUID_NAMESPACE, f"hist:{seed}:{index}"))


def normalize_vendor(name: str) -> str:
    """Normalize vendor text consistently with bills/claim_history."""
    return " ".join(name.lower().strip().split())


def iter_historical_records(
    *,
    count: int = DEFAULT_COUNT,
    seed: int = DEFAULT_SEED,
    employee_count: int = 50,
) -> Iterator[dict[str, Any]]:
    """Stream deterministic historical expense records without buffering all rows in memory."""
    rng = random.Random(seed)
    recent_samples: list[dict[str, Any]] = []

    for idx in range(1, count + 1):
        history_id = deterministic_history_uuid(idx, seed)

        # ~1% occasional historical duplicate entries for anomaly/digital-twin realism.
        if recent_samples and idx % 100 == 0:
            template = rng.choice(recent_samples)
            yield {
                "history_id": history_id,
                "employee_id": template["employee_id"],
                "expense_date": template["expense_date"],
                "vendor": template["vendor"],
                "vendor_normalized": template["vendor_normalized"],
                "bill_number": template["bill_number"],
                "amount": template["amount"],
                "category": template["category"],
                "record_type": "historical_duplicate",
            }
            continue

        emp_num = rng.randint(1, employee_count)
        employee_code = f"SYN-EMP-{emp_num:03d}"
        category = rng.choices(CATEGORIES, weights=CATEGORY_WEIGHTS, k=1)[0]
        vendor = rng.choice(VENDORS_BY_CATEGORY[category])
        exp_date = HISTORICAL_START_DATE + timedelta(days=rng.randint(0, HISTORICAL_SPAN_DAYS))
        bill_number = f"HIST-{exp_date.year}-{idx:06d}"

        # ~1% anomalous outlier amounts; remaining 99% within realistic category distributions.
        is_anomaly = idx % 101 == 0
        if category == "meals":
            amount = round(rng.uniform(950.0, 2200.0) if is_anomaly else rng.uniform(140.0, 760.0), 2)
        elif category == "cabs":
            amount = round(rng.uniform(1800.0, 3500.0) if is_anomaly else rng.uniform(180.0, 950.0), 2)
        elif category == "hotels":
            amount = round(rng.uniform(5500.0, 12000.0) if is_anomaly else rng.uniform(2200.0, 4800.0), 2)
        else:
            amount = round(rng.uniform(3200.0, 6500.0) if is_anomaly else rng.uniform(450.0, 2400.0), 2)

        record = {
            "history_id": history_id,
            "employee_id": employee_code,
            "expense_date": exp_date.isoformat(),
            "vendor": vendor,
            "vendor_normalized": normalize_vendor(vendor),
            "bill_number": bill_number,
            "amount": amount,
            "category": category,
            "record_type": "anomalous" if is_anomaly else "standard",
        }

        if len(recent_samples) < 200:
            recent_samples.append(record)
        elif idx % 250 == 0:
            recent_samples[idx % 200] = record

        yield record


def generate_historical_dataset(
    *,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    count: int = DEFAULT_COUNT,
    seed: int = DEFAULT_SEED,
    batch_size: int = DEFAULT_BATCH_SIZE,
    employee_count: int = 50,
    quiet: bool = False,
) -> dict[str, Any]:
    """Stream historical records to JSONL in batches and write summary metadata."""
    output_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = output_dir / "claim_history.jsonl"
    summary_path = output_dir / "historical_summary.json"

    category_counts: Counter[str] = Counter()
    record_type_counts: Counter[str] = Counter()
    min_date: str | None = None
    max_date: str | None = None
    total_written = 0

    with jsonl_path.open("w", encoding="utf-8") as fh:
        buffer: list[str] = []
        for record in iter_historical_records(
            count=count,
            seed=seed,
            employee_count=employee_count,
        ):
            category_counts[record["category"]] += 1
            record_type_counts[record["record_type"]] += 1
            exp_date = record["expense_date"]
            if min_date is None or exp_date < min_date:
                min_date = exp_date
            if max_date is None or exp_date > max_date:
                max_date = exp_date

            buffer.append(json.dumps(record))
            total_written += 1

            if len(buffer) >= batch_size:
                fh.write("\n".join(buffer) + "\n")
                buffer.clear()
                if not quiet and total_written % 10_000 == 0:
                    print(f"Generated {total_written:,}/{count:,} historical records...")

        if buffer:
            fh.write("\n".join(buffer) + "\n")

    summary = {
        "record_count": total_written,
        "seed": seed,
        "employee_count": employee_count,
        "generation_timestamp": REFERENCE_TIMESTAMP,
        "date_range": {"min_date": min_date, "max_date": max_date},
        "category_counts": dict(sorted(category_counts.items())),
        "record_type_counts": dict(sorted(record_type_counts.items())),
        "output_file": str(jsonl_path.name),
    }
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments for historical record generation."""
    parser = argparse.ArgumentParser(
        description="Generate 50,000 deterministic synthetic historical expense records."
    )
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--count", type=int, default=DEFAULT_COUNT)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument("--employee-count", type=int, default=50)
    parser.add_argument("--quiet", action="store_true")
    return parser.parse_args()


def main() -> None:
    """CLI entrypoint."""
    args = parse_args()
    summary = generate_historical_dataset(
        output_dir=args.output_dir,
        count=args.count,
        seed=args.seed,
        batch_size=args.batch_size,
        employee_count=args.employee_count,
        quiet=args.quiet,
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
