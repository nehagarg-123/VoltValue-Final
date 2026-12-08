#!/usr/bin/env python3
"""Batch-extract VoltValue benchmark PDFs and create data/preds.json.

Run from the project root while the FastAPI backend is running:
    python data/run_batch_extraction.py
"""
from __future__ import annotations
import argparse
import json
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "data" / "test_docs"
PREDICTIONS = ROOT / "data" / "preds.json"
ERRORS = ROOT / "data" / "extraction_errors.json"
API_URL = "http://127.0.0.1:8000/extract"
DOCUMENTS = (("diagnostic.pdf", "diagnostic"), ("service_history.pdf", "service_history"))
PROFILE_FIELDS = (
    "model", "battery_chemistry", "battery_capacity_kwh", "registration_year",
    "registration_month", "odometer_km", "dc_fast_charge_pct",
    "charging_sessions_total", "climate", "measured_soh_pct", "faults",
    "base_value_inr", "battery_events",
)

def multipart_request(pdf_path: Path, kind: str, timeout: int = 180) -> dict[str, Any]:
    boundary = "----VoltValueBoundary" + uuid.uuid4().hex
    chunks: list[bytes] = []
    def field(name: str, value: str) -> None:
        chunks.extend([
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
            value.encode(), b"\r\n",
        ])
    field("kind", kind)
    field("label", f"Batch benchmark: {pdf_path.parent.name} / {kind}")
    chunks.extend([
        f"--{boundary}\r\n".encode(),
        f'Content-Disposition: form-data; name="file"; filename="{pdf_path.name}"\r\n'.encode(),
        b"Content-Type: application/pdf\r\n\r\n",
        pdf_path.read_bytes(), b"\r\n",
        f"--{boundary}--\r\n".encode(),
    ])
    request = urllib.request.Request(
        API_URL, data=b"".join(chunks),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))

def extract_with_retries(pdf_path: Path, kind: str, retries: int) -> dict[str, Any]:
    for attempt in range(retries + 1):
        try:
            result = multipart_request(pdf_path, kind)
            if "profile" not in result:
                raise RuntimeError(f"API response did not contain a profile: {result}")
            return result["profile"]
        except Exception as exc:
            if attempt >= retries:
                raise RuntimeError(f"{pdf_path}: {exc}") from exc
            wait = min(30, 5 * (2 ** attempt))
            print(f"  Attempt {attempt + 1} failed: {exc}")
            print(f"  Retrying in {wait} seconds...")
            time.sleep(wait)
    raise RuntimeError(f"Extraction failed: {pdf_path}")

def merge_profiles(diagnostic: dict[str, Any], service: dict[str, Any]) -> dict[str, Any]:
    """Diagnostic wins scalar conflicts; odometer uses the highest reading."""
    merged: dict[str, Any] = {}
    for field in PROFILE_FIELDS:
        first, second = diagnostic.get(field), service.get(field)
        if field in ("faults", "battery_events"):
            combined = []
            for item in (first or []) + (second or []):
                if item not in combined:
                    combined.append(item)
            merged[field] = combined
        elif field == "odometer_km":
            values = [v for v in (first, second) if v is not None]
            merged[field] = max(values) if values else None
        else:
            merged[field] = first if first is not None else second
    return merged

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pause", type=float, default=2.0,
                        help="Pause between successful PDF requests (default: 2 seconds)")
    parser.add_argument("--retries", type=int, default=3,
                        help="Retries per PDF after an error (default: 3)")
    args = parser.parse_args()
    case_dirs = sorted(p for p in DOCS.glob("VV-*")
                       if p.is_dir() and (p / "answer.json").is_file())
    if not case_dirs:
        raise SystemExit(f"No benchmark cases found under {DOCS}")
    print(f"Found {len(case_dirs)} cases; up to {len(case_dirs) * 2} PDFs.")
    print(f"Backend: {API_URL}")
    print("This makes Gemini API calls and may take several minutes.")
    predictions: dict[str, dict[str, Any]] = {}
    errors: list[dict[str, str]] = []
    total = len(case_dirs) * len(DOCUMENTS)
    completed = 0
    for case_dir in case_dirs:
        case_id = case_dir.name
        profiles: dict[str, dict[str, Any]] = {}
        print(f"\n[{case_id}]")
        for filename, kind in DOCUMENTS:
            pdf_path = case_dir / filename
            if not pdf_path.is_file():
                message = f"Missing PDF: {pdf_path}"
                print(f"  ERROR: {message}")
                errors.append({"case_id": case_id, "document": filename, "error": message})
                continue
            completed += 1
            print(f"  ({completed}/{total}) Extracting {filename}...")
            try:
                profiles[kind] = extract_with_retries(pdf_path, kind, args.retries)
                print("       OK")
            except Exception as exc:
                message = str(exc)
                print(f"       FAILED: {message}")
                errors.append({"case_id": case_id, "document": filename, "error": message})
            time.sleep(max(0, args.pause))
        predictions[case_id] = merge_profiles(
            profiles.get("diagnostic", {}), profiles.get("service_history", {})
        )
    PREDICTIONS.write_text(json.dumps(predictions, indent=2, ensure_ascii=False) + "\n",
                           encoding="utf-8")
    ERRORS.write_text(json.dumps(errors, indent=2, ensure_ascii=False) + "\n",
                      encoding="utf-8")
    print("\nBatch extraction finished.")
    print(f"Predictions saved: {PREDICTIONS}")
    print(f"Cases with predictions: {len(predictions)}/{len(case_dirs)}")
    print(f"Document errors: {len(errors)}")
    if errors:
        print(f"See error details: {ERRORS}")
    print("\nNext command:")
    print("python data/score_extraction.py --predictions data/preds.json")

if __name__ == "__main__":
    main()
