"""Deterministic, evidence-tracking parser for EV diagnostic reports and service histories.

Works without any external API on PDFs that have a text layer. Every extracted value carries the
exact snippet it came from, so a human reviewer can verify it, and so LLM output can be cross-checked.
Handles table, narrative and colon layouts plus OEM / abbreviated / retention wording, km or miles,
and Indian digit grouping (e.g. "Rs. 15,15,688").
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

KM_PER_MILE = 1.609344
NULL_TOKENS = r"(?:not\s+recorded|not\s+available|n/?a\b|none\b|unknown|not\s+stated|-\s)"
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}

MODEL_PATTERNS = [
    ("nexon", r"\bnexon\b"),
    ("tiago", r"\btiago\b"),
    ("comet", r"\bcomet\b"),
    ("atto3", r"\batto\s*-?\s*3\b"),
    ("zs", r"\b(?:mg\s+)?zs\s*(?:ev)?\b"),
    ("kona", r"\bkona\b"),
]

CONNECT = r"\s*(?::|\bis\b|\bof\b|\bat\b)?\s*"


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("|", " | ")).strip()


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def _find(flat: str, labels: str, value: str, flags=re.I):
    """Return (match, is_null) for 'LABEL [connector] VALUE' or 'LABEL [connector] <null token>'."""
    m = re.search(rf"(?:{labels}){CONNECT}{value}", flat, flags)
    if m:
        return m, False
    n = re.search(rf"(?:{labels}){CONNECT}{NULL_TOKENS}", flat, flags)
    return n, bool(n)


def _snippet(flat: str, m: re.Match, pad: int = 0) -> str:
    return flat[max(0, m.start() - pad): m.end() + pad].strip()


def _put(out: dict, field: str, value: Any, evidence: str, confidence: float, note: str | None = None):
    out[field] = {"value": value, "evidence": evidence[:160], "confidence": confidence, "source": "rules"}
    if note:
        out[field]["note"] = note


def detect_kind(text: str) -> str:
    head = text[:400].lower()
    if "service history" in head or "service record" in head:
        return "service_history"
    if "diagnostic" in head or "soh" in head:
        return "diagnostic"
    return "other"


def parse_service_visits(text: str) -> list[dict[str, Any]]:
    visits = []
    for m in re.finditer(r"(?m)^\s*(\d{1,2})/(\d{4})\s+([\d,]+)\s*(km|kms|kilometres|mi|miles)\b\s*(.*)$", text, re.I):
        km = _num(m.group(3))
        if m.group(4).lower().startswith("mi"):
            km *= KM_PER_MILE
        visits.append({"date": f"{int(m.group(2)):04d}-{int(m.group(1)):02d}", "odometer_km": int(round(km)), "description": m.group(5).strip()})
    return visits


def parse_battery_events(text: str) -> list[str]:
    m = re.search(r"battery\s*/\s*bms\s*/\s*coolant events:?\s*\n(.*?)(?:\n\s*reference:|\Z)", text, re.I | re.S)
    if not m:
        return []
    events = []
    for line in m.group(1).splitlines():
        line = line.strip().lstrip("-•").strip()
        if line and not re.match(r"none recorded|synthetic sample", line, re.I):
            events.append(line)
    return events


def _fault_category(desc: str, explicit: str | None) -> str:
    s = f"{explicit or ''} {desc}".lower()
    if re.search(r"thermal|temp", s):
        return "thermal"
    if re.search(r"isolation|\biso\b|_iso", s):
        return "isolation"
    if re.search(r"imbalance|cell delta|cell_delta|voltage", s):
        return "imbalance"
    return "other"


def parse_faults(flat: str) -> tuple[list[dict], str | None, bool]:
    """Return (faults, evidence, explicitly_none)."""
    faults, evid = [], []
    for m in re.finditer(r"\b([A-Z]{2,5}(?:_[A-Z0-9]+)+|[PBCU][0-9A-F]{4})\b\s*(?:\||-|–|:)?\s*([^|.]{0,80}?)(?:\s*\|\s*(thermal|isolation|imbalance|other))?(?=\s*(?:\.|$|reference|\|| [A-Z][a-z]+:))", flat, re.I):
        code = m.group(1).upper()
        if code in {f["code"] for f in faults}:
            continue
        desc = m.group(2).strip(" -|")
        faults.append({"code": code, "description": desc or None, "category": _fault_category(code + " " + desc, m.group(3))})
        evid.append(m.group(0).strip())
    none = bool(re.search(r"no (?:active )?(?:battery )?(?:fault codes|warnings)|(?:dtc|fault codes)\s*:?\s*none", flat, re.I))
    return faults, ("; ".join(evid) if evid else None), none and not faults


def parse_text(text: str, as_of: date | None = None) -> dict[str, Any]:
    """Parse one document. Returns {"fields": {field: meta}, "nulls": [...], "service_visits", "battery_events", "kind"}."""
    as_of = as_of or date.today()
    flat = _flat(text)
    out: dict[str, dict] = {}
    nulls: list[str] = []

    # Vehicle model: unique supported-model mention.
    hits = []
    for model, pat in MODEL_PATTERNS:
        m = re.search(pat, flat, re.I)
        if m and (model != "zs" or re.search(r"\bmg\s+zs|\bzs\s+ev", flat, re.I)):
            hits.append((model, m))
    def model_line(m: re.Match) -> str:
        # Quote the whole source line containing the model name (not a mid-word slice).
        for line in text.splitlines():
            if re.search(re.escape(m.group(0)), line, re.I):
                return line.strip()
        return m.group(0)

    if len({h[0] for h in hits}) == 1:
        _put(out, "model", hits[0][0], model_line(hits[0][1]), 0.9)
    elif len(hits) > 1:
        _put(out, "model", hits[0][0], model_line(hits[0][1]), 0.4, "Several vehicle models mentioned; verify")

    # Chemistry
    chem_lbl = r"battery chemistry|cell chemistry|cell type|chemistry"
    m, is_null = _find(flat, chem_lbl, r"([^.|]{0,40}?\b(LFP|LiFePO4|lithium iron phosphate|NMC|NCA)\b)")
    if m and not is_null:
        tok = m.group(2).upper()
        val = "LFP" if tok in ("LFP", "LIFEPO4", "LITHIUM IRON PHOSPHATE") else tok
        _put(out, "battery_chemistry", val, m.group(0), 0.92)
    elif is_null:
        nulls.append("battery_chemistry")

    # Capacity
    m, is_null = _find(flat, r"nominal battery capacity|battery capacity|pack size|pack kwh|pack capacity|usable capacity", r"(\d{1,3}(?:\.\d+)?)\s*(?:kwh|kilowatt[- ]hours?)\b")
    if m and not is_null:
        _put(out, "battery_capacity_kwh", float(m.group(1)), m.group(0), 0.93)
    elif is_null:
        nulls.append("battery_capacity_kwh")

    # Registration date
    reg_lbl = r"first registered|registration year|year of registration|registration date|reg date|reg year|registered|registration"
    m = re.search(rf"(?:{reg_lbl}){CONNECT}(?:(\d{{1,2}})/(\d{{4}})|([A-Za-z]{{3,9}})[ -](\d{{4}})|(\d{{4}}))", flat, re.I)
    if m:
        if m.group(1):
            year, month = int(m.group(2)), int(m.group(1))
        elif m.group(3) and m.group(3)[:3].lower() in MONTHS:
            year, month = int(m.group(4)), MONTHS[m.group(3)[:3].lower()]
        else:
            year, month = int(m.group(5) or m.group(4)), None
        if 2005 <= year <= as_of.year + 1:
            _put(out, "registration_year", year, m.group(0), 0.93)
            if month and 1 <= month <= 12:
                _put(out, "registration_month", month, m.group(0), 0.9)

    # Odometer: all labelled readings; keep the highest (latest) one, converted to km.
    odo_lbl = r"latest odometer|last recorded mileage|last odo|odo reading|odometer|mileage"
    readings = []
    for m in re.finditer(rf"(?:{odo_lbl}){CONNECT}([\d,]+(?:\.\d+)?)\s*(km|kms|kilometres|kilometers|mi|miles)\b", flat, re.I):
        km = _num(m.group(1))
        miles = m.group(2).lower().startswith("mi")
        readings.append((km * KM_PER_MILE if miles else km, m.group(0), miles))
    if readings:
        km, ev, miles = max(readings, key=lambda r: r[0])
        _put(out, "odometer_km", int(round(km)), ev, 0.93, "Converted from miles" if miles else None)

    # DC fast-charge share
    m, is_null = _find(flat, r"dc fast-charge share|dc fast charge share|fast-charging share|fast charging share|dc chg share", r"(\d{1,3}(?:\.\d+)?)\s*(?:%|percent)")
    if m and not is_null:
        v = float(m.group(1))
        if 0 <= v <= 100:
            _put(out, "dc_fast_charge_pct", v, m.group(0), 0.93)
    elif is_null:
        nulls.append("dc_fast_charge_pct")

    # Charging sessions
    m, is_null = _find(flat, r"total charging sessions|charging sessions logged|chg sessions|charging sessions", r"(\d[\d,]*)\b(?!\s*(?:%|percent|km))")
    if m and not is_null:
        _put(out, "charging_sessions_total", int(_num(m.group(1))), m.group(0), 0.9)
    elif is_null:
        nulls.append("charging_sessions_total")

    # Climate
    m, is_null = _find(flat, r"operating climate|typical climate|climate zone|climate", r"(hot(?: and humid)?|tropical|humid|moderate|temperate|mild|cool|cold)\b")
    if m and not is_null:
        tok = m.group(1).lower()
        val = "hot" if tok.startswith(("hot", "trop", "humid")) else "moderate" if tok in ("moderate", "temperate", "mild") else "cool"
        _put(out, "climate", val, m.group(0), 0.9)
    elif is_null:
        nulls.append("climate")

    # Measured SoH (or capacity retention as a fraction / percentage)
    soh_lbl = r"measured battery soh|tester reports measured battery soh|soh \(bms\)|state of health|battery soh|capacity retention|\bsoh\b"
    m, is_null = _find(flat, soh_lbl, r"(\d{1,3}(?:\.\d+)?|0?\.\d+)\s*(%|percent)?")
    if m and not is_null:
        v = float(m.group(1))
        note = None
        if v <= 1.0 and "retention" in m.group(0).lower():
            v, note = round(v * 100, 2), "Capacity retention fraction converted to %"
        if 30 <= v <= 100:
            _put(out, "measured_soh_pct", v, m.group(0), 0.92, note)
    elif is_null:
        nulls.append("measured_soh_pct")

    # Base / indicative value
    val_lbl = r"indicative market value \(before battery adjustment\)|indicative value before any battery adjustment|indicative market value|indicative value|market value|\bvalue\b"
    m = re.search(rf"(?:{val_lbl}){CONNECT}(?:(?:INR|Rs\.?|₹)\s*([\d,]+)|([\d,]+)\s*(?:INR|Rs\b))", flat, re.I)
    if m:
        v = int(_num(m.group(1) or m.group(2)))
        if v > 0:
            _put(out, "base_value_inr", v, m.group(0), 0.9)

    faults, f_ev, none = parse_faults(flat)
    if faults:
        _put(out, "faults", faults, f_ev or "", 0.88)
    elif none:
        _put(out, "faults", [], re.search(r"no (?:active )?(?:battery )?(?:fault codes|warnings)[^.|]*|(?:dtc|fault codes)\s*:?\s*none", flat, re.I).group(0), 0.9)

    events = parse_battery_events(text)
    if events:
        _put(out, "battery_events", events, "; ".join(events), 0.85)

    return {"kind": detect_kind(text), "fields": out, "nulls": nulls,
            "service_visits": parse_service_visits(text), "battery_events": events}
