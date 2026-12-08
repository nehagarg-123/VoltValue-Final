#!/usr/bin/env python3
"""Validate Phase 1: fleet labels, hard PDF corpus, answer files, quotas and the shared schema.

Uses PyMuPDF (fitz) when installed, otherwise falls back to the `pdftotext` command (poppler).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.schemas import BatteryProfile  # noqa: E402

try:
    import fitz  # type: ignore

    def pdf_text(path: Path) -> str:
        return "\n".join(page.get_text() for page in fitz.open(path)).strip()
except ImportError:  # pragma: no cover
    if not shutil.which("pdftotext"):
        sys.exit("Install PyMuPDF (pip install pymupdf) or poppler's pdftotext to validate PDFs.")

    def pdf_text(path: Path) -> str:
        return subprocess.run(["pdftotext", str(path), "-"], capture_output=True, text=True, check=True).stdout.strip()


def need(cond: bool, msg: str) -> None:
    if not cond:
        sys.exit("VALIDATION FAILED: " + msg)


def main() -> None:
    gen, docs = ROOT / "data" / "generated", ROOT / "data" / "test_docs"
    jsonl = gen / "fleet_synthetic.jsonl"
    need(jsonl.exists() and (gen / "fleet_synthetic.csv").exists() and (gen / "fleet_metadata.json").exists(), "fleet outputs missing; run ml/simulate_fleet.py")
    fleet = [json.loads(l) for l in jsonl.read_text(encoding="utf-8").splitlines() if l.strip()]
    need(len(fleet) >= 1000, f"expected >=1000 fleet rows, found {len(fleet)}")
    need(all(60 <= r["true_soh_pct"] <= 100 for r in fleet), "true_soh_pct outside bounds")
    need(all(r.get("label_is_synthetic") is True for r in fleet), "row missing synthetic provenance")
    need(all("fade_multiplier" in r and "hidden_offset_pct" in r for r in fleet), "hidden-variation columns missing; regenerate the fleet with the v1.1 simulator")
    measured = sum(r["profile"]["measured_soh_pct"] is not None for r in fleet) / len(fleet)
    need(0.35 <= measured <= 0.50, f"measured SoH coverage {measured:.1%} outside 35-50%")
    for r in fleet:
        BatteryProfile.model_validate(r["profile"])

    need((ROOT / "data" / "reference_curves.csv").exists(), "reference_curves.csv missing")
    man = json.loads((docs / "manifest.json").read_text(encoding="utf-8"))
    need(man["cases"] >= 30, f"expected >=30 cases, found {man['cases']}")
    need(len(man["layouts"]) >= 3 and len(man["dialects"]) >= 3, "need >=3 layouts and >=3 dialects")
    tc = man["tag_counts"]
    quotas = {"measured": sum(v for k, v in tc.items() if k.startswith("measured")), "faults": tc.get("fault", 0) + tc.get("measured_fault", 0),
              "missing_fields": tc.get("missing_fields", 0) + tc.get("measured_missing", 0), "no_diagnostic": tc.get("no_diagnostic", 0),
              "odometer_conflict": tc.get("odometer_conflict", 0), "odometer_miles": tc.get("odometer_miles", 0),
              "scan:diag": tc.get("scan:diag", 0), "scan:service": tc.get("scan:service", 0), "scan:both": tc.get("scan:both", 0)}
    minimums = {"measured": 10, "faults": 8, "missing_fields": 3, "no_diagnostic": 4, "odometer_conflict": 3, "odometer_miles": 3, "scan:diag": 3, "scan:service": 3, "scan:both": 3}
    for k, mn in minimums.items():
        need(quotas[k] >= mn, f"quota '{k}' is {quotas[k]}, needs >= {mn}")

    pdfs = sorted(docs.rglob("*.pdf"))
    need(len(pdfs) >= 60, f"expected >=60 PDFs, found {len(pdfs)}")
    scanned = text = 0
    layouts, dialects = Counter(), Counter()
    for pdf in pdfs:
        sc = pdf.with_name(pdf.name + ".answer.json")
        need(sc.exists(), f"missing sidecar {sc}")
        side = json.loads(sc.read_text(encoding="utf-8"))
        layouts[side["layout"]] += 1
        dialects[side["dialect"]] += 1
        t = pdf_text(pdf)
        if side["is_scanned_image_only"]:
            scanned += 1
            need(not t, f"scanned PDF has selectable text: {pdf}")
            need(side.get("scan_degradation"), f"scanned PDF lacks degradation params: {pdf}")
        else:
            text += 1
            need(bool(t), f"text PDF has no text: {pdf}")
            norm = lambda x: re.sub(r"-\s+", "-", " ".join(x.split()))  # tolerate line breaks after hyphens
            flat = norm(t)
            for s in side["printed_strings"]:
                need(norm(s) in flat, f"answer says '{s}' is printed but it is not in {pdf}")
        BatteryProfile.model_validate(side["combined_expected_battery_profile"])
    need(scanned >= 12 and text >= 30, f"scanned={scanned}, text={text}")
    need(len(layouts) >= 3 and len(dialects) >= 3, "PDFs do not cover all layouts and dialects")
    answers = list(docs.glob("VV-*/answer.json"))
    need(len(answers) >= 30, f"expected >=30 case answers, found {len(answers)}")
    for ap in answers:
        BatteryProfile.model_validate(json.loads(ap.read_text(encoding="utf-8"))["profile"])
    print("PHASE 1 VALIDATION PASSED")
    print(f"Fleet rows: {len(fleet):,} | measured SoH coverage {measured:.1%}")
    print(f"Cases: {len(answers)} | PDFs: {len(pdfs)} | text: {text} | scanned: {scanned}")
    print("Layouts:", dict(layouts), "| Dialects:", dict(dialects))
    print("Quotas:", quotas)
    print("Every printed value listed in an answer file was found in its text PDF.")
    print("Reminder: all labels and documents are synthetic, not measured vehicle data.")


if __name__ == "__main__":
    main()
