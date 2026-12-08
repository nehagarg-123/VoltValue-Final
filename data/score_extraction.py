#!/usr/bin/env python3
"""Score Phase 2 extraction against the answer files.

Predictions file:
    {"VV-001": {<BatteryProfile fields>}, "VV-002": {...}, ...}

Run:
    python data/score_extraction.py --predictions data/preds.json

Self-test:
    python data/score_extraction.py --selftest

Per field: correct if equal (numeric tolerance below).
Expected null + predicted value = hallucination.
"""
from __future__ import annotations

import argparse
import copy
import json
import random
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "data" / "test_docs"

TOL = {
    "battery_capacity_kwh": 0.05,
    "dc_fast_charge_pct": 0.5,
    "measured_soh_pct": 0.15,
}
REL_TOL = {"odometer_km": 0.005}

EXACT = [
    "model",
    "battery_chemistry",
    "registration_year",
    "registration_month",
    "charging_sessions_total",
    "climate",
    "base_value_inr",
]
FIELDS = EXACT + list(TOL) + list(REL_TOL) + ["faults"]


def same(field: str, exp, got) -> bool:
    """Compare one extracted field with its expected value."""
    if field == "faults":
        def fault_key(items):
            # Normalize missing values before sorting; None and strings
            # cannot be compared directly in Python 3.
            return sorted(
                (
                    str(item.get("code") or ""),
                    str(item.get("category") or "other"),
                )
                for item in (items or [])
            )

        return fault_key(exp) == fault_key(got)

    if exp is None or got is None:
        return exp is None and got is None

    if field in TOL:
        return abs(float(exp) - float(got)) <= TOL[field]

    if field in REL_TOL:
        return (
            abs(float(exp) - float(got))
            <= REL_TOL[field] * max(1.0, abs(float(exp)))
        )

    return str(exp).lower() == str(got).lower()


def load_cases() -> dict[str, dict]:
    return {
        path.parent.name: json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(DOCS.glob("VV-*/answer.json"))
    }


def score(preds: dict[str, dict], cases: dict[str, dict]) -> None:
    per_field = defaultdict(lambda: [0, 0])
    present = defaultdict(lambda: [0, 0])
    halluc = defaultdict(lambda: [0, 0])
    by_tag = defaultdict(lambda: [0, 0])

    missing_cases = [case_id for case_id in cases if case_id not in preds]

    for case_id, case in cases.items():
        got_all = preds.get(case_id, {})
        exp_all = case["profile"]

        for field in FIELDS:
            exp = exp_all.get(field)
            got = got_all.get(field)
            ok = same(field, exp, got)

            per_field[field][0] += int(ok)
            per_field[field][1] += 1

            isnull = exp is None or exp == []
            if isnull:
                halluc[field][1] += 1
                halluc[field][0] += int(not ok)
            else:
                present[field][1] += 1
                present[field][0] += int(ok)

            tags = (
                case["scenario_tags"]
                + [
                    f"layout:{case['layout']}",
                    f"dialect:{case['dialect']}",
                    f"scan:{case['scan_mode']}",
                ]
            )
            for tag in tags:
                by_tag[tag][0] += int(ok)
                by_tag[tag][1] += 1

    pct = lambda values: (
        f"{100 * values[0] / values[1]:5.1f}%" if values[1] else "  n/a "
    )

    print(f"{'field':26} {'accuracy':>9} {'on-present':>11} {'hallucinated':>13}")
    for field in FIELDS:
        print(
            f"{field:26} {pct(per_field[field]):>9} "
            f"{pct(present[field]):>11} {pct(halluc[field]):>13}"
        )

    total = [
        sum(values[0] for values in per_field.values()),
        sum(values[1] for values in per_field.values()),
    ]
    print(
        f"\nOVERALL field accuracy: {pct(total)}   "
        f"(cases scored: {len(cases) - len(missing_cases)}/{len(cases)})"
    )

    print("\nBy slice (field accuracy):")
    for tag in sorted(by_tag):
        print(
            f"  {tag:28} {pct(by_tag[tag])}  "
            f"({by_tag[tag][1] // len(FIELDS)} cases)"
        )

    if missing_cases:
        print("\nNo prediction for:", ", ".join(missing_cases))


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--predictions", type=Path)
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()

    cases = load_cases()

    if args.selftest:
        perfect = {
            case_id: copy.deepcopy(case["profile"])
            for case_id, case in cases.items()
        }
        print("=== perfect predictions (must be 100%) ===")
        score(perfect, cases)

        rng = random.Random(1)
        bad = copy.deepcopy(perfect)
        for profile in bad.values():
            if rng.random() < 0.3:
                profile["odometer_km"] = (profile["odometer_km"] or 0) + 5000
            if profile["climate"] is None and rng.random() < 0.5:
                profile["climate"] = "hot"

        print("\n=== sabotaged predictions (must be lower) ===")
        score(bad, cases)
        return

    if not args.predictions:
        parser.error("--predictions is required (or use --selftest)")

    predictions = json.loads(
        args.predictions.read_text(encoding="utf-8")
    )
    score(predictions, cases)


if __name__ == "__main__":
    main()
