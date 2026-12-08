"""Stateless State-of-Health estimation endpoint."""
import sys
from pathlib import Path

from fastapi import APIRouter, HTTPException

from .schemas import BatteryProfile

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

router = APIRouter(tags=["estimation"])


@router.post("/estimate", summary="Estimate SoH (P10/P50/P90) with explanations from a BatteryProfile")
@router.post("/api/estimate", include_in_schema=False)
def estimate_soh(profile: BatteryProfile):
    try:
        from ml.predict import estimate_profile
        return estimate_profile(profile.model_dump(mode="json"))
    except (FileNotFoundError, RuntimeError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"SoH estimation failed: {exc}") from exc
