"""Load the trained SoH engine bundle and run it (public API used by the backend)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import joblib

from .engine import estimate

ROOT = Path(__file__).resolve().parents[1]
MODEL_PATH = ROOT / "ml/artifacts/soh_quantile_bundle.joblib"
REQUIRED_KEYS = {"models", "conformal_scale", "imputation", "measurement_sigma", "envelope", "model_version", "training_as_of"}


class ModelNotReadyError(RuntimeError):
    """Raised when the trained model artifact is unavailable or outdated."""


def load_bundle(path: Path = MODEL_PATH) -> dict:
    if not path.exists():
        raise ModelNotReadyError(f"Model artifact not found at {path}. Run: python -m ml.train")
    bundle = joblib.load(path)
    missing = REQUIRED_KEYS - bundle.keys()
    if missing:
        raise ModelNotReadyError(
            f"Model bundle is outdated (missing {sorted(missing)}). Retrain with: python -m ml.train"
        )
    return bundle


@lru_cache(maxsize=1)
def cached_bundle() -> dict:
    return load_bundle()


def estimate_profile(profile: dict, bundle: dict | None = None) -> dict:
    """Estimate battery SoH with a calibrated P10/P50/P90 range, explanations and context."""
    return estimate(profile, bundle or cached_bundle())
