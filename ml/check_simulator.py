#!/usr/bin/env python3
"""Acceptance checks for the synthetic fleet. Run after ml/simulate_fleet.py.

Fails (exit 1) if the fleet would make Phase 3 metrics meaningless:
  - a model that sees every observed field should still have an irreducible error (not ~0)
  - measured SoH should exist for roughly 35-50% of vehicles
  - fleet-average annual fade should sit in a plausible band
Requires numpy, pandas, scikit-learn.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.model_selection import train_test_split

ROOT = Path(__file__).resolve().parents[1]
rows = [json.loads(l) for l in (ROOT / "data/generated/fleet_synthetic.jsonl").read_text().splitlines() if l.strip()]
df = pd.DataFrame([{**{k: v for k, v in r.items() if k != "profile"},
                    **{"p_" + k: v for k, v in r["profile"].items() if k not in ("faults", "battery_events")},
                    "nfaults": len(r["profile"]["faults"])} for r in rows])

ok = True
def check(name, cond, detail):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + " - " + detail)

meas = df.p_measured_soh_pct.notna().mean()
check("measured SoH coverage", 0.35 <= meas <= 0.50, f"{meas:.1%} of vehicles (target ~42%)")

d = df[df.age_years >= 1]
ann = (100 - d.true_soh_pct) / d.age_years
check("mean annual fade", 1.6 <= ann.mean() <= 2.6, f"{ann.mean():.2f} pts/yr (Geotab fleet averages: 1.8 in 2024, 2.3 in 2025/26)")
hot = ann[d.climate_true == "hot"].mean() - ann[d.climate_true == "moderate"].mean()
print(f"INFO hot minus moderate fade: {hot:.2f} pts/yr (set equal to Geotab's 0.4 by construction, not an independent check)")
hi, lo = ann[d.dc_fast_charge_pct_true >= 40].mean(), ann[d.dc_fast_charge_pct_true < 15].mean()
print(f"INFO high-DC (>=40%) vs low-DC (<15%) fade: {hi:.2f} vs {lo:.2f} pts/yr (Geotab cohorts differ by far more; they are confounded)")
check("floor clipping rare", (df.true_soh_pct <= 60.0).mean() < 0.01, f"{(df.true_soh_pct <= 60.0).mean():.2%} of vehicles at the 60% floor")

X = pd.DataFrame({
    "age": df.age_years, "odo": df.p_odometer_km, "dc": df.p_dc_fast_charge_pct,
    "clim": df.p_climate.map({"hot": 2, "moderate": 1, "cool": 0}),
    "cap": df.p_battery_capacity_kwh, "chem": df.p_battery_chemistry.map({"LFP": 0, "NMC": 1}),
    "nf": df.nfaults, "meas": df.p_measured_soh_pct,
})
y = df.true_soh_pct
for name, cols in (("with measured SoH", list(X.columns)), ("without measured SoH", [c for c in X.columns if c != "meas"])):
    Xa, Xb, ya, yb = train_test_split(X[cols], y, test_size=0.25, random_state=0)
    m = HistGradientBoostingRegressor(max_iter=300, random_state=0).fit(Xa, ya)
    mae = float(np.abs(m.predict(Xb) - yb).mean())
    print(f"INFO oracle-ish GBM {name}: held-out MAE {mae:.2f} SoH pts, R2 {m.score(Xb, yb):.3f}")
    if name == "without measured SoH":
        check("irreducible error exists", mae >= 1.0, f"MAE {mae:.2f} pts (before the fix it was 0.43)")
print("\nALL CHECKS PASSED" if ok else "\nCHECKS FAILED")
sys.exit(0 if ok else 1)
