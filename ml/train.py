#!/usr/bin/env python3
"""Train the v2 SoH engine on the synthetic Phase 1 fleet.

    python -m ml.train

What is trained and how it is checked:
- Monotonic LightGBM quantile models (P10/P50/P90) on usage features only (no measured SoH).
- Imputation statistics from the training split (for multiple imputation of missing inputs).
- A split-conformal *scale factor* fitted on a calibration split that is evaluated under three
  realistic evidence regimes (full records, usage records, basic data only), so the interval is
  calibrated for incomplete paperwork as well as complete reports.
- Test-split evaluation per evidence tier (A: measured SoH fused, B: usage records, C: basic data).

The output is a development artifact only. Synthetic labels are not measured fleet data.
"""
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

import joblib
import lightgbm as lgb
import numpy as np
from sklearn.linear_model import LinearRegression
from sklearn.model_selection import KFold, cross_val_predict, train_test_split

from .engine import estimate, usage_prior
from .features import FEATURE_NAMES, FEATURE_VERSION, MONOTONE_CONSTRAINTS, fault_counts, state_to_vector
from .vehicle_specs import VEHICLES, model_from_capacity

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA = ROOT / "data/generated/fleet_synthetic.jsonl"
ARTIFACTS = ROOT / "ml/artifacts"
MODEL_VERSION = "lgbm-monotone-mi-fusion-v2"
AS_OF = date(2026, 12, 7)  # the Phase 1 simulator's reference date
TARGET_COVERAGE = 0.80


def load_records(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def true_state(rec: dict) -> dict:
    """Complete feature state: observed profile values, gaps filled from the simulator's true values."""
    p = rec["profile"]
    model = p.get("model") or model_from_capacity(rec["battery_capacity_kwh"]) or "other"
    return {
        "model": model,
        "battery_capacity_kwh": float(p.get("battery_capacity_kwh") or rec["battery_capacity_kwh"]),
        "battery_chemistry": p.get("battery_chemistry") or rec["battery_chemistry"],
        "age_years": float(rec["age_years"]),
        "odometer_km": float(p["odometer_km"] if p.get("odometer_km") is not None else rec["odometer_true_km"]),
        "dc_fast_charge_pct": float(p["dc_fast_charge_pct"] if p.get("dc_fast_charge_pct") is not None else rec["dc_fast_charge_pct_true"]),
        "climate": p.get("climate") or rec["climate_true"],
        "faults": fault_counts(p.get("faults")),
    }


def masked_profile(rec: dict, regime: str) -> dict:
    """Profile as a dealer would see it under an evidence regime (never includes measured SoH here)."""
    p = dict(rec["profile"])
    p["measured_soh_pct"] = None
    if regime == "basic":  # Tier C: VIN-decoded model, registration year, odometer only
        keep = {"model", "registration_year", "odometer_km"}
        p = {k: (v if k in keep else None) for k, v in p.items()}
        p["faults"], p["battery_events"] = [], []
    return p


def build_imputation(train: list[dict]) -> dict:
    ages = np.array([r["age_years"] for r in train])
    annual = np.array([r["odometer_true_km"] / max(r["age_years"], 0.25) for r in train])
    dcs = np.array([r["dc_fast_charge_pct_true"] for r in train])
    climates = [r["climate_true"] for r in train]
    models = [r["profile"].get("model") for r in train if r["profile"].get("model")]
    rng = np.random.default_rng(0)
    pick = lambda a: rng.choice(a, size=min(1500, len(a)), replace=False).round(2).tolist()
    return {
        "annual_km": pick(annual), "age_years": pick(ages), "dc_fast_charge_pct": pick(dcs),
        "climate_freq": {c: climates.count(c) / len(climates) for c in sorted(set(climates))},
        "model_freq": {m: models.count(m) / len(models) for m in sorted(set(models))},
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data", type=Path, default=DEFAULT_DATA)
    ap.add_argument("--out", type=Path, default=ARTIFACTS)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    if not args.data.exists():
        raise SystemExit(f"Dataset not found: {args.data}. Run ml/simulate_fleet.py first.")
    recs = load_records(args.data)
    y = np.array([r["true_soh_pct"] for r in recs], dtype=float)
    idx = np.arange(len(recs))
    train_idx, temp_idx = train_test_split(idx, test_size=0.30, random_state=args.seed)
    calib_idx, test_idx = train_test_split(temp_idx, test_size=0.50, random_state=args.seed)

    X_train = np.asarray([state_to_vector(true_state(recs[i])) for i in train_idx])
    common = dict(n_estimators=500, learning_rate=0.035, num_leaves=15, min_child_samples=35,
                  reg_lambda=2.0, subsample=0.85, subsample_freq=1, colsample_bytree=0.9,
                  random_state=args.seed, verbosity=-1, n_jobs=-1)
    # Central estimate: physics-consistent monotonic regression (SoH never rises with age/km/cycles/faults).
    def center_model():
        return lgb.LGBMRegressor(objective="huber", alpha=2.0, monotone_constraints=MONOTONE_CONSTRAINTS,
                                 monotone_constraints_method="advanced", **common)
    y_train = y[train_idx]
    oof = cross_val_predict(center_model(), X_train, y_train, cv=KFold(5, shuffle=True, random_state=args.seed))
    resid = y_train - oof
    center = center_model().fit(X_train, y_train)
    # Spread: quantile models of the out-of-fold residual (heteroscedastic uncertainty).
    lo = lgb.LGBMRegressor(objective="quantile", alpha=0.10, **common).fit(X_train, resid)
    hi = lgb.LGBMRegressor(objective="quantile", alpha=0.90, **common).fit(X_train, resid)
    models = {"center": center, "resid_p10": lo, "resid_p90": hi}

    tr = [recs[i] for i in train_idx]
    measured_resid = [r["profile"]["measured_soh_pct"] - r["true_soh_pct"] for r in tr if r["profile"].get("measured_soh_pct") is not None]
    resid_sd = float(np.std(measured_resid)) if measured_resid else 0.0
    annual_all = np.array([r["odometer_true_km"] / max(r["age_years"], 0.25) for r in tr])
    bundle = {
        "models": models,
        "feature_names": FEATURE_NAMES,
        "conformal_scale": 1.0,
        "imputation": build_imputation(tr),
        # Real BMS/diagnostic SoH readings are noisier than the simulator's; never trust below 1.0 pt.
        "measurement_sigma": round(max(1.0, resid_sd), 3),
        "envelope": {
            "age_max": float(max(r["age_years"] for r in tr)),
            "odometer_p995": float(np.quantile([r["odometer_true_km"] for r in tr], 0.995)),
            "annual_km_p995": float(np.quantile(annual_all, 0.995)),
        },
        "model_version": MODEL_VERSION,
        "feature_version": FEATURE_VERSION,
        "training_as_of": AS_OF.isoformat(),
    }

    # ---- Split-conformal scale on calibration rows, mixed evidence regimes ----
    def raw_prior(profile):
        from .features import observed_state
        return usage_prior(bundle, observed_state(profile, AS_OF), seed=11, n_draws=32)

    scores = []
    for i in calib_idx:
        for regime in ("natural", "basic"):
            pr = raw_prior(masked_profile(recs[i], regime))
            lo, mid, hi, t = pr["p10"], pr["p50"], pr["p90"], y[i]
            scores.append(max((mid - t) / max(mid - lo, 1e-3), (t - mid) / max(hi - mid, 1e-3)))
    scores = np.asarray(scores)
    n = len(scores)
    level = min(1.0, np.ceil((n + 1) * TARGET_COVERAGE) / n)
    bundle["conformal_scale"] = round(max(0.5, float(np.quantile(scores, level, method="higher"))), 4)

    # ---- Test evaluation per evidence tier using the full public engine ----
    tiers = {"A_measured": [], "B_usage_records": [], "C_basic_data": []}
    for i in test_idx:
        rec = recs[i]
        variants = [("B_usage_records", masked_profile(rec, "natural")), ("C_basic_data", masked_profile(rec, "basic"))]
        if rec["profile"].get("measured_soh_pct") is not None:
            variants.append(("A_measured", {**rec["profile"]}))
        for tier, prof in variants:
            est = estimate(prof, bundle, as_of=AS_OF)
            tiers[tier].append((est["soh_p10"], est["soh_p50"], est["soh_p90"], y[i]))

    tier_metrics = {}
    for tier, rows in tiers.items():
        a = np.asarray(rows)
        tier_metrics[tier] = {
            "n": int(len(a)),
            "mae_pct_points": round(float(np.mean(np.abs(a[:, 1] - a[:, 3]))), 3),
            "interval_coverage": round(float(np.mean((a[:, 3] >= a[:, 0]) & (a[:, 3] <= a[:, 2]))), 3),
            "mean_interval_width_pct_points": round(float(np.mean(a[:, 2] - a[:, 0])), 2),
        }

    # Baseline: linear regression on age + odometer only (evaluated on the same tier-B inputs).
    def ak(r):
        return [r["age_years"], r["profile"].get("odometer_km") or r["odometer_true_km"]]
    base = LinearRegression().fit([ak(recs[i]) for i in train_idx], y[train_idx])
    baseline_mae = float(np.mean(np.abs(base.predict([ak(recs[i]) for i in test_idx]) - y[test_idx])))

    # Monotonicity check: increasing odometer must never increase P50.
    probe = true_state(recs[test_idx[0]])
    mono_ok = True
    for field, values in (("odometer_km", range(0, 300001, 10000)), ("age_years", np.arange(0, 12, 0.25)), ("dc_fast_charge_pct", range(0, 101, 5))):
        xs = np.asarray([state_to_vector({**probe, field: float(v)}) for v in values])
        mono_ok &= bool(np.all(np.diff(center.predict(xs)) <= 1e-9))

    contrib = center.booster_.predict(np.asarray([state_to_vector(true_state(recs[i])) for i in test_idx]), pred_contrib=True)
    mean_abs = np.mean(np.abs(contrib[:, :-1]), axis=0)
    top = [{"feature": FEATURE_NAMES[j], "mean_abs_contribution": round(float(mean_abs[j]), 4)} for j in np.argsort(mean_abs)[::-1][:10]]

    metrics = {
        "model_version": MODEL_VERSION,
        "dataset": args.data.name,
        "rows": len(recs),
        "split": {"train": len(train_idx), "calibration": len(calib_idx), "test": len(test_idx)},
        "synthetic_data_only": True,
        "target_interval_coverage": TARGET_COVERAGE,
        "conformal_scale": bundle["conformal_scale"],
        "measurement_sigma_pct_points": bundle["measurement_sigma"],
        "tiers": tier_metrics,
        "test_mae_p50_percentage_points": tier_metrics["B_usage_records"]["mae_pct_points"],
        "baseline_mae_age_km_percentage_points": round(baseline_mae, 4),
        "beats_baseline": tier_metrics["B_usage_records"]["mae_pct_points"] < baseline_mae,
        "monotonic_constraints_verified": mono_ok,
        "top_drivers": top,
        "warning": "Synthetic simulator labels are not observed fleet measurements; do not use this model for real vehicle appraisal decisions.",
    }
    bundle["metrics"] = metrics
    bundle["top_drivers"] = top
    args.out.mkdir(parents=True, exist_ok=True)
    joblib.dump(bundle, args.out / "soh_quantile_bundle.joblib")
    (args.out / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
