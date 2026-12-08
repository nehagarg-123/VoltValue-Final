from app.pricing import calculate_price

CFG = {
    "currency": "INR", "default_pack_cost_per_kwh_inr": 1000, "pack_cost_by_model_inr": {},
    "pricing_basis": "peer_relative", "degradation_discount_multiplier": 1, "premium_share": 0.5,
    "premium_cap_pct_of_base": 3.0, "uncertainty_reserve_rate": 0.5,
    "fault_reserve_inr": {"thermal": 10000, "isolation": 20000, "imbalance": 5000, "other": 1000},
    "warranty_default": {}, "warranty_reserve_relief_max": 0.0, "battery_test_cost_inr": 100,
    "grade_thresholds": {"A": 90, "B": 80, "C": 70, "D": 0}, "wide_interval_threshold_pct_points": 12,
}
PROFILE = {"model": "nexon", "battery_capacity_kwh": 40, "base_value_inr": 700000, "measured_soh_pct": None, "faults": []}


def test_peer_relative_waterfall_is_exact():
    est = {"soh_p10": 80, "soh_p50": 85, "soh_p90": 90, "peer_benchmark": {"expected_soh_p50": 88}}
    r = calculate_price({**PROFILE, "faults": [{"code": "T1", "category": "thermal"}]}, est, CFG)
    # pack 40,000; condition 40,000 x (85-88)/100 = -1,200; reserve 40,000 x 5/100 x 0.5 = 1,000; fault 10,000
    assert r["replacement_pack_cost_inr"] == 40000
    assert r["battery_condition_adjustment_inr"] == -1200
    assert r["uncertainty_reserve_inr"] == 1000
    assert r["fault_reserve_inr"] == 10000
    assert r["offer_inr"] == 700000 - 1200 - 1000 - 10000
    assert r["offer_range_inr"]["low"] <= r["offer_inr"] <= r["offer_range_inr"]["high"]
    assert sum(w["amount_inr"] for w in r["waterfall"][:-1]) == r["offer_inr"]
    assert r["grade"] == "B"
    assert {f["code"] for f in r["risk_flags"]} >= {"thermal_fault", "missing_measured_soh"}
    assert r["decision"]["code"] == "inspect"


def test_healthier_than_peers_earns_capped_premium():
    est = {"soh_p10": 94, "soh_p50": 95, "soh_p90": 96, "peer_benchmark": {"expected_soh_p50": 85}}
    r = calculate_price(PROFILE, est, CFG)
    assert r["condition_premium_inr"] == 2000  # 40,000 x 10/100 x 0.5
    assert r["offer_inr"] > 700000 - 1000


def test_absolute_basis_without_peer_benchmark():
    r = calculate_price(PROFILE, {"soh_p10": 80, "soh_p50": 85, "soh_p90": 90}, CFG)
    assert r["pricing_basis"] == "absolute"
    assert r["degradation_discount_inr"] == 6000


def test_isolation_fault_forces_hold():
    est = {"soh_p10": 90, "soh_p50": 92, "soh_p90": 94, "peer_benchmark": {"expected_soh_p50": 92}}
    r = calculate_price({**PROFILE, "faults": [{"code": "HV_ISO", "category": "isolation"}]}, est, CFG)
    assert r["decision"]["code"] == "hold"
    assert r["risk_flags"][0]["severity"] == "critical"


def test_capacity_falls_back_to_model_reference():
    est = {"soh_p10": 80, "soh_p50": 85, "soh_p90": 90}
    r = calculate_price({**PROFILE, "battery_capacity_kwh": None}, est, CFG)
    assert r["pack_capacity_kwh"] == 40.5
    assert any(f["code"] == "capacity_assumed" for f in r["risk_flags"])


def test_battery_test_value_of_information():
    est = {"soh_p10": 80, "soh_p50": 86, "soh_p90": 90, "what_if_measured": {"expected_downside_pct_points": 1.0, "expected_width_pct_points": 2.0}}
    r = calculate_price(PROFILE, est, CFG)
    v = r["battery_test_value"]
    assert v["reserve_released_inr"] == 1200 - 200
    assert v["recommended"] is True


def test_reprice_endpoint_uses_reviewed_profile(client):
    response = client.post("/api/reprice", json={
        "profile": {"model": "nexon", "battery_capacity_kwh": 40, "base_value_inr": 500000},
        "estimate": {"soh_p10": 82, "soh_p50": 86, "soh_p90": 90},
    })
    assert response.status_code == 200, response.text
    assert response.json()["offer_inr"] < 500000


def test_same_fault_described_twice_is_reserved_once():
    est = {"soh_p10": 88, "soh_p50": 90, "soh_p90": 92, "peer_benchmark": {"expected_soh_p50": 90}}
    faults = [{"code": "HV_ISO_WARN", "category": "isolation"}, {"code": None, "category": "isolation"},
              {"code": "HV_ISO_WARN", "category": "isolation"}]
    r = calculate_price({**PROFILE, "faults": faults}, est, CFG)
    assert r["fault_reserve_inr"] == 20000
