from app.schemas import BatteryProfile


def test_profile_defaults_and_bounds():
    p = BatteryProfile()
    assert p.faults == [] and p.model is None
    p = BatteryProfile(model="nexon", odometer_km=52310, measured_soh_pct=89)
    assert p.model.value == "nexon"


def test_profile_accepts_phase1_battery_metadata():
    p = BatteryProfile(
        model="nexon",
        battery_chemistry="LFP",
        battery_capacity_kwh=40.5,
        charging_sessions_total=420,
    )
    assert p.battery_chemistry.value == "LFP"
    assert p.battery_capacity_kwh == 40.5
    assert p.charging_sessions_total == 420


def test_extraction_profile_sanity_rejects_month_without_year():
    import pytest
    from app.extraction import validate_profile_payload

    with pytest.raises(ValueError, match="registration_month"):
        validate_profile_payload({"registration_month": 5})


def test_extraction_profile_accepts_sparse_source_data():
    from app.extraction import validate_profile_payload

    profile = validate_profile_payload({"model": "nexon", "odometer_km": 52310})
    assert profile.model.value == "nexon"
    assert profile.measured_soh_pct is None
    assert profile.faults == []
