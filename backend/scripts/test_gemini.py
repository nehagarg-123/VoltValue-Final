"""Phase 0 check: does the Gemini key work, and does structured output fill our schema?

Run from backend/:   python scripts/test_gemini.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from google import genai
from google.genai import types

from app.config import get_settings
from app.schemas import BatteryProfile

SAMPLE = """HV BATTERY DIAGNOSTIC REPORT
Vehicle: Tata Nexon EV Prime
Registration: 03/2021
Battery chemistry: LFP
Nominal battery capacity: 40.5 kWh
Odometer: 52,310 km
Operating climate: Moderate
Pack state of health (SoH): 89 % (capacity test)
DC fast-charge sessions share: 18 %
Total charging sessions: 420
Stored fault codes: None
"""


def main() -> None:
    s = get_settings()
    if not s.gemini_api_key:
        sys.exit("GEMINI_API_KEY is empty. Put it in .env (see .env.example).")
    client = genai.Client(api_key=s.gemini_api_key)

    print(f"1) plain call with model {s.gemini_model} ...")
    r = client.models.generate_content(model=s.gemini_model, contents="Reply with the single word: ready")
    print("   ->", (r.text or "").strip())

    print("2) structured extraction into BatteryProfile ...")
    r = client.models.generate_content(
        model=s.gemini_model,
        contents="Extract the battery facts. Use null when not stated.\n\n" + SAMPLE,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=BatteryProfile,
            temperature=0,
        ),
    )
    profile = r.parsed if isinstance(r.parsed, BatteryProfile) else BatteryProfile.model_validate_json(r.text)
    print(profile.model_dump_json(indent=2))
    expected = (
        profile.odometer_km == 52310,
        profile.registration_year == 2021,
        profile.measured_soh_pct == 89,
        profile.battery_chemistry is not None,
        profile.battery_capacity_kwh == 40.5,
    )
    print("   checks (km, year, soh, chemistry, capacity):", expected)
    sys.exit(0 if all(expected) else 1)


if __name__ == "__main__":
    main()
