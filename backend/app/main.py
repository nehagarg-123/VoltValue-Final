import logging
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select, text
from sqlalchemy.orm import Session

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from . import models  # noqa: E402
from .appraisal_routes import router as appraisal_router  # noqa: E402
from .config import get_settings  # noqa: E402
from .db import ensure_schema, get_db  # noqa: E402
from .estimate_routes import router as estimate_router  # noqa: E402
from .extraction_routes import router as extraction_router  # noqa: E402
from .schemas import AppraisalCreate, AppraisalOut, BatteryProfile  # noqa: E402

log = logging.getLogger("voltvalue")


@asynccontextmanager
async def lifespan(_: FastAPI):
    added = ensure_schema()  # additive migration: new tables / nullable columns only
    if added:
        log.warning("Database schema upgraded, added columns: %s", ", ".join(added))
    yield


app = FastAPI(title="VoltValue API", version="2.0.0", lifespan=lifespan,
              description="EV trade-in battery intelligence: document extraction, calibrated SoH estimation and transparent valuation.")
app.include_router(extraction_router)
app.include_router(estimate_router)
app.include_router(appraisal_router)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_list,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def unhandled(_: Request, exc: Exception):
    log.exception("Unhandled error")
    return JSONResponse(status_code=500, content={"detail": "Internal server error. Check the backend logs."})


@app.get("/api/health")
def health(db: Session = Depends(get_db)):
    db.execute(text("select 1"))
    s = get_settings()
    model = {"ready": False}
    try:
        from ml.predict import cached_bundle
        b = cached_bundle()
        model = {"ready": True, "version": b["model_version"], "synthetic_only": True}
    except Exception as exc:  # report, don't crash the health check
        model = {"ready": False, "error": str(exc)[:200]}
    return {
        "status": "ok", "database": "ok", "gemini_key_set": bool(s.gemini_api_key), "gemini_model": s.gemini_model,
        "llm_mode": s.llm_mode,
        "extractors": ["rules"] + (["gemini"] if s.gemini_api_key and s.llm_mode != "off" else []),
        "model": model,
    }


@app.get("/api/profile-schema")
def profile_schema():
    return BatteryProfile.model_json_schema()


def _out(a: models.Appraisal) -> AppraisalOut:
    return AppraisalOut(id=a.id, label=a.label, status=a.status, profile=BatteryProfile(**(a.profile or {})))


@app.post("/api/appraisals", response_model=AppraisalOut, status_code=201)
def create_appraisal(body: AppraisalCreate, db: Session = Depends(get_db)):
    a = models.Appraisal(label=body.label, profile=body.profile.model_dump(mode="json"), source="manual")
    db.add(a)
    db.commit()
    return _out(a)


@app.get("/api/appraisals", response_model=list[AppraisalOut])
def list_appraisals(db: Session = Depends(get_db)):
    rows = db.scalars(select(models.Appraisal).order_by(models.Appraisal.id.desc()).limit(50)).all()
    return [_out(a) for a in rows]


@app.get("/api/appraisals/{appraisal_id}", response_model=AppraisalOut)
def get_appraisal(appraisal_id: int, db: Session = Depends(get_db)):
    a = db.get(models.Appraisal, appraisal_id)
    if not a:
        raise HTTPException(404, "Appraisal not found")
    return _out(a)
