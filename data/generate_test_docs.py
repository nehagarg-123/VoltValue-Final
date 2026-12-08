#!/usr/bin/env python3
"""Generate a hard, stratified corpus of synthetic diagnostic/service PDFs with answer files.

Per case: diagnostic.pdf + service_history.pdf, each with a .answer.json sidecar, plus case-level answer.json.

What makes this corpus a real extraction test (not a regex-friendly demo):
  * 3 layouts (table, narrative, form) x 3 wording dialects (oem, abbrev, retention):
    different labels, value formats (units, fractions, month names), field order and omissions.
  * Scenario quotas: measured-SoH cases, fault cases, missing-field cases, young and old vehicles.
  * Edge cases: no diagnostic report, odometer conflict between documents, odometer in miles.
  * Scans: diagnostic-only, service-only and both scanned, with noise, skew, blur, shading and JPEG artefacts.
Expected answers are computed from what is actually PRINTED. null/[] means "not stated".
Everything is synthetic and must not be presented as OEM or customer data.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import random
import shutil
import textwrap
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ROOT = Path(__file__).resolve().parents[1]
FLEET_PATH = ROOT / "data" / "generated" / "fleet_synthetic.jsonl"
OUT_DIR = ROOT / "data" / "test_docs"
AS_OF = date(2026, 12, 7)
LAYOUTS = ("layout_a_table", "layout_b_narrative", "layout_c_service_form")
DIALECTS = ("oem", "abbrev", "retention")
KM_PER_MILE = 1.609344
SCAN_PATTERN = ("none", "diag", "none", "service", "none", "both")  # cycled by case index
SCENARIOS = ("measured_clean", "measured_fault", "plain", "fault", "missing_fields", "young",
             "old", "measured_missing", "plain", "measured_clean", "fault", "plain")  # 12-cycle

MODEL_VARIANTS = {
    "nexon": ["Tata Nexon EV", "NEXON EV", "Tata Nexon.ev"], "zs": ["MG ZS EV", "MG ZS EV", "ZS EV (MG)"],
    "kona": ["Hyundai Kona Electric", "KONA ELECTRIC", "Hyundai Kona EV"], "tiago": ["Tata Tiago EV", "TIAGO.EV", "Tata Tiago Electric"],
    "comet": ["MG Comet EV", "COMET EV", "MG Comet"], "atto3": ["BYD Atto 3", "ATTO 3", "BYD Atto3 EV"],
}
CHEM_TEXT = {
    "oem": {"LFP": "LFP", "NMC": "NMC", "NCA": "NCA", "OTHER": "Other"},
    "abbrev": {"LFP": "LiFePO4 (LFP)", "NMC": "Li-ion NMC", "NCA": "Li-ion NCA", "OTHER": "OTHER"},
    "retention": {"LFP": "Lithium iron phosphate (LFP)", "NMC": "Nickel manganese cobalt (NMC)", "NCA": "Nickel cobalt aluminium (NCA)", "OTHER": "Other"},
}
CLIMATE_TEXT = {
    "oem": {"hot": "hot", "moderate": "moderate", "cool": "cool"},
    "abbrev": {"hot": "HOT", "moderate": "MODERATE", "cool": "COOL"},
    "retention": {"hot": "Hot and humid (tropical)", "moderate": "Temperate", "cool": "Cool / cold"},
}
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
MONTHS_LONG = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
LABELS = {
    "oem": dict(model="Vehicle", chemistry="Battery chemistry", capacity="Nominal battery capacity", registration="Registration",
                odometer="Odometer", dc="DC fast-charge share", sessions="Total charging sessions", climate="Operating climate",
                soh="Measured battery SOH", faults="Fault codes"),
    "abbrev": dict(model="VEH", chemistry="CELL TYPE", capacity="PACK KWH", registration="REG DATE", odometer="ODO READING",
                   dc="DC CHG SHARE", sessions="CHG SESSIONS", climate="CLIMATE ZONE", soh="SOH (BMS)", faults="DTC"),
    "retention": dict(model="Model", chemistry="Cell chemistry", capacity="Pack size", registration="Registered", odometer="Mileage",
                      dc="Fast-charging share", sessions="Charging sessions logged", climate="Typical climate",
                      soh="Capacity retention", faults="Stored warnings"),
}
MISSING_TEXT = {"oem": "Not recorded", "abbrev": "N/A", "retention": "Not available"}
WORK = ["Periodic service; cabin filter", "Brake fluid change", "Tyre rotation and alignment", "Suspension check",
        "Software update", "Annual service", "Wiper and lamp check", "AC filter replaced"]


def inr_group(n: int) -> str:
    s = str(int(n))
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts + [tail])


# --------------------------------------------------------------------------- fonts / scans
def find_font() -> str:
    cands = [os.environ.get("VV_FONT", ""), "C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/segoeui.ttf",
             "/Library/Fonts/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf",
             "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"]
    try:
        import matplotlib
        cands.append(str(Path(matplotlib.get_data_path()) / "fonts" / "ttf" / "DejaVuSans.ttf"))
    except Exception:
        pass
    for c in cands:
        if c and Path(c).exists():
            return c
    raise SystemExit("No TrueType font found for scanned PDFs. Set VV_FONT=/path/to/font.ttf (any .ttf) and rerun. "
                     "Refusing to fall back to a tiny bitmap font that would make scans unreadable.")


def degrade(img: Image.Image, rng: random.Random) -> tuple[Image.Image, dict[str, float]]:
    """Half the scans are lightly degraded, half heavily (skew, shading, noise, JPEG). Heavy scans are
    still easy for a person to read but typically defeat classic OCR, which is the point of the test."""
    heavy = rng.random() < 0.5
    if heavy:
        angle, blur, noise, shade, specks = rng.uniform(0.8, 2.6), rng.uniform(0.9, 1.5), rng.uniform(14, 24), rng.uniform(0.62, 0.85), (120, 260)
    else:
        angle, blur, noise, shade, specks = rng.uniform(0.3, 1.2), rng.uniform(0.5, 0.9), rng.uniform(6, 12), rng.uniform(0.82, 0.94), (20, 70)
    angle *= rng.choice([-1, 1])
    img = img.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor=(240, 238, 230))
    img = img.filter(ImageFilter.GaussianBlur(blur))
    arr = np.asarray(img).astype(np.float32)
    h, w = arr.shape[:2]
    grad = np.linspace(shade, 1.0, w)[None, :, None] if rng.random() < 0.5 else np.linspace(shade, 1.0, h)[:, None, None]
    nrng = np.random.default_rng(rng.randrange(1 << 30))
    arr = arr * grad + nrng.normal(0, noise, arr.shape)
    for _ in range(rng.randint(*specks)):  # speckles
        x, y, r = nrng.integers(0, w), nrng.integers(0, h), nrng.integers(1, 3)
        arr[max(0, y - r):y + r, max(0, x - r):x + r] -= 60
    out = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    return out, {"severity": "heavy" if heavy else "light", "rotation_deg": round(angle, 2), "blur_px": round(blur, 2),
                 "noise_sigma": round(noise, 1), "min_shade": round(shade, 2), "jpeg_quality": 0}


def make_scanned_pdf(path: Path, title: str, lines: list[str], case_id: str, rng: random.Random) -> dict[str, float]:
    width, height = 1654, 2339
    font_path = find_font()
    font, title_font = ImageFont.truetype(font_path, 30), ImageFont.truetype(font_path, 38)
    image = Image.new("RGB", (width, height), (248, 247, 242))
    draw = ImageDraw.Draw(image)
    draw.rectangle((65, 65, width - 65, height - 65), outline=(38, 55, 70), width=4)
    draw.text((110, 110), title, font=title_font, fill=(18, 48, 71))
    draw.text((110, 175), f"CASE {case_id} | SYNTHETIC SAMPLE | SCANNED COPY", font=font, fill=(90, 90, 90))
    y = 270
    for line in lines:
        if not line:
            y += 24
            continue
        for part in textwrap.wrap(line, width=70, break_on_hyphens=False) or [""]:
            draw.text((115, y), part, font=font, fill=(32, 32, 32))
            y += 49
    image, params = degrade(image, rng)
    q = rng.randint(32, 48) if params['severity'] == 'heavy' else rng.randint(55, 70)
    params["jpeg_quality"] = q
    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=q)
    buf.seek(0)
    tmp = path.with_suffix(".scan.jpg")
    tmp.write_bytes(buf.read())
    c = canvas.Canvas(str(path), pagesize=A4)
    c.drawImage(str(tmp), 0, 0, width=A4[0], height=A4[1], preserveAspectRatio=False)
    c.save()
    tmp.unlink(missing_ok=True)
    return params


# --------------------------------------------------------------------------- document content
def fmt_value(field: str, d: str, p: dict, rng: random.Random, miles: bool) -> tuple[str, Any]:
    """Return (printed text, normalized expected value) for a diagnostic field."""
    if field == "model":
        return p["_model_label"], p["model"]
    if field == "chemistry":
        c = p["battery_chemistry"]
        return CHEM_TEXT[d][c], c
    if field == "capacity":
        v = p["battery_capacity_kwh"]
        return {"oem": f"{v} kWh", "abbrev": f"{v}KWH", "retention": f"{v} kilowatt-hours"}[d], v
    if field == "registration":
        y, m = p["registration_year"], p["registration_month"]
        if m is None:
            return str(y), (y, None)
        return {"oem": f"{m}/{y}", "abbrev": f"{MONTHS[m - 1]}-{y}", "retention": f"{MONTHS_LONG[m - 1]} {y}"}[d], (y, m)
    if field == "odometer":
        km = p["odometer_km"]
        if miles:
            mi = round(km / KM_PER_MILE)
            return f"{inr_group(mi) if d != 'oem' else mi} mi", round(mi * KM_PER_MILE)
        return {"oem": f"{km} km", "abbrev": f"{km:,} KM", "retention": f"{km:,} kilometres"}[d], km
    if field == "dc":
        v = p["dc_fast_charge_pct"]
        return {"oem": f"{v} %", "abbrev": f"{v}% OF SESSIONS", "retention": f"{v} percent of charging sessions"}[d], v
    if field == "sessions":
        v = p["charging_sessions_total"]
        return str(v), v
    if field == "climate":
        c = p["climate"]
        return CLIMATE_TEXT[d][c], c
    if field == "soh":
        v = p["measured_soh_pct"]
        return {"oem": f"{v} %", "abbrev": f"{v}% (BMS)", "retention": f"{v / 100:.3f}"}[d], v
    raise KeyError(field)


FIELDS = ["model", "chemistry", "capacity", "registration", "odometer", "dc", "sessions", "climate", "soh"]
KEYMAP = {"chemistry": "battery_chemistry", "capacity": "battery_capacity_kwh", "dc": "dc_fast_charge_pct", "sessions": "charging_sessions_total",
          "climate": "climate", "soh": "measured_soh_pct"}


def fault_text(d: str, f: dict) -> str:
    code, desc, cat = f.get("code") or "UNKNOWN", f.get("description") or "", f.get("category", "other").capitalize()
    return {"oem": f"{code} | {desc} | {cat}", "abbrev": f"{code} - {desc.upper()}", "retention": f"{code} ({desc})"}[d]


def build_diagnostic(case_id: str, d: str, p: dict, rng: random.Random, miles: bool, no_diag: bool) -> dict[str, Any]:
    """Return {'items': [(label, value_text)], 'sentences': [...], 'printed': [...], 'fields': {...normalized...}}."""
    if no_diag:
        lines = [f"Vehicle: {p['_model_label']}", "Status: No HV battery diagnostic available for this vehicle.",
                 "BMS data not read. Customer-declared details only.", f"Reference: {case_id}-D"]
        return {"items": [("Vehicle", p["_model_label"]), ("Status", "No HV battery diagnostic available for this vehicle."),
                          ("Note", "BMS data not read. Customer-declared details only.")],
                "sentences": [f"Vehicle {p['_model_label']}: no HV battery diagnostic is available. BMS data was not read and only customer-declared details exist."],
                "printed": [p["_model_label"]], "fields": {"model": p["model"], "faults": []}, "notice": True, "ref": f"{case_id}-D"}
    labels = LABELS[d]
    order = FIELDS[:]
    if d != "oem":
        rest = order[1:]
        rng.shuffle(rest)
        order = [order[0]] + rest
    items, sentences, printed, fields = [], [], [], {"faults": []}
    for f in order:
        key = f if f in ("model", "registration", "odometer") else KEYMAP[f]
        raw = p.get("model") if f == "model" else (p["registration_year"] if f == "registration" else p.get(key))
        if f == "odometer":
            raw = p["odometer_km"]
        if raw is None:
            if rng.random() < 0.5:
                continue  # omitted entirely
            items.append((labels[f], MISSING_TEXT[d]))
            sentences.append(f"The {labels[f].lower()} is {MISSING_TEXT[d].lower()}.")
            continue
        text, norm = fmt_value(f, d, p, rng, miles and f == "odometer")
        items.append((labels[f], text))
        printed.append(text)
        if f == "registration":
            fields["registration_year"], fields["registration_month"] = norm
            sentences.append(f"First registered {text}.")
        elif f == "soh":
            fields[key] = norm
            sentences.append(f"The tester reports {labels[f].lower()} of {text}.")
        elif f == "model":
            fields["model"] = norm
            sentences.append(f"Vehicle presented: {text}.")
        else:
            fields[key if f != "odometer" else "odometer_km"] = norm
            sentences.append(f"The {labels[f].lower()} is {text}.")
    faults = p.get("faults") or []
    if faults:
        ftxt = [fault_text(d, f) for f in faults]
        items.append((labels["faults"], "; ".join(ftxt)))
        sentences.append(f"{labels['faults']}: " + "; ".join(ftxt) + ".")
        printed += [f.get("code") or "" for f in faults if f.get("code")]
        fields["faults"] = [{"code": f.get("code"), "description": f.get("description"), "category": f.get("category")} for f in faults]
    else:
        none_txt = {"oem": "No active battery fault codes listed", "abbrev": "NONE", "retention": "No warnings stored"}[d]
        items.append((labels["faults"], none_txt))
        sentences.append(f"{labels['faults']}: {none_txt.lower()}.")
    return {"items": items, "sentences": sentences, "printed": [x for x in printed if x], "fields": fields, "ref": f"{case_id}-D"}


def build_service(case_id: str, d: str, p: dict, row: dict, rng: random.Random, svc_km: int) -> dict[str, Any]:
    age = max(0.6, row["age_years"])
    n = max(2, min(8, int(age * 0.9) + 1))
    visits = []
    for k in range(1, n + 1):
        yrs = age * k / n - rng.uniform(0, min(0.3, age / n / 2)) * (k < n)
        months_ago = max(1, int(round((age - yrs) * 12))) if k < n else rng.randint(1, 9)
        y, m = AS_OF.year - (months_ago // 12), AS_OF.month - (months_ago % 12)
        if m <= 0:
            y, m = y - 1, m + 12
        km = svc_km if k == n else int(svc_km * k / n * rng.uniform(0.92, 1.04))
        visits.append((m, y, km, rng.choice(WORK)))
    visits.sort(key=lambda v: v[2])
    visits[-1] = (visits[-1][0], visits[-1][1], svc_km, visits[-1][3])
    label = {"oem": "Registration year", "abbrev": "REG YEAR", "retention": "Year of registration"}[d]
    items = [({"oem": "Vehicle", "abbrev": "VEH", "retention": "Model"}[d], p["_model_label"]), (label, str(p["registration_year"]))]
    printed = [p["_model_label"], str(p["registration_year"])]
    sentences = [f"Service record for {p['_model_label']}, registration year {p['registration_year']}."]
    fields = {"model": p["model"], "registration_year": p["registration_year"], "battery_events": []}
    latest_label = {"oem": "Latest odometer", "abbrev": "LAST ODO", "retention": "Last recorded mileage"}[d]
    lt = {"oem": f"{svc_km} km", "abbrev": f"{svc_km:,} KM", "retention": f"{svc_km:,} kilometres"}[d]
    items.append((latest_label, lt))
    printed.append(lt)
    sentences.append(f"The {latest_label.lower()} is {lt}.")
    if p.get("base_value_inr") is not None:
        v = p["base_value_inr"]
        vt = {"oem": f"INR {v}", "abbrev": f"{v:,} INR", "retention": f"Rs. {inr_group(v)}"}[d]
        items.append(({"oem": "Indicative market value (before battery adjustment)", "abbrev": "VALUE", "retention": "Indicative value"}[d], vt))
        printed.append(vt)
        sentences.append(f"Indicative value before any battery adjustment: {vt}.")
        fields["base_value_inr"] = v
    vis_lines = [f"{m:02d}/{y}  {km:,} km  {w}" for m, y, km, w in visits]
    ev = p.get("battery_events") or []
    fields["battery_events"] = list(ev)
    return {"items": items, "sentences": sentences, "printed": printed, "fields": fields, "visits": vis_lines, "events": ev, "ref": f"{case_id}-S"}


def render_lines(layout: str, kind: str, doc: dict) -> list[str]:
    if layout == "layout_b_narrative":
        body = textwrap.wrap(" ".join(doc["sentences"]), 90, break_on_hyphens=False)
        extra = []
    else:
        body = [f"{a}: {b}" for a, b in doc["items"]]
        extra = []
    if kind == "service_history":
        extra += ["", "Service visits:"] + doc["visits"]
        extra += ["", "Battery / BMS / coolant events:"] + ([f"- {e}" for e in doc["events"]] if doc["events"] else ["- none recorded"])
    head = {"layout_a_table": ["VOLTDIAG / VOLTSERVICE REPORT"], "layout_b_narrative": ["NORTHSTAR EV SERVICE"],
            "layout_c_service_form": ["E-MOBILITY WORKSHOP / TECHNICAL RECORD", "=" * 54]}[layout]
    tail = ["", f"Reference: {doc['ref']}", "Synthetic sample document for software testing."]
    return head + [""] + body + extra + tail


def make_text_pdf(path: Path, title: str, layout: str, kind: str, doc: dict) -> None:
    ss = getSampleStyleSheet()
    ts = ParagraphStyle("t", parent=ss["Title"], fontName="Helvetica-Bold", fontSize=14, leading=18, alignment=0, textColor=colors.HexColor("#123047"), spaceAfter=8)
    bs = ParagraphStyle("b", parent=ss["BodyText"], fontName="Helvetica", fontSize=9.5, leading=14, spaceAfter=4)
    cs = ParagraphStyle("c", parent=bs, fontSize=8.5, leading=11, spaceAfter=0)
    esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    story = [Paragraph(esc(title), ts), Spacer(1, 3 * mm)]
    if layout == "layout_a_table":
        story += [Paragraph("VOLTDIAG / VOLTSERVICE REPORT", bs), Paragraph("Synthetic sample document for software testing.", bs), Spacer(1, 2 * mm)]
        rows = [[Paragraph("<b>Field</b>", cs), Paragraph("<b>Recorded value</b>", cs)]] + [[Paragraph(esc(a), cs), Paragraph(esc(b), cs)] for a, b in doc["items"]]
        t = Table(rows, colWidths=[52 * mm, 108 * mm], repeatRows=1)
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#CFE0EA")), ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#9AA8B2")),
                               ("BACKGROUND", (0, 1), (-1, -1), colors.HexColor("#F3F7F8")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
        story += [t]
        if kind == "service_history":
            story += [Spacer(1, 4 * mm), Paragraph("<b>Service visits</b>", bs)] + [Paragraph(esc(v), bs) for v in doc["visits"]]
            story += [Spacer(1, 2 * mm), Paragraph("<b>Battery / BMS / coolant events</b>", bs)] + [Paragraph(esc("- " + e), bs) for e in (doc["events"] or ["none recorded"])]
        story += [Spacer(1, 3 * mm), Paragraph(f"Reference: {doc['ref']}", bs)]
    else:
        for line in render_lines(layout, kind, doc):
            story.append(Paragraph(esc(line).replace("  ", "&nbsp;&nbsp;") or "&nbsp;", bs))
    SimpleDocTemplate(str(path), pagesize=A4, rightMargin=18 * mm, leftMargin=18 * mm, topMargin=18 * mm, bottomMargin=18 * mm).build(story)


# --------------------------------------------------------------------------- case selection
def matches(scn: str, r: dict) -> bool:
    p = r["profile"]
    if p["model"] is None or p["odometer_km"] is None or p["model"] not in MODEL_VARIANTS:
        return False
    m, fl = p["measured_soh_pct"] is not None, bool(p["faults"])
    return {"measured_clean": m and not fl, "measured_fault": m and fl, "plain": not m and not fl, "fault": not m and fl,
            "missing_fields": p["climate"] is None or p["dc_fast_charge_pct"] is None, "young": r["age_years"] < 2.0,
            "old": r["age_years"] > 7.0, "measured_missing": m and (p["climate"] is None or p["dc_fast_charge_pct"] is None)}[scn]


def load_fleet(path: Path) -> list[dict]:
    if not path.exists():
        raise SystemExit(f"Fleet dataset not found: {path}\nRun: python ml/simulate_fleet.py --n 5000")
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def merge_expected(model: str, diag: dict, svc: dict, odo_values_km: list[int]) -> dict[str, Any]:
    df, sf = diag["fields"], svc["fields"]
    prof = {"model": model, "battery_chemistry": df.get("battery_chemistry"), "battery_capacity_kwh": df.get("battery_capacity_kwh"),
            "registration_year": df.get("registration_year") or sf.get("registration_year"), "registration_month": df.get("registration_month"),
            "odometer_km": max(odo_values_km) if odo_values_km else None, "dc_fast_charge_pct": df.get("dc_fast_charge_pct"),
            "charging_sessions_total": df.get("charging_sessions_total"), "climate": df.get("climate"), "measured_soh_pct": df.get("measured_soh_pct"),
            "faults": df.get("faults", []), "base_value_inr": sf.get("base_value_inr"), "battery_events": sf.get("battery_events", [])}
    return prof


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--count", type=int, default=36, help="paired cases; >=30 and divisible by 12 is best (default 36)")
    ap.add_argument("--seed", type=int, default=20261208)
    ap.add_argument("--fleet", type=Path, default=FLEET_PATH)
    ap.add_argument("--out", type=Path, default=OUT_DIR)
    a = ap.parse_args()
    if a.count < 30 or a.count % 3:
        ap.error("--count must be >=30 and divisible by 3")
    fleet = load_fleet(a.fleet)
    rng = random.Random(a.seed)
    a.out.mkdir(parents=True, exist_ok=True)
    for old in a.out.glob("VV-*"):
        shutil.rmtree(old, ignore_errors=True)
    used: set[int] = set()
    manifest, tag_counts = [], {}
    per_layout = a.count // 3
    for i in range(a.count):
        scn = SCENARIOS[i % 12]
        pool = [k for k, r in enumerate(fleet) if k not in used and matches(scn, r)]
        if not pool:
            raise SystemExit(f"No fleet row matches scenario '{scn}'. Generate a larger fleet.")
        idx = rng.choice(pool)
        used.add(idx)
        row = fleet[idx]
        p = dict(row["profile"])
        p["_model_label"] = rng.choice(MODEL_VARIANTS[p["model"]])
        case_id, layout, dialect = f"VV-{i + 1:03d}", LAYOUTS[min(2, i // per_layout)], DIALECTS[i % 3]
        no_diag, conflict, miles = (i % 9 == 4), (i % 12 == 6), (i % 12 == 9)
        scan = SCAN_PATTERN[i % 6]
        tags = [scn] + [t for t, on in (("no_diagnostic", no_diag), ("odometer_conflict", conflict), ("odometer_miles", miles)) if on]
        km = p["odometer_km"]
        svc_km = km + (rng.choice([-1, 1]) * rng.randint(250, 1800) if conflict else 0)
        svc_km = max(500, svc_km)
        drng = random.Random(rng.randrange(1 << 30))
        diag = build_diagnostic(case_id, dialect, p, drng, miles, no_diag)
        svc = build_service(case_id, dialect, p, row, drng, svc_km)
        odo = [svc_km]
        if not no_diag and "odometer_km" in diag["fields"]:
            odo.append(diag["fields"]["odometer_km"])
        combined = merge_expected(p["model"], diag, svc, odo)
        case_dir = a.out / case_id
        case_dir.mkdir(parents=True, exist_ok=True)
        gt = {k: row[k] for k in ("true_soh_pct", "calendar_fade_pct", "cycle_fade_pct", "climate_fade_pct", "fault_fade_pct", "fade_multiplier", "hidden_offset_pct",
                                   "battery_chemistry", "battery_capacity_kwh")}
        for kind, doc in (("diagnostic", diag), ("service_history", svc)):
            scanned = scan == "both" or (scan == "diag" and kind == "diagnostic") or (scan == "service" and kind == "service_history")
            fname = f"{kind}.pdf"
            title = "EV BATTERY DIAGNOSTIC REPORT" if kind == "diagnostic" else "EV BATTERY SERVICE HISTORY"
            degr = None
            if scanned:
                degr = make_scanned_pdf(case_dir / fname, title, render_lines(layout, kind, doc), case_id, drng)
            else:
                make_text_pdf(case_dir / fname, title, layout, kind, doc)
            side = {"case_id": case_id, "document_file": fname, "document_kind": kind, "layout": layout, "dialect": dialect,
                    "scenario_tags": tags, "is_scanned_image_only": scanned, "scan_degradation": degr,
                    "printed_strings": doc["printed"], "expected_document_fields": doc["fields"],
                    "combined_expected_battery_profile": combined, "ground_truth": gt,
                    "notice": "Synthetic benchmark answer. Latent true SoH is simulator-generated, not a measured vehicle value."}
            (case_dir / f"{fname}.answer.json").write_text(json.dumps(side, indent=2, ensure_ascii=False), encoding="utf-8")
        (case_dir / "answer.json").write_text(json.dumps({
            "case_id": case_id, "layout": layout, "dialect": dialect, "scenario_tags": tags, "scan_mode": scan,
            "documents": ["diagnostic.pdf", "service_history.pdf"], "profile": combined, "ground_truth": gt,
            "scoring_notes": ["null / [] means not stated; predicting a value for a null field counts as a hallucination",
                              "faults are compared by (code, category); descriptions are free text",
                              "battery_events are not scored",
                              "odometer_km is the highest reading across both documents, converted from miles when printed in miles",
                              "climate synonyms: 'Hot and humid (tropical)'=hot, 'Temperate'=moderate, 'Cool / cold'=cool; 'Capacity retention 0.846' = 84.6 %"],
            "notice": "Synthetic benchmark answer."}, indent=2, ensure_ascii=False), encoding="utf-8")
        for t in tags + [f"layout:{layout}", f"dialect:{dialect}", f"scan:{scan}"]:
            tag_counts[t] = tag_counts.get(t, 0) + 1
        manifest.append({"case_id": case_id, "layout": layout, "dialect": dialect, "scan_mode": scan, "scenario_tags": tags, "folder": case_id})
    scanned_pdfs = sum(2 if m["scan_mode"] == "both" else (0 if m["scan_mode"] == "none" else 1) for m in manifest)
    (a.out / "manifest.json").write_text(json.dumps({
        "cases": len(manifest), "diagnostic_pdfs": len(manifest), "service_history_pdfs": len(manifest), "total_pdfs": 2 * len(manifest),
        "scanned_image_only_pdfs": scanned_pdfs, "layouts": list(LAYOUTS), "dialects": list(DIALECTS), "seed": a.seed,
        "tag_counts": dict(sorted(tag_counts.items())), "cases_manifest": manifest,
        "notice": "All reports and labels are synthetic. Do not represent them as OEM reports or measured customer data."}, indent=2), encoding="utf-8")
    print(f"Generated {len(manifest)} cases ({2 * len(manifest)} PDFs, {scanned_pdfs} scanned) in {a.out}")
    for k, v in sorted(tag_counts.items()):
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
