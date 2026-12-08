"""Single source of vehicle reference data shared by the simulator, the SoH engine and pricing.

IMPORTANT: these are ILLUSTRATIVE reference values for the supported demo models. They are
not verified OEM specifications. Replace them with OEM/catalogue data before real use.
"""
from __future__ import annotations

VEHICLES: dict[str, dict] = {
    "nexon": {"display": "Tata Nexon EV", "capacity_kwh": 40.5, "chemistry": "LFP", "consumption_kwh_100km": 16.0, "base_value_inr": 1_050_000},
    "zs": {"display": "MG ZS EV", "capacity_kwh": 50.3, "chemistry": "NMC", "consumption_kwh_100km": 17.5, "base_value_inr": 1_450_000},
    "kona": {"display": "Hyundai Kona Electric", "capacity_kwh": 39.2, "chemistry": "NMC", "consumption_kwh_100km": 15.5, "base_value_inr": 1_250_000},
    "tiago": {"display": "Tata Tiago EV", "capacity_kwh": 24.0, "chemistry": "LFP", "consumption_kwh_100km": 13.0, "base_value_inr": 650_000},
    "comet": {"display": "MG Comet EV", "capacity_kwh": 17.3, "chemistry": "LFP", "consumption_kwh_100km": 10.5, "base_value_inr": 550_000},
    "atto3": {"display": "BYD Atto 3", "capacity_kwh": 60.5, "chemistry": "LFP", "consumption_kwh_100km": 17.0, "base_value_inr": 1_850_000},
}

DEFAULT_CONSUMPTION_KWH_100KM = 15.5

# Semi-empirical ageing coefficients (calendar fade ~ sqrt(t) + linear term; cycle fade ~ equivalent
# full cycles). These are the same synthetic calibration knobs used by ml/simulate_fleet.py. With
# typical Indian usage they give ~1.6-2.2 SoH points/year, in line with the published Geotab fleet
# anchors in data/reference_curves.csv (context only, not an independent validation).
CHEMISTRY_COEFFICIENTS = {
    "LFP": {"calendar_sqrt": 1.05, "calendar_linear": 0.22, "cycle_linear": 0.0090},
    "NMC": {"calendar_sqrt": 1.22, "calendar_linear": 0.24, "cycle_linear": 0.0105},
}
# Unknown/other chemistries use the more conservative (faster-fading) NMC coefficients.
CHEMISTRY_FALLBACK = "NMC"
CLIMATE_FADE_PER_YEAR = {"hot": 0.40, "moderate": 0.0, "cool": -0.10}


def spec_for(model: str | None) -> dict | None:
    return VEHICLES.get(str(model)) if model else None


def model_from_capacity(capacity_kwh: float | None, tolerance_kwh: float = 0.6) -> str | None:
    """Return the only supported model whose nominal capacity matches, if exactly one does."""
    if capacity_kwh is None:
        return None
    hits = [m for m, s in VEHICLES.items() if abs(s["capacity_kwh"] - float(capacity_kwh)) <= tolerance_kwh]
    return hits[0] if len(hits) == 1 else None


def equivalent_full_cycles(odometer_km: float, capacity_kwh: float, consumption_kwh_100km: float) -> float:
    """Energy throughput expressed as full pack cycles: km x kWh/km / pack kWh."""
    if capacity_kwh <= 0:
        return 0.0
    return max(0.0, odometer_km) * consumption_kwh_100km / 100.0 / capacity_kwh


def reference_fade_pct(
    age_years: float,
    odometer_km: float,
    capacity_kwh: float,
    consumption_kwh_100km: float,
    chemistry: str | None,
    dc_fast_charge_pct: float,
    climate: str | None,
) -> float:
    """Reference-curve capacity fade (SoH points lost) for an average pack with this usage, excluding faults."""
    import math

    c = CHEMISTRY_COEFFICIENTS.get(str(chemistry or "").upper(), CHEMISTRY_COEFFICIENTS[CHEMISTRY_FALLBACK])
    age = max(0.0, age_years)
    efc = equivalent_full_cycles(odometer_km, capacity_kwh, consumption_kwh_100km)
    calendar = c["calendar_sqrt"] * math.sqrt(age) + c["calendar_linear"] * age
    fast_factor = 1.0 + 0.60 * (max(0.0, min(100.0, dc_fast_charge_pct)) / 100.0)
    cycle = (c["cycle_linear"] * efc + 0.08 * math.sqrt(efc)) * fast_factor
    climate_fade = CLIMATE_FADE_PER_YEAR.get(str(climate or "moderate"), 0.0) * age
    return max(0.0, calendar + cycle + climate_fade)
