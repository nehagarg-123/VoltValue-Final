"""Tests run on a throwaway SQLite database with the LLM disabled (no network, no API key needed)."""
import os
from pathlib import Path

DB = Path(__file__).resolve().parents[1] / "test.db"
os.environ["DATABASE_URL"] = f"sqlite:///{DB.as_posix()}"
os.environ["LLM_MODE"] = "off"
if DB.exists():
    DB.unlink()

import pymupdf as fitz  # noqa: E402
import pytest  # noqa: E402


def make_pdf(text: str) -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    y = 72
    for line in text.splitlines():
        page.insert_text((72, y), line, fontsize=10)
        y += 14
    data = doc.tobytes()
    doc.close()
    return data


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        yield c


DIAG = """EV BATTERY DIAGNOSTIC REPORT
Vehicle: Tata Nexon EV
Battery chemistry: LFP
Nominal battery capacity: 40.5 kWh
Registration: 6/2022
Odometer: 52310 km
DC fast-charge share: 18.0 %
Total charging sessions: 1200
Operating climate: hot
Measured battery SOH: Not recorded
Fault codes: No active battery fault codes listed
Reference: TEST-D"""

SERVICE = """EV BATTERY SERVICE HISTORY
Vehicle: Tata Nexon EV
Registration year: 2022
Latest odometer: 52310 km
Indicative market value (before battery adjustment): INR 800000
Service visits:
07/2023  15,000 km  Annual service
07/2024  31,000 km  Annual service
07/2025  29,500 km  Annual service
Battery / BMS / coolant events:
- none recorded
Reference: TEST-S"""
