"""Single-document extraction endpoint (field evidence + confidence, no pricing)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import delete
from sqlalchemy.orm import Session

from . import models
from .config import get_settings
from .db import get_db
from .extraction import MAX_PDF_BYTES, ExtractionError, analyse_document, consistency_flags, merge_documents
from .schemas import BatteryProfile

router = APIRouter(tags=["extraction"])
ALLOWED_KINDS = {"diagnostic", "service_history", "other"}


def extract_profile(pdf_bytes, text, settings):  # indirection kept so tests can substitute the LLM
    from .extraction import extract_profile as _llm
    return _llm(pdf_bytes, text, settings)


@router.post("/extract", summary="Extract an evidence-backed BatteryProfile from one EV PDF")
@router.post("/api/extract", include_in_schema=False)
def extract_document(
    file: UploadFile = File(...),
    kind: str = Form("diagnostic"),
    label: str | None = Form(None),
    appraisal_id: int | None = Form(None),
    db: Session = Depends(get_db),
):
    if kind not in ALLOWED_KINDS:
        raise HTTPException(422, f"kind must be one of: {', '.join(sorted(ALLOWED_KINDS))}")
    if file.content_type not in {"application/pdf", "application/octet-stream"} and not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(415, "Upload a PDF file")
    raw = file.file.read(MAX_PDF_BYTES + 1)
    if len(raw) > MAX_PDF_BYTES:
        raise HTTPException(413, "PDF exceeds the 20 MB upload limit")
    if not raw.startswith(b"%PDF"):
        raise HTTPException(415, "The uploaded file is not a valid PDF")
    try:
        res = analyse_document(raw, file.filename or "upload.pdf", kind, get_settings(), llm=lambda *a: extract_profile(*a))
    except ExtractionError as exc:
        raise HTTPException(422, str(exc)) from exc
    profile_data, meta, conflicts, visits = merge_documents([res])
    try:
        profile = BatteryProfile.model_validate(profile_data)
    except Exception as exc:
        raise HTTPException(422, f"Extracted values failed validation: {exc}") from exc
    pdata = profile.model_dump(mode="json")

    if appraisal_id is not None:
        appraisal = db.get(models.Appraisal, appraisal_id)
        if appraisal is None:
            raise HTTPException(404, "Appraisal not found")
        # Merge into the existing profile: keep known values, fill gaps, highest odometer wins.
        merged = dict(appraisal.profile or {})
        for k, v in pdata.items():
            if v in (None, []):
                continue
            if k == "odometer_km":
                merged[k] = max(v, merged.get(k) or 0)
            elif k in ("faults", "battery_events"):
                merged[k] = (merged.get(k) or []) + [x for x in v if x not in (merged.get(k) or [])]
            elif merged.get(k) is None:
                merged[k] = v
        appraisal.profile = BatteryProfile.model_validate(merged).model_dump(mode="json")
        appraisal.status = "extracted"
        if label and not appraisal.label:
            appraisal.label = label
    else:
        appraisal = models.Appraisal(label=label or (file.filename or "EV appraisal")[:200], status="extracted",
                                     source="upload", profile=pdata)
        db.add(appraisal)
        db.flush()
    ext = dict(appraisal.extraction or {})
    ext["fields"] = {**(ext.get("fields") or {}), **{k: {**m, "document": res["filename"]} for k, m in meta.items()}}
    ext["service_visits"] = sorted((ext.get("service_visits") or []) + visits, key=lambda v: v["date"])
    ext["documents"] = (ext.get("documents") or []) + [{"filename": res["filename"], "kind": res["kind"], "pages": res["pages"],
                                                         "mode": res["mode"], "text_chars": res["text_chars"], "scanned": res["scanned"]}]
    ext["flags"] = consistency_flags(appraisal.profile, ext["service_visits"], conflicts)
    appraisal.extraction = ext

    db.execute(delete(models.ExtractedField).where(models.ExtractedField.appraisal_id == appraisal.id))
    document = models.Document(appraisal_id=appraisal.id, kind=res["kind"], filename=(file.filename or "upload.pdf")[:300],
                               content_type=file.content_type or "application/pdf", text=res["text"] or None,
                               pages=res["pages"], extraction_mode=res["mode"][:40])
    db.add(document)
    for field_name, m in ext["fields"].items():
        db.add(models.ExtractedField(appraisal_id=appraisal.id, field=field_name, value={"v": m["value"]},
                                     source=str(m.get("source", "rules"))[:20], confidence=m.get("confidence")))
    db.commit()
    db.refresh(appraisal)
    db.refresh(document)
    return {
        "appraisal_id": appraisal.id,
        "document_id": document.id,
        "status": appraisal.status,
        "extraction_mode": res["mode"],
        "extracted_text_chars": res["text_chars"],
        "profile": BatteryProfile.model_validate(appraisal.profile).model_dump(mode="json"),
        "fields": meta,
        "service_visits": visits,
        "warnings": res["warnings"],
        "message": "Extraction completed. Review low-confidence fields before using this profile for an estimate.",
    }
