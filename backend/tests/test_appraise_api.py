from tests.conftest import DIAG, SERVICE, make_pdf


def _appraise(client, **data):
    files = [("files", ("diagnostic.pdf", make_pdf(DIAG), "application/pdf")),
             ("files", ("service.pdf", make_pdf(SERVICE), "application/pdf"))]
    return client.post("/api/appraise", files=files, data=data)


def test_multi_document_appraisal_end_to_end(client):
    r = _appraise(client, vin="MAT123456AB789012")
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["status"] == "priced"
    assert b["vin"] == "MAT123456AB789012"
    assert b["profile"]["base_value_inr"] == 800000  # from the service history
    assert b["profile"]["dc_fast_charge_pct"] == 18.0  # from the diagnostic report
    assert len(b["extraction"]["documents"]) == 2
    codes = {f["code"] for f in b["pricing"]["risk_flags"]}
    assert "odometer_rollback" in codes  # 31,000 km -> 29,500 km in the service visits
    assert b["pricing"]["decision"]["code"] == "hold"
    assert sum(w["amount_inr"] for w in b["pricing"]["waterfall"][:-1]) == b["pricing"]["offer_inr"]
    rows = client.get("/appraisals").json()
    assert next(x for x in rows if x["id"] == b["appraisal_id"])["prediction"]["offer_inr"] == b["pricing"]["offer_inr"]


def test_missing_base_value_saves_estimate_with_pending_offer(client):
    r = client.post("/api/appraise", files={"file": ("d.pdf", make_pdf(DIAG), "application/pdf")})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["status"] == "estimated"
    assert b["pricing"] is None
    assert "base_value_inr is required" in b["pricing_error"]


def test_review_verification_and_monitoring_loop(client):
    b = _appraise(client).json()
    aid = b["appraisal_id"]
    prof = {**b["profile"], "odometer_km": 52500}
    r = client.put(f"/api/appraisals/{aid}/review", json={"profile": prof, "actor": "Asha", "verified_fields": ["model"]})
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["extraction"]["fields"]["odometer_km"]["source"] == "manual"
    assert rep["audit"][-1]["action"] == "review" and rep["audit"][-1]["actor"] == "Asha"
    assert [h["trigger"] for h in rep["history"]] == ["initial", "review"]
    r = client.post(f"/api/appraisals/{aid}/verification", json={"measured_soh_pct": 90.0, "technician": "Ravi"})
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["verifications"][0]["predicted_p50"] is not None
    assert rep["estimate"]["evidence"]["tier"] == "A"
    mon = client.get("/api/model/monitoring").json()
    assert mon["n"] >= 1 and "mae_pct_points" in mon


def test_quick_appraisal_and_portfolio(client):
    r = client.post("/api/appraisals/quick", json={"label": "walk-in", "profile": {
        "model": "tiago", "registration_year": 2023, "odometer_km": 30000, "base_value_inr": 500000}})
    assert r.status_code == 200, r.text
    assert r.json()["estimate"]["evidence"]["tier"] == "C"
    assert r.json()["pricing"]["pricing_basis"] == "peer_relative"
    p = client.get("/api/portfolio").json()
    assert p["summary"]["appraisals"] >= 1 and p["items"]


def test_validation_errors(client):
    assert _appraise(client, vin="BAD").status_code == 422
    assert client.post("/api/appraise", files={"file": ("x.pdf", b"hello", "application/pdf")}).status_code == 415
    assert client.post("/api/appraisals/quick", json={"profile": {"measured_soh_pct": 150}}).status_code == 422
    assert client.get("/api/appraisals/999999/report").status_code == 404
    assert client.post("/api/samples/../../etc/appraise").status_code == 404


def test_demo_sample_is_labelled(client):
    r = client.post("/api/samples/VV-001/appraise")
    assert r.status_code == 200, r.text
    assert r.json()["is_demo"] is True and r.json()["label"].startswith("DEMO")
    aid = r.json()["appraisal_id"]
    assert client.delete(f"/api/appraisals/{aid}").status_code == 204
