from app import extraction_routes
from app.config import Settings
from app.schemas import BatteryProfile
from tests.conftest import DIAG, make_pdf


def test_extract_works_without_llm_and_quotes_evidence(client):
    r = client.post("/extract", files={"file": ("report.pdf", make_pdf(DIAG), "application/pdf")},
                    data={"kind": "diagnostic", "label": "Test vehicle"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["profile"]["odometer_km"] == 52310
    assert body["profile"]["model"] == "nexon"
    assert body["profile"]["measured_soh_pct"] is None  # "Not recorded" must stay null
    assert body["fields"]["odometer_km"]["source"] == "rules"
    assert "52310" in body["fields"]["odometer_km"]["evidence"]
    assert client.get(f"/api/appraisals/{body['appraisal_id']}").json()["profile"]["model"] == "nexon"


def test_llm_cross_check_raises_confidence_and_flags_disagreement(client, monkeypatch):
    def fake_llm(pdf_bytes, text, settings):
        assert b"%PDF" in pdf_bytes[:10]
        return BatteryProfile(model="nexon", odometer_km=52310, battery_capacity_kwh=30.2), "gemini_text"
    monkeypatch.setattr(extraction_routes, "extract_profile", fake_llm)
    monkeypatch.setattr(extraction_routes, "get_settings", lambda: Settings(gemini_api_key="test", llm_mode="auto"))
    body = client.post("/extract", files={"file": ("r.pdf", make_pdf(DIAG), "application/pdf")}).json()
    assert body["fields"]["odometer_km"]["source"] == "rules+llm"
    assert body["fields"]["odometer_km"]["confidence"] >= 0.95
    assert body["fields"]["battery_capacity_kwh"]["needs_review"] is True
    assert body["fields"]["battery_capacity_kwh"]["value"] == 40.5  # evidence-anchored parser value kept


def test_extract_rejects_non_pdf(client):
    r = client.post("/extract", files={"file": ("report.txt", b"not a pdf", "text/plain")})
    assert r.status_code == 415
