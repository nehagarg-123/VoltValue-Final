"""Feature contract shared by training and API inference.

v2 design:
- The gradient-boosted model is a *usage model*: it predicts SoH from age, mileage, energy throughput,
  charging behaviour, climate and faults. Measured SoH is NOT a model feature; it is fused afterwards
  with an explicit Bayesian update (see ml/engine.py) so a direct measurement is never silently ignored.
- Every feature is numeric and complete at inference time. Missing profile fields are handled by
  multiple imputation in ml/engine.py, which widens the interval instead of guessing a single value.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from .vehicle_specs import DEFAULT_CONSUMPTION_KWH_100KM, VEHICLES, equivalent_full_cycles

FEATURE_VERSION = "battery-usage-features-v2"

MODELS = sorted(VEHICLES) + ["other"]
CHEMISTRIES = ["LFP", "NMC", "OTHER"]
CLIMATES = ["cool", "hot", "moderate"]

NUMERIC_FEATURES = [
    "age_years",
    "odometer_km",
    "equivalent_full_cycles",
    "dc_fast_charge_pct",
    "battery_capacity_kwh",
    "fault_thermal_count",
    "fault_imbalance_count",
    "fault_isolation_count",
    "fault_other_count",
]
FEATURE_NAMES = (
    NUMERIC_FEATURES
    + [f"model={m}" for m in MODELS]
    + [f"battery_chemistry={c}" for c in CHEMISTRIES]
    + [f"climate={c}" for c in CLIMATES]
)

# Physics-consistent monotonic constraints: more age, distance, cycles, fast charging or faults can
# never *raise* the predicted SoH. -1 = non-increasing, 0 = unconstrained.
MONOTONE_DECREASING = {
    "age_years", "odometer_km", "equivalent_full_cycles", "dc_fast_charge_pct",
    "fault_thermal_count", "fault_imbalance_count", "fault_isolation_count", "fault_other_count",
}
MONOTONE_CONSTRAINTS = [-1 if name in MONOTONE_DECREASING else 0 for name in FEATURE_NAMES]

# Fields the usage model needs. Missing ones are imputed (and widen the range).
IMPUTABLE_FIELDS = ["model", "battery_capacity_kwh", "battery_chemistry", "age_years", "odometer_km", "dc_fast_charge_pct", "climate"]


def age_from_registration(year: int | None, month: int | None, as_of: date) -> float | None:
    if year is None:
        return None
    months = (as_of.year - int(year)) * 12 + (as_of.month - int(month or 6))
    return max(0.0, months / 12.0)


def fault_counts(faults: list[Any] | None) -> dict[str, float]:
    counts = {"thermal": 0.0, "imbalance": 0.0, "isolation": 0.0, "other": 0.0}
    for f in faults or []:
        category = str((f or {}).get("category", "other") if isinstance(f, dict) else "other").lower()
        counts[category if category in counts else "other"] += 1.0
    return counts


def observed_state(profile: dict[str, Any], as_of: date) -> dict[str, Any]:
    """Normalise a BatteryProfile dict into the raw state the engine reasons about (None = unknown)."""
    model = profile.get("model")
    chem = profile.get("battery_chemistry")
    chem = str(chem).upper() if chem else None
    if chem not in (None, "LFP", "NMC"):
        chem = "OTHER"
    return {
        "model": str(model) if model else None,
        "battery_capacity_kwh": float(profile["battery_capacity_kwh"]) if profile.get("battery_capacity_kwh") is not None else None,
        "battery_chemistry": chem,
        "age_years": age_from_registration(profile.get("registration_year"), profile.get("registration_month"), as_of),
        "odometer_km": float(profile["odometer_km"]) if profile.get("odometer_km") is not None else None,
        "dc_fast_charge_pct": float(profile["dc_fast_charge_pct"]) if profile.get("dc_fast_charge_pct") is not None else None,
        "climate": str(profile["climate"]) if profile.get("climate") else None,
        "faults": fault_counts(profile.get("faults")),
    }


def state_to_vector(state: dict[str, Any]) -> list[float]:
    """Convert a *complete* state (no None values) into the model's feature vector."""
    model = state["model"] if state["model"] in VEHICLES else "other"
    spec = VEHICLES.get(model)
    consumption = spec["consumption_kwh_100km"] if spec else DEFAULT_CONSUMPTION_KWH_100KM
    efc = equivalent_full_cycles(state["odometer_km"], state["battery_capacity_kwh"], consumption)
    values = {
        "age_years": state["age_years"],
        "odometer_km": state["odometer_km"],
        "equivalent_full_cycles": efc,
        "dc_fast_charge_pct": state["dc_fast_charge_pct"],
        "battery_capacity_kwh": state["battery_capacity_kwh"],
        "fault_thermal_count": state["faults"]["thermal"],
        "fault_imbalance_count": state["faults"]["imbalance"],
        "fault_isolation_count": state["faults"]["isolation"],
        "fault_other_count": state["faults"]["other"],
    }
    vec = [float(values[n]) for n in NUMERIC_FEATURES]
    vec += [1.0 if model == m else 0.0 for m in MODELS]
    chem = state["battery_chemistry"] or "OTHER"
    vec += [1.0 if chem == c else 0.0 for c in CHEMISTRIES]
    vec += [1.0 if state["climate"] == c else 0.0 for c in CLIMATES]
    return vec


# Kept for backward compatibility with scripts that imported the v1 helper.
def profile_features(profile: dict[str, Any], as_of: date | None = None) -> dict[str, Any]:
    state = observed_state(profile, as_of or date.today())
    return {k: v for k, v in state.items() if k != "faults"} | {f"fault_{k}_count": v for k, v in state["faults"].items()}
