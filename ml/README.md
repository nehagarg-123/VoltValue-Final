# ml/

- `simulate_fleet.py`: generates a labelled synthetic fleet into `../data/generated/`.
- `vehicle_specs.py`: reference specs (capacity, chemistry, warranty, base value) for six Indian EVs and the
  semi-empirical ageing curve (calendar ~ sqrt(age) + cycle ~ equivalent full cycles). Values are illustrative.
- `features.py` (v2): observed vehicle state -> feature vector; measured SoH is **not** a feature (it is fused later).
- `train.py` (v2, run `python -m ml.train` from the repo root, ~75 s): monotone Huber LightGBM centre model,
  P10/P90 quantile models on out-of-fold residuals, imputation statistics, conformal scale calibrated on
  natural and basic-evidence regimes, per-tier hold-out evaluation, monotonicity check. Writes `artifacts/`.
- `engine.py`: runtime estimate: multiple imputation, mixture quantiles, measured-SoH fusion with conflict check,
  OOD widening, drivers, peer benchmark, projection, value of information, evidence tier.
- `predict.py`: loads and caches the bundle; `estimate_profile(profile)`.

Everything is trained on synthetic data. Treat reported accuracy as calibration against the simulator, not
real-world accuracy. The input contract is `backend/app/schemas.py::BatteryProfile`.
