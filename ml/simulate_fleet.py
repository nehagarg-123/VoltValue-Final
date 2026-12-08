#!/usr/bin/env python3
"""Generate a reproducible synthetic EV fleet with labelled battery SoH.

IMPORTANT: This is a transparent simulation dataset, not observed vehicle data.
The equations are deliberately simple and are intended for pipeline/testing work.
They must not be used to quote real trade-in SoH or price real vehicles.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "data" / "generated"
SIMULATOR_VERSION = "synthetic-physics-v1.1"

# Hidden, per-vehicle variation that no document or feature reveals (cell-to-cell spread, state-of-charge
# habits, pack lot). Without it SoH is an exact function of the visible inputs and any model would look perfect.
LATENT_FADE_SIGMA = 0.25      # log-normal spread of total fade around 1.0 (mean-preserving)
HIDDEN_OFFSET_SD_PCT = 0.6    # extra unobserved SoH points (scaled in for vehicles under 2 years)
AS_OF = date(2026, 12, 7)

# Representative pack sizes and chemistry assumptions for synthetic examples only.
# These are ILLUSTRATIVE and not verified OEM specifications. Keep the deck, the app and the test documents
# consistent with whatever you decide to claim.
VEHICLES = {
    "nexon": {"capacity_kwh": 40.5, "chemistry": "LFP", "consumption_kwh_100km": 16.0, "base_value_inr": 1_050_000},
    "zs": {"capacity_kwh": 50.3, "chemistry": "NMC", "consumption_kwh_100km": 17.5, "base_value_inr": 1_450_000},
    "kona": {"capacity_kwh": 39.2, "chemistry": "NMC", "consumption_kwh_100km": 15.5, "base_value_inr": 1_250_000},
    "tiago": {"capacity_kwh": 24.0, "chemistry": "LFP", "consumption_kwh_100km": 13.0, "base_value_inr": 650_000},
    "comet": {"capacity_kwh": 17.3, "chemistry": "LFP", "consumption_kwh_100km": 10.5, "base_value_inr": 550_000},
    "atto3": {"capacity_kwh": 60.5, "chemistry": "LFP", "consumption_kwh_100km": 17.0, "base_value_inr": 1_850_000},
}

# Coefficients are synthetic calibration knobs, not manufacturer specifications.
CHEMISTRY_COEFFICIENTS = {
    "LFP": {"calendar_sqrt": 1.05, "calendar_linear": 0.22, "cycle_linear": 0.0090},
    "NMC": {"calendar_sqrt": 1.22, "calendar_linear": 0.24, "cycle_linear": 0.0105},
}
CLIMATE_LABELS = {"hot": "Hot", "moderate": "Moderate", "cool": "Cool"}
FAULT_CATALOG = [
    ("thermal", "BMS_T_TEMP_HIGH", "Battery temperature event recorded"),
    ("imbalance", "BMS_CELL_DELTA", "Cell voltage imbalance warning recorded"),
    ("isolation", "HV_ISO_WARN", "High-voltage isolation warning recorded"),
    ("other", "BMS_COMM_LOSS", "Intermittent battery management communication"),
]


def _month_year_from_age(age_years: float) -> tuple[int, int]:
    months_ago = max(1, int(round(age_years * 12)))
    year = AS_OF.year - (months_ago // 12)
    month = AS_OF.month - (months_ago % 12)
    if month <= 0:
        year -= 1
        month += 12
    return year, month


def calculate_true_soh(
    age_years: float,
    odometer_km: int,
    capacity_kwh: float,
    consumption_kwh_100km: float,
    chemistry: str,
    dc_fast_charge_pct: float,
    climate: str,
    faults: list[dict[str, Any]],
    fade_multiplier: float = 1.0,
    hidden_offset_pct: float = 0.0,
) -> dict[str, float]:
    """Return transparent calendar/cycle fade components and latent true SoH.

    Calendar fade: k1*sqrt(age) + k2*age.
    Cycle fade: k3*EFC + 0.08*sqrt(EFC), multiplied by a fast-charge factor.
    Hot climate adds 0.40 percentage points/year; cool climate subtracts
    0.10 pp/year relative to the moderate baseline. Fault penalties are explicit
    synthetic labels used only to create a learnable test dataset.
    The calendar+cycle+climate fade is multiplied by a hidden per-vehicle log-normal
    factor, and a small hidden offset is added, so the label is NOT a pure function
    of the observable fields.
    """
    c = CHEMISTRY_COEFFICIENTS[chemistry]
    efc = (odometer_km * consumption_kwh_100km / 100.0) / capacity_kwh
    calendar_fade = c["calendar_sqrt"] * math.sqrt(max(age_years, 0.0)) + c["calendar_linear"] * age_years
    fast_factor = 1.0 + 0.60 * (dc_fast_charge_pct / 100.0)
    cycle_fade = (c["cycle_linear"] * efc + 0.08 * math.sqrt(max(efc, 0.0))) * fast_factor
    climate_fade = {"hot": 0.40, "moderate": 0.0, "cool": -0.10}[climate] * age_years
    fault_penalty_map = {"thermal": 1.20, "imbalance": 0.80, "isolation": 0.50, "other": 0.25}
    fault_fade = sum(fault_penalty_map.get(f["category"], 0.0) for f in faults)
    hidden_offset = hidden_offset_pct * min(1.0, max(age_years, 0.0) / 2.0)
    total_fade = (calendar_fade + cycle_fade + climate_fade) * fade_multiplier + fault_fade + hidden_offset
    true_soh = float(np.clip(100.0 - total_fade, 60.0, 100.0))
    return {
        "equivalent_full_cycles": round(efc, 2),
        "calendar_fade_pct": round(calendar_fade, 3),
        "cycle_fade_pct": round(cycle_fade, 3),
        "climate_fade_pct": round(climate_fade, 3),
        "fault_fade_pct": round(fault_fade, 3),
        "fade_multiplier": round(fade_multiplier, 4),
        "hidden_offset_pct": round(hidden_offset, 3),
        "total_fade_pct": round(total_fade, 3),
        "true_soh_pct": round(true_soh, 3),
    }


def generate_vehicle(rng: random.Random, np_rng: np.random.Generator, index: int) -> dict[str, Any]:
    model = rng.choice(list(VEHICLES))
    spec = VEHICLES[model]
    age_years = round(rng.uniform(0.5, 9.0), 2)
    registration_year, registration_month = _month_year_from_age(age_years)
    annual_km = rng.triangular(5_000, 32_000, 13_500)
    odometer_true = int(max(500, age_years * annual_km * rng.uniform(0.85, 1.12)))
    dc_fast_pct_true = round(float(np_rng.beta(1.7, 4.8) * 85), 1)
    climate = rng.choices(["hot", "moderate", "cool"], weights=[0.36, 0.46, 0.18])[0]
    charging_sessions = int(max(20, odometer_true / rng.uniform(28, 55)))

    faults: list[dict[str, Any]] = []
    fault_probability = min(0.32, 0.025 + age_years * 0.012 + (0.035 if climate == "hot" else 0.0))
    if rng.random() < fault_probability:
        categories = ["thermal", "imbalance", "isolation", "other"]
        category = rng.choices(categories, weights=[0.34, 0.36, 0.12, 0.18])[0]
        code, description = next((code, desc) for cat, code, desc in FAULT_CATALOG if cat == category)
        faults.append({"code": code, "description": description, "category": category})
        if rng.random() < 0.12:
            category2 = rng.choice([c for c in categories if c != category])
            code2, desc2 = next((code, desc) for cat, code, desc in FAULT_CATALOG if cat == category2)
            faults.append({"code": code2, "description": desc2, "category": category2})

    fade_multiplier = float(np.exp(np_rng.normal(-0.5 * LATENT_FADE_SIGMA ** 2, LATENT_FADE_SIGMA)))
    hidden_offset = float(np_rng.normal(0.0, HIDDEN_OFFSET_SD_PCT))
    ageing = calculate_true_soh(
        age_years, odometer_true, spec["capacity_kwh"], spec["consumption_kwh_100km"],
        spec["chemistry"], dc_fast_pct_true, climate, faults,
        fade_multiplier=fade_multiplier, hidden_offset_pct=hidden_offset,
    )
    true_soh = ageing["true_soh_pct"]
    # A measured BMS/diagnostic result exists for only a subset of vehicles.
    measured_soh = round(float(np.clip(true_soh + np_rng.normal(0, 0.75), 30, 100)), 1) if rng.random() < 0.42 else None

    # Add ordinary telemetry/record noise before randomly hiding selected fields.
    odometer_observed = int(max(0, odometer_true + np_rng.normal(0, max(80, odometer_true * 0.002))))
    dc_fast_observed = round(float(np.clip(dc_fast_pct_true + np_rng.normal(0, 2.5), 0, 100)), 1)
    base_value = int(max(150_000, spec["base_value_inr"] * (1 - min(age_years, 10) * 0.105) * rng.uniform(0.88, 1.10)))
    battery_events = []
    if faults:
        battery_events.append(f"{AS_OF.year - rng.randint(0, 2)} battery diagnostic: {faults[0]['description']}")
    if rng.random() < 0.35:
        battery_events.append("BMS software inspection completed; no pack replacement recorded")
    if rng.random() < 0.20:
        battery_events.append("Battery coolant level and leak inspection completed")

    profile: dict[str, Any] = {
        "model": model,
        "battery_chemistry": spec["chemistry"],
        "battery_capacity_kwh": spec["capacity_kwh"],
        "charging_sessions_total": charging_sessions,
        "registration_year": registration_year,
        "registration_month": registration_month,
        "odometer_km": odometer_observed,
        "dc_fast_charge_pct": dc_fast_observed,
        "climate": climate,
        "measured_soh_pct": measured_soh,
        "faults": faults,
        "base_value_inr": base_value,
        "battery_events": battery_events,
    }
    # Randomly hide observed fields to model incomplete trade-in paperwork.
    # measured_soh_pct is deliberately NOT masked again: it already exists for ~42% of vehicles.
    missing_rates = {
        "battery_chemistry": 0.06, "battery_capacity_kwh": 0.06,
        "charging_sessions_total": 0.18, "registration_month": 0.08, "odometer_km": 0.04,
        "dc_fast_charge_pct": 0.22, "climate": 0.18,
        "base_value_inr": 0.10,
    }
    for field, rate in missing_rates.items():
        if rng.random() < rate:
            profile[field] = None
    if rng.random() < 0.025:
        profile["model"] = None

    # Store explicit simulator-only variables separately from BatteryProfile.
    return {
        "vehicle_id": f"SYN-{index:06d}",
        "simulator_version": SIMULATOR_VERSION,
        "as_of_date": AS_OF.isoformat(),
        "age_years": age_years,
        "battery_chemistry": spec["chemistry"],
        "battery_capacity_kwh": spec["capacity_kwh"],
        "consumption_kwh_100km": spec["consumption_kwh_100km"],
        "odometer_true_km": odometer_true,
        "dc_fast_charge_pct_true": dc_fast_pct_true,
        "charging_sessions_estimated": charging_sessions,
        "climate_true": climate,
        "true_soh_pct": true_soh,
        "measured_soh_noise_sigma_pct": 0.75 if measured_soh is not None else None,
        **ageing,
        "profile": profile,
        "label_is_synthetic": True,
    }


def generate_dataset(n: int = 5000, seed: int = 20261207) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    np_rng = np.random.default_rng(seed)
    return [generate_vehicle(rng, np_rng, i + 1) for i in range(n)]


def write_dataset(records: list[dict[str, Any]], out_dir: Path, seed: int) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = out_dir / "fleet_synthetic.jsonl"
    with jsonl_path.open("w", encoding="utf-8") as f:
        for row in records:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    csv_path = out_dir / "fleet_synthetic.csv"
    columns = [
        "vehicle_id", "simulator_version", "age_years", "battery_chemistry",
        "battery_capacity_kwh", "consumption_kwh_100km", "odometer_true_km",
        "dc_fast_charge_pct_true", "charging_sessions_estimated", "climate_true",
        "equivalent_full_cycles", "calendar_fade_pct", "cycle_fade_pct",
        "climate_fade_pct", "fault_fade_pct", "fade_multiplier", "hidden_offset_pct", "total_fade_pct", "true_soh_pct",
        "measured_soh_noise_sigma_pct", "label_is_synthetic", "profile_json",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        for row in records:
            flat = {k: row.get(k) for k in columns if k != "profile_json"}
            flat["profile_json"] = json.dumps(row["profile"], ensure_ascii=False, separators=(",", ":"))
            writer.writerow(flat)

    metadata = {
        "dataset_name": "VoltValue Synthetic EV Fleet",
        "rows": len(records),
        "seed": seed,
        "simulator_version": SIMULATOR_VERSION,
        "as_of_date": AS_OF.isoformat(),
        "label": "true_soh_pct",
        "label_definition": "Synthetic latent SoH computed from the documented calendar/cycle ageing equations; not a measured vehicle value.",
        "missingness": "Selected BatteryProfile fields are randomly set to null to simulate incomplete documents. Measured SoH exists for ~42% of vehicles.",
        "hidden_variation": f"Total fade is multiplied by a log-normal factor (sigma={LATENT_FADE_SIGMA}) and a hidden offset (sd={HIDDEN_OFFSET_SD_PCT} pts) is added, so labels are not an exact function of the visible fields.",
        "files": [jsonl_path.name, csv_path.name],
    }
    (out_dir / "fleet_metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--n", type=int, default=5000, help="number of synthetic vehicles")
    parser.add_argument("--seed", type=int, default=20261207)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    if args.n < 1:
        parser.error("--n must be >= 1")
    records = generate_dataset(args.n, args.seed)
    write_dataset(records, args.out, args.seed)
    soh = [r["true_soh_pct"] for r in records]
    print(f"Generated {len(records):,} synthetic vehicles in {args.out}")
    print(f"Label: true_soh_pct | min={min(soh):.1f}% max={max(soh):.1f}% mean={np.mean(soh):.1f}%")
    print("WARNING: labels are simulator ground truth, not measured fleet data.")


if __name__ == "__main__":
    main()
