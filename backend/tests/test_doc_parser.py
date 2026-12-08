from app.doc_parser import parse_text


def v(text, field):
    f = parse_text(text)["fields"].get(field)
    return None if f is None else f["value"]


def test_layouts_and_dialects():
    assert v("Odometer\n67006 mi\n", "odometer_km") == 107836  # miles converted
    assert v("Last recorded mileage: 37,603 kilometres", "odometer_km") == 37603
    assert v("Indicative value: Rs. 15,15,688", "base_value_inr") == 1515688  # Indian grouping
    assert v("VALUE: 150,542 INR", "base_value_inr") == 150542
    assert v("The tester reports measured battery soh of 96.1 %.", "measured_soh_pct") == 96.1
    assert v("Capacity retention: 0.846", "measured_soh_pct") == 84.6
    assert v("SOH (BMS): N/A", "measured_soh_pct") is None
    assert v("Typical climate: Temperate", "climate") == "moderate"
    assert v("CELL TYPE: LiFePO4 (LFP)", "battery_chemistry") == "LFP"
    assert v("Registered: December 2019 Model: x", "registration_month") == 12
    assert v("REG DATE: FEB-2019", "registration_year") == 2019
    assert v("Vehicle presented: BYD Atto3 EV.", "model") == "atto3"


def test_faults_and_service_visits():
    r = parse_text("DTC: HV_ISO_WARN - HIGH-VOLTAGE ISOLATION WARNING RECORDED\nReference: X\n09/2024 19,130 km Tyre rotation\n")
    assert r["fields"]["faults"]["value"][0]["category"] == "isolation"
    assert r["service_visits"] == [{"date": "2024-09", "odometer_km": 19130, "description": "Tyre rotation"}]
    assert parse_text("Fault codes: No active battery fault codes listed")["fields"]["faults"]["value"] == []
