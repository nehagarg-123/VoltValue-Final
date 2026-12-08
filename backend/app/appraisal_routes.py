"""End-to-end appraisal workflow: documents -> evidence-backed profile -> SoH -> price -> review -> verify."""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models
from .config import get_settings
from .db import get_db
from .extraction import (
    MAX_PDF_BYTES,
    ExtractionError,
    analyse_document,
    consistency_flags,
    merge_documents,
)
from .pricing import PricingError, calculate_price
from .schemas import (
    BatteryProfile,
    QuickAppraisalRequest,
    ReviewRequest,
    VerificationRequest,
    normalise_vin,
)

router = APIRouter(tags=["appraisal"])
PROJECT_ROOT = Path(__file__).resolve().parents[2]
SAMPLES_DIR = PROJECT_ROOT / "data" / "test_docs"
MAX_FILES = 5
ALLOWED_KINDS = {"diagnostic", "service_history", "other", "auto"}


# --------------------------------------------------------------------------------------------
# Core pipeline helpers
# --------------------------------------------------------------------------------------------
def _run_estimate(profile: BatteryProfile) -> dict:
    try:
        from ml.predict import estimate_profile
        return estimate_profile(profile.model_dump(mode="json"))
    except (FileNotFoundError, RuntimeError) as exc:
        raise HTTPException(503, f"SoH model is not ready: {exc}") from exc
    except Exception as exc:
        raise HTTPException(500, f"SoH estimation failed: {exc}") from exc


def _assess(profile: BatteryProfile, extra_flags: list[dict]) -> tuple[dict, dict | None, str | None, dict]:
    t0 = time.perf_counter()
    estimate = _run_estimate(profile)
    t1 = time.perf_counter()
    pricing, pricing_error = None, None
    try:
        pricing = calculate_price(profile.model_dump(mode="json"), estimate, extra_flags=extra_flags)
    except PricingError as exc:
        pricing_error = str(exc)
    t2 = time.perf_counter()
    return estimate, pricing, pricing_error, {"estimate_ms": round((t1 - t0) * 1000), "pricing_ms": round((t2 - t1) * 1000)}


def _save_prediction(db: Session, appraisal: models.Appraisal, estimate: dict, pricing: dict | None, pricing_error: str | None, trigger: str):
    db.add(models.Prediction(
        appraisal_id=appraisal.id,
        soh_p10=estimate["soh_p10"], soh_p50=estimate["soh_p50"], soh_p90=estimate["soh_p90"],
        confidence=float(estimate.get("confidence_score") or 0),
        grade=pricing["grade"] if pricing else None,
        offer_inr=pricing["offer_inr"] if pricing else None,
        drivers=estimate.get("drivers", []),
        flags=pricing["risk_flags"] if pricing else [],
        model_version=estimate.get("model_version", "unknown"),
        trigger=trigger,
        details={"estimate": estimate, "pricing": pricing, "pricing_error": pricing_error},
    ))
    appraisal.status = "priced" if pricing else "estimated"
    appraisal.updated_at = datetime.now(timezone.utc)


def _audit(db: Session, appraisal_id: int, action: str, detail: dict, actor: str | None = None):
    db.add(models.AuditEvent(appraisal_id=appraisal_id, action=action, actor=actor, detail=detail))


def _latest(db: Session, appraisal_id: int) -> models.Prediction | None:
    return db.scalars(
        select(models.Prediction).where(models.Prediction.appraisal_id == appraisal_id).order_by(models.Prediction.id.desc()).limit(1)
    ).first()


def _iso(dt):
    return dt.isoformat() if dt else None


def build_report(db: Session, a: models.Appraisal) -> dict[str, Any]:
    preds = db.scalars(select(models.Prediction).where(models.Prediction.appraisal_id == a.id).order_by(models.Prediction.id)).all()
    latest = preds[-1] if preds else None
    details = (latest.details or {}) if latest else {}
    estimate = details.get("estimate")
    if latest and not estimate:  # legacy (pre-v2) prediction row
        estimate = {"soh_p10": latest.soh_p10, "soh_p50": latest.soh_p50, "soh_p90": latest.soh_p90,
                    "drivers": latest.drivers or [], "model_version": latest.model_version, "legacy": True}
    pricing = details.get("pricing")
    if latest and pricing is None and latest.offer_inr is not None:
        pricing = {"offer_inr": latest.offer_inr, "grade": latest.grade,
                   "risk_flags": [f if isinstance(f, dict) else {"code": "legacy", "severity": "info", "message": str(f), "action": ""} for f in (latest.flags or [])],
                   "legacy": True}
    docs = db.scalars(select(models.Document).where(models.Document.appraisal_id == a.id).order_by(models.Document.id)).all()
    ver = db.scalars(select(models.Verification).where(models.Verification.appraisal_id == a.id).order_by(models.Verification.id)).all()
    events = db.scalars(select(models.AuditEvent).where(models.AuditEvent.appraisal_id == a.id).order_by(models.AuditEvent.id)).all()
    extraction = a.extraction or {}
    return {
        "appraisal_id": a.id,
        "id": a.id,
        "document_id": docs[0].id if docs else None,
        "label": a.label,
        "vin": a.vin,
        "source": a.source or "legacy",
        "is_demo": a.source == "demo_sample",
        "status": a.status,
        "created_at": _iso(a.created_at),
        "updated_at": _iso(a.updated_at),
        "profile": BatteryProfile.model_validate(a.profile or {}).model_dump(mode="json"),
        "extraction": {
            "documents": extraction.get("documents") or [
                {"id": d.id, "filename": d.filename, "kind": d.kind, "pages": d.pages, "mode": d.extraction_mode,
                 "text_chars": len(d.text or "")} for d in docs],
            "fields": extraction.get("fields", {}),
            "conflicts": extraction.get("conflicts", []),
            "service_visits": extraction.get("service_visits", []),
            "flags": extraction.get("flags", []),
            "warnings": extraction.get("warnings", []),
        },
        "estimate": estimate,
        "pricing": pricing,
        "pricing_error": details.get("pricing_error"),
        "history": [{"prediction_id": p.id, "created_at": _iso(p.created_at), "trigger": p.trigger or "initial",
                     "soh_p50": p.soh_p50, "soh_p10": p.soh_p10, "soh_p90": p.soh_p90, "offer_inr": p.offer_inr,
                     "model_version": p.model_version} for p in preds],
        "verifications": [{"id": v.id, "measured_soh_pct": v.measured_soh_pct, "method": v.method, "technician": v.technician,
                           "notes": v.notes, "predicted_p10": v.predicted_p10, "predicted_p50": v.predicted_p50,
                           "predicted_p90": v.predicted_p90, "created_at": _iso(v.created_at),
                           "error_pct_points": round(v.measured_soh_pct - v.predicted_p50, 2) if v.predicted_p50 is not None else None,
                           "within_interval": (v.predicted_p10 is not None and v.predicted_p10 <= v.measured_soh_pct <= v.predicted_p90)}
                          for v in ver],
        "audit": [{"action": e.action, "actor": e.actor, "detail": e.detail, "created_at": _iso(e.created_at)} for e in events],
    }


def _manual_meta(profile: dict, actor: str = "appraiser") -> dict[str, dict]:
    return {k: {"value": v, "source": "manual", "confidence": 1.0, "evidence": f"Entered by {actor}"}
            for k, v in profile.items() if v not in (None, [])}


def _validated_profile(data: dict) -> BatteryProfile:
    try:
        from .extraction import validate_profile_payload
        return validate_profile_payload(data)
    except Exception as exc:
        raise HTTPException(422, f"Invalid battery profile: {exc}") from exc


def _create_from_documents(
    db: Session, uploads: list[tuple[str, str | None, bytes, str | None]], label: str | None, vin: str | None,
    overrides: dict[str, Any], source: str,
) -> dict:
    settings = get_settings()
    t0 = time.perf_counter()
    analysed, seen, skipped, jobs = [], set(), [], []
    for filename, kind, raw, content_type in uploads:
        digest = hashlib.sha256(raw).hexdigest()
        if digest in seen:
            skipped.append(f"'{filename}' is a duplicate upload and was ignored.")
            continue
        seen.add(digest)
        jobs.append((filename, kind, raw, content_type, digest))

    def work(job):
        filename, kind, raw, content_type, digest = job
        try:
            res = analyse_document(raw, filename, kind, settings)
        except ExtractionError as exc:
            return None, str(exc)  # one unreadable document must not sink the whole appraisal
        res["sha256"], res["content_type"] = digest, content_type
        return res, None

    # Documents are independent: analyse them concurrently (LLM calls dominate latency).
    with ThreadPoolExecutor(max_workers=min(4, max(1, len(jobs)))) as pool:
        for res, err in pool.map(work, jobs):
            if res is not None:
                analysed.append(res)
            else:
                skipped.append(err)
    if not analysed:
        raise HTTPException(422, " ".join(skipped) or "No readable documents")
    if skipped:
        analysed[0]["warnings"] = analysed[0]["warnings"] + skipped
    profile_data, meta, conflicts, visits = merge_documents(analysed)
    for k, v in overrides.items():
        if v is not None:
            profile_data[k] = v
            meta[k] = {"value": v, "source": "manual", "confidence": 1.0, "evidence": "Entered by appraiser at intake"}
    profile = _validated_profile(profile_data)
    pdata = profile.model_dump(mode="json")
    flags = consistency_flags(pdata, visits, conflicts)
    t1 = time.perf_counter()
    estimate, pricing, pricing_error, timings = _assess(profile, flags)

    model_name = pdata.get("model")
    try:
        from ml.vehicle_specs import spec_for
        display = (spec_for(model_name) or {}).get("display")
    except Exception:
        display = None
    appraisal = models.Appraisal(
        label=(label or (f"{display} trade-in" if display else analysed[0]["filename"]))[:200],
        vin=vin, source=source, profile=pdata,
        extraction={
            "documents": [{"filename": d["filename"], "kind": d["kind"], "pages": d["pages"], "mode": d["mode"],
                           "text_chars": d["text_chars"], "scanned": d["scanned"], "warnings": d["warnings"],
                           "fields_found": len(d["fields"])} for d in analysed],
            "fields": meta, "conflicts": conflicts, "service_visits": visits, "flags": flags,
            "warnings": [w for d in analysed for w in d["warnings"]],
        },
    )
    try:
        db.add(appraisal)
        db.flush()
        for d in analysed:
            db.add(models.Document(appraisal_id=appraisal.id, kind=d["kind"], filename=d["filename"][:300],
                                   content_type=d["content_type"] or "application/pdf", text=d["text"] or None,
                                   pages=d["pages"], extraction_mode=d["mode"][:40], sha256=d["sha256"]))
        for field, m in meta.items():
            db.add(models.ExtractedField(appraisal_id=appraisal.id, field=field, value={"v": m["value"]},
                                         source=str(m.get("source", "rules"))[:20], confidence=m.get("confidence")))
        _save_prediction(db, appraisal, estimate, pricing, pricing_error, "initial")
        _audit(db, appraisal.id, "created", {"source": source, "documents": [d["filename"] for d in analysed]})
        db.commit()
    except Exception:
        db.rollback()
        raise
    report = build_report(db, appraisal)
    report["pipeline"] = {"extract_ms": round((t1 - t0) * 1000), **timings,
                          "extractors": sorted({m for d in analysed for m in d["mode"].split("+") if m})}
    report["message"] = ("Appraisal saved. Review low-confidence fields before committing an offer."
                         if pricing else f"SoH estimated; offer pending: {pricing_error}")
    return report


def _read_upload(f: UploadFile) -> bytes:
    if f.content_type not in {"application/pdf", "application/octet-stream", None} and not (f.filename or "").lower().endswith(".pdf"):
        raise HTTPException(415, f"'{f.filename}' is not a PDF. Upload PDF documents only.")
    raw = f.file.read(MAX_PDF_BYTES + 1)
    if len(raw) > MAX_PDF_BYTES:
        raise HTTPException(413, f"'{f.filename}' exceeds the 20 MB upload limit")
    if not raw.startswith(b"%PDF"):
        raise HTTPException(415, f"'{f.filename}' is not a valid PDF file")
    return raw


# --------------------------------------------------------------------------------------------
# Endpoints
# --------------------------------------------------------------------------------------------
@router.post("/appraise", summary="Extract, estimate and price an EV appraisal from one or more PDFs")
@router.post("/api/appraise", include_in_schema=False)
def create_complete_appraisal(
    file: UploadFile | None = File(None),
    files: list[UploadFile] | None = File(None),
    kind: str | None = Form(None),
    kinds: str | None = Form(None, description="Comma-separated kinds matching 'files' order (diagnostic, service_history, auto)"),
    label: str | None = Form(None),
    vin: str | None = Form(None),
    base_value_inr: int | None = Form(None),
    battery_capacity_kwh: float | None = Form(None),
    db: Session = Depends(get_db),
):
    uploads = ([file] if file else []) + list(files or [])
    if not uploads:
        raise HTTPException(422, "Upload at least one diagnostic or service-history PDF")
    if len(uploads) > MAX_FILES:
        raise HTTPException(422, f"Upload at most {MAX_FILES} documents per appraisal")
    kind_list = [k.strip() for k in (kinds or "").split(",") if k.strip()]
    if kind and not kind_list:
        kind_list = [kind]
    for k in kind_list:
        if k not in ALLOWED_KINDS:
            raise HTTPException(422, "kind must be diagnostic, service_history, other or auto")
    if base_value_inr is not None and base_value_inr < 0:
        raise HTTPException(422, "base_value_inr cannot be negative")
    if battery_capacity_kwh is not None and (not math.isfinite(battery_capacity_kwh) or not 0 < battery_capacity_kwh <= 250):
        raise HTTPException(422, "battery_capacity_kwh must be a positive number up to 250")
    try:
        vin = normalise_vin(vin)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    items = []
    for i, f in enumerate(uploads):
        raw = _read_upload(f)
        k = kind_list[i] if i < len(kind_list) else None
        items.append((f.filename or f"document-{i + 1}.pdf", None if k in (None, "auto") else k, raw, f.content_type))
    return _create_from_documents(db, items, label, vin, {"base_value_inr": base_value_inr, "battery_capacity_kwh": battery_capacity_kwh}, "upload")


@router.post("/api/appraisals/quick", summary="Appraise from typed vehicle data (no documents)")
def quick_appraisal(body: QuickAppraisalRequest, db: Session = Depends(get_db)):
    pdata = body.profile.model_dump(mode="json")
    profile = _validated_profile(pdata)
    flags = consistency_flags(pdata, [], [])
    estimate, pricing, pricing_error, timings = _assess(profile, flags)
    a = models.Appraisal(label=(body.label or "Quick appraisal")[:200], vin=body.vin, source="manual", profile=pdata,
                         extraction={"documents": [], "fields": _manual_meta(pdata), "conflicts": [], "service_visits": [], "flags": flags, "warnings": []})
    db.add(a)
    db.flush()
    _save_prediction(db, a, estimate, pricing, pricing_error, "initial")
    _audit(db, a.id, "created", {"source": "manual"})
    db.commit()
    report = build_report(db, a)
    report["pipeline"] = {"extract_ms": 0, **timings, "extractors": ["manual"]}
    return report


@router.get("/api/appraisals/{appraisal_id}/report", summary="Full appraisal report with evidence, history and audit trail")
def appraisal_report(appraisal_id: int, db: Session = Depends(get_db)):
    a = db.get(models.Appraisal, appraisal_id)
    if not a:
        raise HTTPException(404, "Appraisal not found")
    return build_report(db, a)


@router.put("/api/appraisals/{appraisal_id}/review", summary="Save a human-reviewed profile and re-run estimate + price")
def review_appraisal(appraisal_id: int, body: ReviewRequest, db: Session = Depends(get_db)):
    a = db.get(models.Appraisal, appraisal_id)
    if not a:
        raise HTTPException(404, "Appraisal not found")
    old = BatteryProfile.model_validate(a.profile or {}).model_dump(mode="json")
    new = _validated_profile(body.profile.model_dump(mode="json")).model_dump(mode="json")
    actor = (body.actor or "appraiser").strip() or "appraiser"
    extraction = dict(a.extraction or {})
    fields = dict(extraction.get("fields") or {})
    changes = []
    for k, v in new.items():
        if v != old.get(k):
            changes.append({"field": k, "from": old.get(k), "to": v})
            fields[k] = {"value": v, "source": "manual", "confidence": 1.0, "evidence": f"Corrected by {actor}",
                         "previous": old.get(k), "verified": True}
    for k in body.verified_fields:
        if k in fields:
            fields[k] = {**fields[k], "verified": True, "needs_review": False}
    extraction["fields"] = fields
    extraction["flags"] = consistency_flags(new, extraction.get("service_visits") or [], extraction.get("conflicts") or [])
    if any(c["field"] in {x["field"] for x in changes} for c in extraction.get("conflicts") or []):
        resolved = {x["field"] for x in changes} | set(body.verified_fields)
        extraction["conflicts"] = [c for c in extraction["conflicts"] if c["field"] not in resolved]
        extraction["flags"] = consistency_flags(new, extraction.get("service_visits") or [], extraction["conflicts"])
    elif body.verified_fields:
        extraction["conflicts"] = [c for c in extraction.get("conflicts") or [] if c["field"] not in set(body.verified_fields)]
        extraction["flags"] = consistency_flags(new, extraction.get("service_visits") or [], extraction["conflicts"])
    a.profile = new
    a.extraction = extraction
    if body.label:
        a.label = body.label[:200]
    if body.vin is not None:
        a.vin = body.vin
    estimate, pricing, pricing_error, _ = _assess(BatteryProfile.model_validate(new), extraction["flags"])
    _save_prediction(db, a, estimate, pricing, pricing_error, "review")
    _audit(db, a.id, "review", {"changes": changes, "verified_fields": body.verified_fields, "note": body.note}, actor)
    db.commit()
    return build_report(db, a)


@router.post("/api/appraisals/{appraisal_id}/verification", summary="Record a technician-measured SoH (closes the feedback loop)")
def verify_appraisal(appraisal_id: int, body: VerificationRequest, db: Session = Depends(get_db)):
    a = db.get(models.Appraisal, appraisal_id)
    if not a:
        raise HTTPException(404, "Appraisal not found")
    latest = _latest(db, a.id)
    db.add(models.Verification(
        appraisal_id=a.id, measured_soh_pct=body.measured_soh_pct, method=body.method, technician=body.technician,
        notes=body.notes, predicted_p10=latest.soh_p10 if latest else None, predicted_p50=latest.soh_p50 if latest else None,
        predicted_p90=latest.soh_p90 if latest else None, model_version=latest.model_version if latest else None,
    ))
    _audit(db, a.id, "verification", {"measured_soh_pct": body.measured_soh_pct, "method": body.method}, body.technician)
    if body.apply_to_profile:
        new = {**(a.profile or {}), "measured_soh_pct": body.measured_soh_pct}
        extraction = dict(a.extraction or {})
        fields = dict(extraction.get("fields") or {})
        fields["measured_soh_pct"] = {"value": body.measured_soh_pct, "source": "technician", "confidence": 1.0,
                                      "evidence": f"{body.method or 'Technician test'} by {body.technician or 'technician'}", "verified": True}
        extraction["fields"] = fields
        a.profile, a.extraction = new, extraction
        estimate, pricing, pricing_error, _ = _assess(BatteryProfile.model_validate(new), extraction.get("flags") or [])
        _save_prediction(db, a, estimate, pricing, pricing_error, "verification")
    db.commit()
    return build_report(db, a)


@router.delete("/api/appraisals/{appraisal_id}", status_code=204, summary="Delete an appraisal and its documents")
def delete_appraisal(appraisal_id: int, db: Session = Depends(get_db)):
    a = db.get(models.Appraisal, appraisal_id)
    if not a:
        raise HTTPException(404, "Appraisal not found")
    db.delete(a)
    db.commit()


@router.get("/api/portfolio", summary="Appraisal pipeline with KPIs for the dealership dashboard")
def portfolio(limit: int = 100, include_demo: bool = True, db: Session = Depends(get_db)):
    limit = max(1, min(limit, 200))
    rows = db.scalars(select(models.Appraisal).order_by(models.Appraisal.id.desc()).limit(limit)).all()
    from ml.vehicle_specs import spec_for
    items = []
    for a in rows:
        if not include_demo and a.source == "demo_sample":
            continue
        p = _latest(db, a.id)
        d = (p.details or {}) if p else {}
        est, pr = d.get("estimate") or {}, d.get("pricing") or {}
        flags = pr.get("risk_flags") or (p.flags if p else []) or []
        sev = [f.get("severity", "info") if isinstance(f, dict) else "info" for f in flags]
        prof = a.profile or {}
        items.append({
            "id": a.id, "label": a.label, "vin": a.vin, "source": a.source or "legacy", "status": a.status,
            "created_at": _iso(a.created_at), "model": prof.get("model"),
            "model_display": (spec_for(prof.get("model")) or {}).get("display") or prof.get("model"),
            "registration_year": prof.get("registration_year"), "odometer_km": prof.get("odometer_km"),
            "soh_p10": p.soh_p10 if p else None, "soh_p50": p.soh_p50 if p else None, "soh_p90": p.soh_p90 if p else None,
            "confidence": est.get("confidence"), "tier": (est.get("evidence") or {}).get("tier"),
            "grade": p.grade if p else None, "offer_inr": p.offer_inr if p else None,
            "offer_range_inr": pr.get("offer_range_inr"), "base_value_inr": pr.get("base_value_inr", prof.get("base_value_inr")),
            "battery_adjustment_inr": pr.get("total_battery_adjustment_inr"),
            "decision": (pr.get("decision") or {}).get("code"),
            "flags": {"critical": sev.count("critical"), "warning": sev.count("warning"), "info": sev.count("info")},
            "peer_percentile": (est.get("peer_benchmark") or {}).get("percentile"),
            "verified": bool(a.verifications),
        })
    priced = [i for i in items if i["offer_inr"] is not None]
    soh = [i["soh_p50"] for i in items if i["soh_p50"] is not None]
    summary = {
        "appraisals": len(items),
        "priced": len(priced),
        "demo": sum(1 for i in items if i["source"] == "demo_sample"),
        "avg_soh_p50": round(sum(soh) / len(soh), 1) if soh else None,
        "total_offer_inr": sum(i["offer_inr"] for i in priced),
        "total_base_value_inr": sum(i["base_value_inr"] or 0 for i in priced),
        "total_battery_adjustment_inr": sum(i["battery_adjustment_inr"] or 0 for i in priced),
        "decisions": {k: sum(1 for i in items if i["decision"] == k) for k in ("proceed", "inspect", "hold")},
        "grades": {g: sum(1 for i in items if i["grade"] == g) for g in "ABCD"},
        "verified": sum(1 for i in items if i["verified"]),
    }
    return {"summary": summary, "items": items}


@router.get("/appraisals", summary="List saved appraisals (legacy format)")
def compare_appraisals(limit: int = 50, db: Session = Depends(get_db)):
    limit = max(1, min(limit, 100))
    rows = db.scalars(select(models.Appraisal).order_by(models.Appraisal.id.desc()).limit(limit)).all()
    out = []
    for a in rows:
        latest = _latest(db, a.id)
        out.append({
            "id": a.id, "label": a.label, "status": a.status, "created_at": a.created_at, "profile": a.profile,
            "prediction": None if latest is None else {
                "soh_p10": latest.soh_p10, "soh_p50": latest.soh_p50, "soh_p90": latest.soh_p90, "grade": latest.grade,
                "offer_inr": latest.offer_inr, "drivers": latest.drivers or [], "flags": latest.flags or [],
                "model_version": latest.model_version,
            },
        })
    return out


class RepriceRequest(BaseModel):
    profile: BatteryProfile
    estimate: dict


@router.post("/api/reprice", summary="Recalculate an offer for a reviewed battery profile (stateless)")
def reprice_reviewed_profile(body: RepriceRequest):
    try:
        return calculate_price(body.profile.model_dump(mode="json"), body.estimate)
    except PricingError as exc:
        raise HTTPException(422, str(exc)) from exc


# --------------------------------------------------------------------------------------------
# Model transparency
# --------------------------------------------------------------------------------------------
@router.get("/api/model/card", summary="Model card: data, method, calibrated accuracy per evidence tier, limitations")
def model_card():
    try:
        from ml.predict import cached_bundle
        b = cached_bundle()
    except Exception as exc:
        raise HTTPException(503, f"SoH model is not ready: {exc}") from exc
    from .pricing import load_pricing_config
    return {
        "model_version": b["model_version"], "feature_version": b.get("feature_version"),
        "training_as_of": b["training_as_of"], "metrics": b.get("metrics", {}),
        "measurement_sigma_pct_points": b["measurement_sigma"], "conformal_scale": b["conformal_scale"],
        "method": [
            "Monotonic gradient-boosted usage model: SoH can never rise with age, distance, energy throughput, fast charging or faults.",
            "Heteroscedastic spread from quantile models of out-of-fold residuals.",
            "Missing inputs handled by multiple imputation from the fleet; unknown data widens the range.",
            "Split-conformal scaling calibrated for full, partial and basic evidence (target 80% P10–P90 coverage).",
            "Measured SoH fused by Bayesian precision weighting; strong disagreement is flagged as an evidence conflict.",
            "Out-of-distribution inputs widen the range and cap confidence.",
        ],
        "limitations": [
            "Trained and evaluated on SYNTHETIC simulator labels only; accuracy on real vehicles is unknown until validated with technician-measured SoH.",
            "Vehicle reference specs, warranty terms and pack costs are illustrative prototype assumptions.",
            "Six Indian EV models are supported; other models use generic behaviour and are flagged.",
        ],
        "pricing_config": load_pricing_config(),
    }


@router.get("/api/model/monitoring", summary="Prediction quality on technician-verified appraisals")
def model_monitoring(db: Session = Depends(get_db)):
    rows = db.scalars(select(models.Verification).order_by(models.Verification.id.desc())).all()
    pairs = [r for r in rows if r.predicted_p50 is not None]
    n = len(pairs)
    if not n:
        return {"n": 0, "message": "No technician-verified appraisals yet. Record a measured SoH on an appraisal to start monitoring.", "recent": []}
    errs = [r.measured_soh_pct - r.predicted_p50 for r in pairs]
    inside = [r.predicted_p10 <= r.measured_soh_pct <= r.predicted_p90 for r in pairs]
    return {
        "n": n,
        "mae_pct_points": round(sum(abs(e) for e in errs) / n, 2),
        "bias_pct_points": round(sum(errs) / n, 2),
        "interval_coverage": round(sum(inside) / n, 3),
        "target_coverage": 0.8,
        "within_3_pct_points": round(sum(abs(e) <= 3 for e in errs) / n, 3),
        "recent": [{"appraisal_id": r.appraisal_id, "measured": r.measured_soh_pct, "predicted_p50": r.predicted_p50,
                    "p10": r.predicted_p10, "p90": r.predicted_p90, "model_version": r.model_version,
                    "created_at": _iso(r.created_at)} for r in pairs[:20]],
        "note": "Small samples are noisy; treat these as monitoring signals, not a validation study.",
    }


# --------------------------------------------------------------------------------------------
# Synthetic demo cases (clearly labelled)
# --------------------------------------------------------------------------------------------
@router.get("/api/samples", summary="List synthetic benchmark document cases for demos")
def list_samples():
    manifest = SAMPLES_DIR / "manifest.json"
    if not manifest.exists():
        return []
    cases = json.loads(manifest.read_text(encoding="utf-8")).get("cases_manifest", [])
    out = []
    for c in cases:
        ans_path = SAMPLES_DIR / c["folder"] / "answer.json"
        prof = json.loads(ans_path.read_text(encoding="utf-8")).get("profile", {}) if ans_path.exists() else {}
        out.append({"case_id": c["case_id"], "layout": c["layout"].replace("layout_", ""), "dialect": c["dialect"],
                    "scanned": c["scan_mode"], "tags": c["scenario_tags"], "model": prof.get("model"),
                    "registration_year": prof.get("registration_year"), "odometer_km": prof.get("odometer_km")})
    return out


@router.post("/api/samples/{case_id}/appraise", summary="Run the full pipeline on a synthetic demo case")
def appraise_sample(case_id: str, db: Session = Depends(get_db)):
    if not re.fullmatch(r"VV-\d{3}", case_id):
        raise HTTPException(404, "Unknown sample case")
    folder = SAMPLES_DIR / case_id
    pdfs = [(folder / f"{k}.pdf", k) for k in ("diagnostic", "service_history") if (folder / f"{k}.pdf").exists()]
    if not pdfs:
        raise HTTPException(404, "Unknown sample case")
    items = [(f"{case_id} {p.name}", k, p.read_bytes(), "application/pdf") for p, k in pdfs]
    return _create_from_documents(db, items, f"DEMO {case_id} · synthetic documents", None, {}, "demo_sample")
