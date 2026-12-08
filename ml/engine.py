"""VoltValue battery intelligence engine (v2).

Pipeline for one BatteryProfile:
1. Usage prior   - monotonic LightGBM quantile models predict SoH from age, mileage, energy throughput,
                   charging, climate and faults. Missing inputs are handled by multiple imputation from
                   the training fleet, so unknown data widens the range instead of being guessed.
2. Calibration   - a split-conformal scale factor (fitted on held-out data with realistic missingness)
                   stretches the interval so ~80% of true values fall inside P10-P90.
3. Fusion        - a measured SoH (diagnostic report) is combined with the usage prior by a Bayesian
                   precision-weighted update. A measurement that disagrees strongly with the usage
                   evidence is flagged as an evidence conflict and the range is widened to cover both.
4. Guard rails   - out-of-distribution inputs (beyond the training envelope) widen the range and cap
                   confidence.
5. Context       - peer benchmark (same model/age/mileage), physics-based degradation projection,
                   value-of-information for a battery test, and grouped, human-readable explanations.

All numbers are produced by a model trained on SYNTHETIC simulator data; see the model card.
"""
from __future__ import annotations

import math
import zlib
import json
from datetime import date
from typing import Any

import numpy as np
from scipy.special import ndtr

from .features import (
    CHEMISTRIES,
    CLIMATES,
    FEATURE_NAMES,
    MODELS,
    observed_state,
    state_to_vector,
)
from .vehicle_specs import (
    DEFAULT_CONSUMPTION_KWH_100KM,
    VEHICLES,
    model_from_capacity,
    reference_fade_pct,
    spec_for,
)

Z80 = 1.2815515655446004  # standard-normal quantile for 90% (P10/P90 of a normal)
N_DRAWS = 64
CONFLICT_Z = 2.5
OOD_WIDEN = 1.5
SYNTHETIC_WARNING = (
    "Development model trained on synthetic data only; not validated for real-world trade-in decisions."
)

FIELD_LABELS = {
    "model": "Vehicle model",
    "battery_capacity_kwh": "Pack capacity",
    "battery_chemistry": "Cell chemistry",
    "age_years": "Registration date (age)",
    "odometer_km": "Odometer",
    "dc_fast_charge_pct": "DC fast-charge share",
    "climate": "Operating climate",
}


# --------------------------------------------------------------------------------------------
# Imputation
# --------------------------------------------------------------------------------------------
def _choice(rng: np.random.Generator, freq: dict[str, float]) -> str:
    keys = list(freq)
    p = np.array([freq[k] for k in keys], dtype=float)
    return str(rng.choice(keys, p=p / p.sum()))


def sample_states(obs: dict[str, Any], imp: dict[str, Any], n: int, rng: np.random.Generator) -> tuple[list[dict], list[str]]:
    """Return n complete states consistent with what is observed, plus the list of imputed fields."""
    missing = [f for f in ("model", "battery_capacity_kwh", "battery_chemistry", "age_years", "odometer_km", "dc_fast_charge_pct", "climate") if obs.get(f) is None]
    if not missing:
        return [dict(obs)], []

    annual = np.asarray(imp["annual_km"], dtype=float)
    ages = np.asarray(imp["age_years"], dtype=float)
    dcs = np.asarray(imp["dc_fast_charge_pct"], dtype=float)
    states = []
    for _ in range(n):
        s = dict(obs)
        if s["model"] is None:
            s["model"] = model_from_capacity(s["battery_capacity_kwh"]) or (
                _choice(rng, imp["model_freq"]) if s["battery_capacity_kwh"] is None else "other"
            )
        spec = spec_for(s["model"])
        if s["battery_capacity_kwh"] is None:
            s["battery_capacity_kwh"] = spec["capacity_kwh"] if spec else float(rng.choice([v["capacity_kwh"] for v in VEHICLES.values()]))
        if s["battery_chemistry"] is None:
            s["battery_chemistry"] = spec["chemistry"] if spec else _choice(rng, {"LFP": 0.5, "NMC": 0.5})
        a_km = float(rng.choice(annual))
        if s["age_years"] is None:
            if s["odometer_km"] is not None:
                s["age_years"] = float(np.clip(s["odometer_km"] / max(a_km, 1000.0), 0.3, 12.0))
            else:
                s["age_years"] = float(rng.choice(ages))
        if s["odometer_km"] is None:
            s["odometer_km"] = float(max(300.0, s["age_years"] * a_km))
        if s["dc_fast_charge_pct"] is None:
            s["dc_fast_charge_pct"] = float(rng.choice(dcs))
        if s["climate"] is None:
            s["climate"] = _choice(rng, imp["climate_freq"])
        states.append(s)
    return states, missing


# --------------------------------------------------------------------------------------------
# Quantile mixture
# --------------------------------------------------------------------------------------------
def _draw_quantiles(bundle: dict, X: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    m = bundle["models"]
    center = m["center"].predict(X)
    lo = np.minimum(m["resid_p10"].predict(X), -0.05)
    hi = np.maximum(m["resid_p90"].predict(X), 0.05)
    return center + lo, center, center + hi


def mixture_quantiles(p10: np.ndarray, p50: np.ndarray, p90: np.ndarray, probs=(0.1, 0.5, 0.9)) -> list[float]:
    """Quantiles of an equal-weight mixture of two-piece normals matching each draw's P10/P50/P90."""
    p10, p50, p90 = (np.asarray(v, dtype=float) for v in (p10, p50, p90))
    if p10.size == 1:
        return [float(p10[0]), float(p50[0]), float(p90[0])]
    sl = np.maximum((p50 - p10) / Z80, 0.05)
    sr = np.maximum((p90 - p50) / Z80, 0.05)
    grid = np.linspace(float((p50 - 4 * sl).min()), float((p50 + 4 * sr).max()), 800)
    d = grid[None, :] - p50[:, None]
    cdf = np.where(d < 0, ndtr(d / sl[:, None]), ndtr(d / sr[:, None])).mean(axis=0)
    return [float(np.interp(p, cdf, grid)) for p in probs]


def apply_scale(q: list[float], scale: float) -> list[float]:
    lo, mid, hi = q
    return [mid - scale * (mid - lo), mid, mid + scale * (hi - mid)]


def usage_prior(bundle: dict, obs: dict[str, Any], seed: int = 7, n_draws: int = N_DRAWS) -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    states, imputed = sample_states(obs, bundle["imputation"], n_draws, rng)
    X = np.asarray([state_to_vector(s) for s in states], dtype=float)
    p10, p50, p90 = _draw_quantiles(bundle, X)
    q = apply_scale(mixture_quantiles(p10, p50, p90), float(bundle["conformal_scale"]))
    return {"p10": q[0], "p50": q[1], "p90": q[2], "imputed_fields": imputed, "X": X, "states": states}


# --------------------------------------------------------------------------------------------
# Fusion with a measured SoH
# --------------------------------------------------------------------------------------------
def fuse_measurement(prior: dict[str, float], measured: float, sigma_m: float) -> dict[str, Any]:
    p10, p50, p90 = prior["p10"], prior["p50"], prior["p90"]
    sigma_p = max(((p50 - p10) if measured < p50 else (p90 - p50)) / Z80, 0.1)
    z = (measured - p50) / math.sqrt(sigma_p**2 + sigma_m**2)
    conflict = abs(z) > CONFLICT_Z
    sm = sigma_m * max(1.0, abs(z) / 2.0) if conflict else sigma_m
    weight = sigma_p**2 / (sigma_p**2 + sm**2)
    mu = p50 + weight * (measured - p50)
    s_post = math.sqrt(1.0 / (1.0 / sigma_p**2 + 1.0 / sm**2))
    lo, hi = mu - Z80 * s_post, mu + Z80 * s_post
    if conflict:  # conflicting evidence: cover both hypotheses honestly
        lo = min(lo, p10, measured - Z80 * sm)
        hi = max(hi, p90, measured + Z80 * sm)
    return {
        "p10": lo, "p50": mu, "p90": hi,
        "measurement_weight": round(weight, 3),
        "z_score": round(z, 2),
        "conflict": conflict,
        "effective_sigma": round(sm, 2),
    }


# --------------------------------------------------------------------------------------------
# Explanations
# --------------------------------------------------------------------------------------------
GROUPS = [
    ("age", "Vehicle age", lambda n: n == "age_years"),
    ("usage", "Distance & energy throughput", lambda n: n in ("odometer_km", "equivalent_full_cycles")),
    ("fast_charge", "DC fast charging", lambda n: n == "dc_fast_charge_pct"),
    ("vehicle", "Vehicle & pack type", lambda n: n == "battery_capacity_kwh" or n.startswith("model=") or n.startswith("battery_chemistry=")),
    ("climate", "Operating climate", lambda n: n.startswith("climate=")),
    ("faults", "Battery fault codes", lambda n: n.startswith("fault_")),
]
GROUP_FIELDS = {
    "age": ["age_years"], "usage": ["odometer_km"], "fast_charge": ["dc_fast_charge_pct"],
    "vehicle": ["model", "battery_capacity_kwh", "battery_chemistry"], "climate": ["climate"], "faults": [],
}


def _value_text(key: str, obs: dict[str, Any], states: list[dict]) -> str:
    s = obs
    if key == "age":
        return f"{s['age_years']:.1f} yrs" if s["age_years"] is not None else "unknown"
    if key == "usage":
        if s["odometer_km"] is None:
            return "unknown"
        st = states[0]
        spec = spec_for(st["model"])
        cons = spec["consumption_kwh_100km"] if spec else DEFAULT_CONSUMPTION_KWH_100KM
        efc = st["odometer_km"] * cons / 100.0 / st["battery_capacity_kwh"] if s["battery_capacity_kwh"] else None
        txt = f"{int(s['odometer_km']):,} km"
        return txt + (f" · ~{efc:.0f} full cycles" if efc else "")
    if key == "fast_charge":
        return f"{s['dc_fast_charge_pct']:.0f}% of sessions" if s["dc_fast_charge_pct"] is not None else "unknown"
    if key == "vehicle":
        parts = []
        spec = spec_for(s["model"])
        parts.append(spec["display"] if spec else (s["model"] or "model unknown"))
        if s["battery_chemistry"]:
            parts.append(s["battery_chemistry"])
        if s["battery_capacity_kwh"]:
            parts.append(f"{s['battery_capacity_kwh']:g} kWh")
        return " · ".join(parts)
    if key == "climate":
        return s["climate"] or "unknown"
    if key == "faults":
        n = int(sum(s["faults"].values()))
        cats = [k for k, v in s["faults"].items() if v]
        return "none reported" if n == 0 else f"{n} ({', '.join(cats)})"
    return ""


def explain(bundle: dict, prior: dict[str, Any], obs: dict[str, Any]) -> tuple[float, list[dict]]:
    contrib = np.asarray(bundle["models"]["center"].booster_.predict(prior["X"], pred_contrib=True)).mean(axis=0)
    baseline = float(contrib[-1])
    names = FEATURE_NAMES
    drivers = []
    for key, label, match in GROUPS:
        value = float(sum(contrib[i] for i, n in enumerate(names) if match(n)))
        observed = all(obs.get(f) is not None for f in GROUP_FIELDS[key])
        drivers.append({
            "feature": key,
            "label": label,
            "value_text": _value_text(key, obs, prior["states"]),
            "contribution": round(value, 3),
            "direction": "increases_soh_estimate" if value > 0 else "decreases_soh_estimate",
            "observed": observed,
            "kind": "usage_model",
        })
    drivers.sort(key=lambda d: abs(d["contribution"]), reverse=True)
    return baseline, drivers


# --------------------------------------------------------------------------------------------
# Degradation projection (physics reference curve scaled to this pack)
# --------------------------------------------------------------------------------------------
def project(obs: dict[str, Any], prior_states: list[dict], q: tuple[float, float, float], imp: dict[str, Any], years: float = 6.0) -> dict[str, Any]:
    ref_state = prior_states[0] if len(prior_states) == 1 else None
    def pick(field, default):
        if obs.get(field) is not None:
            return obs[field]
        if ref_state is not None:
            return ref_state[field]
        vals = [s[field] for s in prior_states]
        if isinstance(vals[0], str):
            return max(set(vals), key=vals.count)
        return float(np.median(vals))
    age = float(pick("age_years", 3.0))
    odo = float(pick("odometer_km", 40000.0))
    model = pick("model", "other")
    spec = spec_for(model)
    capacity = float(pick("battery_capacity_kwh", spec["capacity_kwh"] if spec else 40.0))
    chem = pick("battery_chemistry", spec["chemistry"] if spec else None)
    dc = float(pick("dc_fast_charge_pct", 15.0))
    climate = pick("climate", "moderate")
    cons = spec["consumption_kwh_100km"] if spec else DEFAULT_CONSUMPTION_KWH_100KM
    annual_km = odo / age if (obs.get("age_years") and obs.get("odometer_km") and age >= 0.5) else float(np.median(imp["annual_km"]))
    annual_km = float(np.clip(annual_km, 2000, 60000))

    fade_now = reference_fade_pct(age, odo, capacity, cons, chem, dc, climate)
    ref_ok = fade_now >= 0.75
    ks = [float(np.clip((100.0 - v) / fade_now, 0.3, 3.0)) if ref_ok else 1.0 for v in q]  # p10, p50, p90
    points = []
    for t in np.arange(0.0, years + 0.01, 0.5):
        fade_t = reference_fade_pct(age + t, odo + annual_km * t, capacity, cons, chem, dc, climate)
        if ref_ok:
            vals = [100.0 - k * fade_t for k in ks]
        else:  # very young pack: anchor on current estimate, add reference fade increments
            vals = [v - (fade_t - fade_now) for v in q]
        points.append({
            "years_from_now": round(float(t), 1),
            "age_years": round(age + float(t), 2),
            "odometer_km": int(odo + annual_km * t),
            "soh_p10": round(float(np.clip(vals[0], 0, 100)), 2),
            "soh_p50": round(float(np.clip(vals[1], 0, 100)), 2),
            "soh_p90": round(float(np.clip(vals[2], 0, 100)), 2),
        })
    rate = (100.0 - q[1]) / age if age >= 0.5 else None
    return {
        "points": points,
        "annual_km_assumed": int(annual_km),
        "annual_km_source": "vehicle history" if (obs.get("age_years") and obs.get("odometer_km")) else "fleet median (assumed)",
        "age_years": round(age, 2),
        "odometer_km": int(odo),
        "fade_rate_pts_per_year": round(rate, 2) if rate is not None else None,
        "relative_to_reference_curve": round(ks[1], 2) if ref_ok else None,
        "reference_fade_pct_now": round(fade_now, 2),
        "method": "Semi-empirical reference curve (calendar ~ sqrt(age) + cycle ~ energy throughput), scaled to this pack's estimated fade.",
    }


# --------------------------------------------------------------------------------------------
# Evidence & guard rails
# --------------------------------------------------------------------------------------------
def evidence_tier(obs: dict[str, Any], measured: float | None) -> dict[str, Any]:
    key = ["model", "battery_capacity_kwh", "battery_chemistry", "age_years", "odometer_km", "dc_fast_charge_pct", "climate"]
    present = [k for k in key if obs.get(k) is not None]
    completeness = (len(present) + (1 if measured is not None else 0)) / (len(key) + 1)
    if measured is not None:
        tier, label = "A", "Measured SoH + usage records"
    elif obs.get("age_years") is not None and obs.get("odometer_km") is not None and any(obs.get(k) is not None for k in ("dc_fast_charge_pct", "climate")):
        tier, label = "B", "Usage & service records, no measured SoH"
    else:
        tier, label = "C", "Basic vehicle data only"
    return {"tier": tier, "label": label, "data_completeness_pct": round(100 * completeness),
            "missing_fields": [FIELD_LABELS[k] for k in key if k not in present]}


def ood_checks(obs: dict[str, Any], bundle: dict) -> list[str]:
    env = bundle["envelope"]
    reasons = []
    if obs["age_years"] is not None and obs["age_years"] > env["age_max"] + 0.5:
        reasons.append(f"Vehicle age {obs['age_years']:.1f} yrs exceeds the training range (max {env['age_max']:.1f} yrs)")
    if obs["odometer_km"] is not None and obs["odometer_km"] > env["odometer_p995"]:
        reasons.append(f"Odometer {int(obs['odometer_km']):,} km is above 99.5% of training vehicles")
    if obs["age_years"] and obs["odometer_km"] and obs["age_years"] >= 0.5:
        akm = obs["odometer_km"] / obs["age_years"]
        if akm > env["annual_km_p995"]:
            reasons.append(f"Usage of {int(akm):,} km/year is above the training envelope (commercial/fleet use?)")
    if obs["model"] is not None and obs["model"] not in VEHICLES:
        reasons.append("Vehicle model is not one of the trained models; estimate relies on generic behaviour")
    if obs["battery_chemistry"] == "OTHER":
        reasons.append("Cell chemistry is not LFP/NMC; reference coefficients are approximate")
    return reasons


def confidence_from_width(width: float) -> tuple[str, int]:
    score = int(round(100 * math.exp(-max(width, 0.0) / 14.0)))
    label = "high" if width <= 5 else "medium" if width <= 10 else "low"
    return label, score


def _seed_for(obs: dict[str, Any]) -> int:
    return zlib.crc32(json.dumps(obs, sort_keys=True, default=str).encode()) & 0xFFFFFFFF


# --------------------------------------------------------------------------------------------
# Public entry point
# --------------------------------------------------------------------------------------------
def estimate(profile: dict[str, Any], bundle: dict, as_of: date | None = None) -> dict[str, Any]:
    as_of = as_of or date.today()
    obs = observed_state(profile, as_of)
    measured = profile.get("measured_soh_pct")
    measured = float(measured) if measured is not None else None
    seed = _seed_for(obs)

    prior = usage_prior(bundle, obs, seed=seed)
    baseline, drivers = explain(bundle, prior, obs)
    prior_q = {"p10": prior["p10"], "p50": prior["p50"], "p90": prior["p90"]}

    fusion = None
    if measured is not None:
        fusion = fuse_measurement(prior_q, measured, float(bundle["measurement_sigma"]))
        q = [fusion["p10"], fusion["p50"], fusion["p90"]]
        drivers.insert(0, {
            "feature": "measured_soh",
            "label": "Measured SoH (diagnostic report)",
            "value_text": f"{measured:.1f}% · weighted {round(100 * fusion['measurement_weight'])}%",
            "contribution": round(fusion["p50"] - prior["p50"], 3),
            "direction": "increases_soh_estimate" if fusion["p50"] >= prior["p50"] else "decreases_soh_estimate",
            "observed": True,
            "kind": "measurement",
        })
    else:
        q = [prior["p10"], prior["p50"], prior["p90"]]

    ood = ood_checks(obs, bundle)
    if ood:
        q = apply_scale(q, OOD_WIDEN)
    q = [float(np.clip(v, 0, 100)) for v in q]
    q = sorted(q)
    p10, p50, p90 = q
    width = p90 - p10
    confidence, score = confidence_from_width(width)
    if ood or (fusion and fusion["conflict"]):
        confidence, score = "low", min(score, 35)

    # Peer benchmark: same model, age and mileage; all other usage unknown (= the market average).
    peer_obs = {**obs, "dc_fast_charge_pct": None, "climate": None, "faults": {k: 0.0 for k in obs["faults"]}}
    if peer_obs["model"] in VEHICLES:
        peer_obs["battery_chemistry"] = None
        peer_obs["battery_capacity_kwh"] = None
    peer = usage_prior(bundle, peer_obs, seed=seed ^ 0x5A5A)
    peer_sigma = max((peer["p90"] - peer["p10"]) / (2 * Z80), 0.3)
    delta = p50 - peer["p50"]
    percentile = int(round(100 * float(ndtr(delta / peer_sigma))))

    # Value of information: expected range if a measured SoH test were obtained now.
    what_if = None
    if measured is None:
        sp = max((prior["p90"] - prior["p10"]) / (2 * Z80), 0.1)
        sm = float(bundle["measurement_sigma"])
        s_post = math.sqrt(1.0 / (1.0 / sp**2 + 1.0 / sm**2))
        what_if = {"expected_width_pct_points": round(2 * Z80 * s_post, 2),
                   "expected_downside_pct_points": round(Z80 * s_post, 2),
                   "current_width_pct_points": round(width, 2)}

    tier = evidence_tier(obs, measured)
    projection = project(obs, prior["states"], (p10, p50, p90), bundle["imputation"])

    return {
        "soh_p10": round(p10, 2),
        "soh_p50": round(p50, 2),
        "soh_p90": round(p90, 2),
        "interval_width_pct_points": round(width, 2),
        "confidence": confidence,
        "confidence_score": score,
        "evidence": tier,
        "usage_prior": {k: round(v, 2) for k, v in prior_q.items()},
        "measurement": None if measured is None else {"measured_soh_pct": measured, **{k: v for k, v in fusion.items() if k not in ("p10", "p50", "p90")}},
        "imputed_fields": [FIELD_LABELS[f] for f in prior["imputed_fields"]],
        "out_of_distribution": ood,
        "baseline_soh": round(baseline, 2),
        "drivers": drivers,
        "peer_benchmark": {
            "expected_soh_p50": round(peer["p50"], 2),
            "expected_soh_p10": round(peer["p10"], 2),
            "expected_soh_p90": round(peer["p90"], 2),
            "delta_pct_points": round(delta, 2),
            "percentile": max(1, min(99, percentile)),
            "definition": "Expected SoH for the same model, age and mileage with average charging, climate and no faults.",
        },
        "what_if_measured": what_if,
        "projection": projection,
        "model_version": bundle["model_version"],
        "training_as_of": bundle["training_as_of"],
        "synthetic_model_warning": SYNTHETIC_WARNING,
    }
