"""Shared contract. Every part of the system reads and writes a BatteryProfile.

Extraction (Gemini) fills it, the model reads it, pricing reads it, the UI edits it.
Keep this file the single source of truth; docs/profile.schema.json is generated from it.
"""
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class VehicleModel(str, Enum):
    nexon = "nexon"      # Tata Nexon EV Prime
    zs = "zs"            # MG ZS EV
    kona = "kona"        # Hyundai Kona Electric
    tiago = "tiago"      # Tata Tiago EV
    comet = "comet"      # MG Comet EV
    atto3 = "atto3"      # BYD Atto 3
    other = "other"


class BatteryChemistry(str, Enum):
    lfp = "LFP"
    nmc = "NMC"
    nca = "NCA"
    other = "OTHER"


class Climate(str, Enum):
    hot = "hot"
    moderate = "moderate"
    cool = "cool"


class FaultCategory(str, Enum):
    thermal = "thermal"
    imbalance = "imbalance"
    isolation = "isolation"
    other = "other"


class Fault(BaseModel):
    code: Optional[str] = Field(None, description="Fault code as printed, e.g. P1A7C")
    description: Optional[str] = Field(None, description="Text next to the code")
    category: FaultCategory = Field(FaultCategory.other, description="thermal, imbalance, isolation or other")


class BatteryProfile(BaseModel):
    """What we know about a trade-in's battery. None means 'not stated in the documents'."""

    model: Optional[VehicleModel] = Field(None, description="Vehicle model; 'other' if not in the list")
    battery_chemistry: Optional[BatteryChemistry] = Field(None, description="Battery cathode chemistry, only when stated in source records")
    battery_capacity_kwh: Optional[float] = Field(
    None,
    ge=0.01,
    le=250,
    description="Original/nominal pack capacity in kWh, only when stated"
)
    registration_year: Optional[int] = Field(None, ge=2005, le=2100)
    registration_month: Optional[int] = Field(None, ge=1, le=12)
    odometer_km: Optional[int] = Field(None, ge=0, le=1_000_000, description="Highest odometer reading found")
    dc_fast_charge_pct: Optional[float] = Field(None, ge=0, le=100, description="Share of charging sessions on DC fast chargers")
    charging_sessions_total: Optional[int] = Field(None, ge=0, le=100000, description="Total charging sessions, if reported")
    climate: Optional[Climate] = None
    measured_soh_pct: Optional[float] = Field(None, ge=30, le=100, description="Measured battery state of health, only if a test result is stated")
    faults: list[Fault] = Field(default_factory=list)
    base_value_inr: Optional[int] = Field(None, ge=0, description="Market value before battery adjustment")
    battery_events: list[str] = Field(default_factory=list, description="Service lines about the battery, BMS or coolant")


class AppraisalCreate(BaseModel):
    label: Optional[str] = None
    profile: BatteryProfile = Field(default_factory=BatteryProfile)


class AppraisalOut(BaseModel):
    id: int
    label: Optional[str]
    status: str
    profile: BatteryProfile

    model_config = {"from_attributes": True}


# ------------------------------------------------------------------------------------------
# Workflow request models
# ------------------------------------------------------------------------------------------
import re as _re

from pydantic import field_validator

_VIN_RE = _re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")


def normalise_vin(value: Optional[str]) -> Optional[str]:
    """17 characters, no I/O/Q (ISO 3779). Returns upper-case VIN or None; raises ValueError if malformed."""
    if value is None or not str(value).strip():
        return None
    v = str(value).strip().upper().replace(" ", "")
    if not _VIN_RE.match(v):
        raise ValueError("VIN must be 17 characters (letters and digits, excluding I, O and Q)")
    return v


class QuickAppraisalRequest(BaseModel):
    """Appraise without documents (evidence tier B/C): values typed by the appraiser."""
    label: Optional[str] = Field(None, max_length=200)
    vin: Optional[str] = None
    profile: BatteryProfile

    @field_validator("vin")
    @classmethod
    def _vin(cls, v):
        return normalise_vin(v)


class ReviewRequest(BaseModel):
    """Human-in-the-loop review: corrected profile plus the fields the reviewer confirmed."""
    profile: BatteryProfile
    actor: Optional[str] = Field(None, max_length=120)
    note: Optional[str] = Field(None, max_length=1000)
    verified_fields: list[str] = Field(default_factory=list)
    label: Optional[str] = Field(None, max_length=200)
    vin: Optional[str] = None

    @field_validator("vin")
    @classmethod
    def _vin(cls, v):
        return normalise_vin(v)


class VerificationRequest(BaseModel):
    """Technician-measured SoH (e.g. OBD/BMS read-out or capacity test)."""
    measured_soh_pct: float = Field(..., ge=30, le=100)
    method: Optional[str] = Field("BMS read-out", max_length=60)
    technician: Optional[str] = Field(None, max_length=120)
    notes: Optional[str] = Field(None, max_length=1000)
    apply_to_profile: bool = True
