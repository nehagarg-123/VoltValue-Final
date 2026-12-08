FULL = {
    "model": "nexon", "battery_chemistry": "LFP", "battery_capacity_kwh": 40.5, "registration_year": 2022,
    "registration_month": 5, "odometer_km": 52000, "dc_fast_charge_pct": 18, "charging_sessions_total": 1200,
    "climate": "hot", "measured_soh_pct": None, "faults": [], "base_value_inr": 700000, "battery_events": [],
}


def _est(client, **changes):
    r = client.post("/estimate", json={**FULL, **changes})
    assert r.status_code == 200, r.text
    d = r.json()
    assert 0 <= d["soh_p10"] <= d["soh_p50"] <= d["soh_p90"] <= 100
    return d


def test_estimate_returns_calibrated_explained_range(client):
    d = _est(client)
    assert d["confidence"] in {"high", "medium", "low"}
    assert d["evidence"]["tier"] == "B"
    assert d["drivers"] and all("label" in x and "contribution" in x for x in d["drivers"])
    assert d["model_version"].startswith("lgbm-monotone")
    assert "synthetic data only" in d["synthetic_model_warning"]
    assert d["projection"]["points"][-1]["soh_p50"] <= d["projection"]["points"][0]["soh_p50"]
    assert 1 <= d["peer_benchmark"]["percentile"] <= 99


def test_missing_data_widens_range_instead_of_guessing(client):
    full = _est(client)
    empty = client.post("/estimate", json={}).json()
    assert empty["evidence"]["tier"] == "C"
    assert empty["interval_width_pct_points"] > full["interval_width_pct_points"] * 1.5
    assert empty["confidence"] == "low"


def test_measured_soh_is_fused_and_narrows_range(client):
    usage = _est(client)
    measured = _est(client, measured_soh_pct=usage["soh_p50"])
    assert measured["evidence"]["tier"] == "A"
    assert measured["interval_width_pct_points"] < usage["interval_width_pct_points"]
    assert measured["measurement"]["conflict"] is False


def test_conflicting_measurement_is_flagged_and_widens(client):
    d = _est(client, measured_soh_pct=99.5, odometer_km=150000, registration_year=2018)
    assert d["measurement"]["conflict"] is True
    assert d["confidence"] == "low"
    assert d["soh_p90"] >= 98  # range still covers the reported measurement


def test_more_mileage_never_raises_soh(client):
    vals = [_est(client, odometer_km=km)["usage_prior"]["p50"] for km in (20000, 60000, 120000)]
    assert vals[0] >= vals[1] >= vals[2]


def test_out_of_distribution_is_flagged(client):
    d = _est(client, registration_year=2010, odometer_km=420000)
    assert d["out_of_distribution"]
    assert d["confidence"] == "low"
