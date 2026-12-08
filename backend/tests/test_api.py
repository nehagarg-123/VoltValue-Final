def test_health_and_create_list(client):
    h = client.get("/api/health").json()
    assert h["database"] == "ok"
    assert h["model"]["ready"] is True
    assert "rules" in h["extractors"]
    r = client.post("/api/appraisals", json={"label": "t", "profile": {"model": "nexon", "odometer_km": 1000}})
    assert r.status_code == 201
    assert any(a["id"] == r.json()["id"] for a in client.get("/api/appraisals").json())
