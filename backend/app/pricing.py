"""Transparent, explainable trade-in valuation (pricing-v2).

All commercial assumptions live in pricing_config.json. The calculation is a waterfall:

    base vehicle value (used-car guide price, assumes a *typical* battery for its age & mileage)
  + battery condition vs peers   = pack cost x (P50 SoH - peer expected SoH) / 100   (deduction, or a capped premium)
  - downside reserve             = pack cost x (P50 - P10) / 100 x reserve rate x (1 - warranty relief)
  - fault rectification reserve  = fixed reserve per distinct battery fault (thermal / isolation / imbalance / other)
  = recommended offer            (floored at 0)

The offer range uses the P10 and P90 SoH scenarios. A decision (proceed / inspect / hold) is derived
from structured risk flags so a used-car manager knows what to do next, not only what to pay.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ml.vehicle_specs import spec_for  # noqa: E402

CONFIG_PATH = Path(__file__).with_name("pricing_config.json")
SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}


class PricingError(ValueError):
    pass


def load_pricing_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PricingError(f"Could not load pricing configuration: {exc}") from exc


def flag(code: str, severity: str, message: str, action: str | None = None) -> dict[str, str]:
    return {"code": code, "severity": severity, "message": message, "action": action or ""}


def _warranty(profile: dict, estimate: dict, cfg: dict) -> dict[str, Any] | None:
    terms = {**cfg.get("warranty_default", {}), **cfg.get("warranty_by_model", {}).get(profile.get("model") or "", {})}
    proj = estimate.get("projection") or {}
    if not terms or not proj.get("points"):
        return None
    age = float(proj.get("age_years") or 0)
    odo = float(proj.get("odometer_km") or 0)
    annual = max(float(proj.get("annual_km_assumed") or 12000), 1.0)
    rem_years = float(terms["years"]) - age
    rem_km = float(terms["km"]) - odo
    active = rem_years > 0 and rem_km > 0
    fraction = min(max(rem_years, 0) / terms["years"], max(rem_km, 0) / terms["km"]) if active else 0.0
    years_to_end = max(0.0, min(rem_years, rem_km / annual))
    pts = proj["points"]
    def at(t, key):
        for a, b in zip(pts, pts[1:]):
            if a["years_from_now"] <= t <= b["years_from_now"]:
                w = (t - a["years_from_now"]) / max(b["years_from_now"] - a["years_from_now"], 1e-9)
                return a[key] + w * (b[key] - a[key])
        return pts[-1][key] if t > pts[-1]["years_from_now"] else pts[0][key]
    end_p50 = at(years_to_end, "soh_p50") if active else None
    end_p10 = at(years_to_end, "soh_p10") if active else None
    return {
        "terms": terms,
        "active": active,
        "remaining_years": round(max(rem_years, 0), 2),
        "remaining_km": int(max(rem_km, 0)),
        "remaining_fraction": round(fraction, 3),
        "years_to_expiry": round(years_to_end, 2) if active else 0,
        "projected_soh_at_expiry_p50": round(end_p50, 1) if end_p50 is not None else None,
        "projected_soh_at_expiry_p10": round(end_p10, 1) if end_p10 is not None else None,
        "claim_possible": bool(active and end_p10 is not None and end_p10 < terms["min_soh_pct"]),
        "note": "Illustrative warranty terms; verify per OEM.",
    }


def calculate_price(
    profile: dict[str, Any],
    estimate: dict[str, Any],
    config: dict[str, Any] | None = None,
    extra_flags: list[dict] | None = None,
) -> dict[str, Any]:
    cfg = config or load_pricing_config()
    base_value = profile.get("base_value_inr")
    if base_value is None:
        raise PricingError("base_value_inr is required to calculate a trade-in offer. Enter the vehicle's guide/market value before battery adjustment.")
    base_value = int(base_value)
    if base_value < 0:
        raise PricingError("base_value_inr cannot be negative")

    flags: list[dict] = list(extra_flags or [])
    assumptions: list[str] = []
    model = profile.get("model") or "other"
    spec = spec_for(model)
    capacity = profile.get("battery_capacity_kwh")
    if capacity is None:
        if spec is None:
            raise PricingError("battery_capacity_kwh is required to size the battery adjustment (model unknown). Enter the pack capacity.")
        capacity = spec["capacity_kwh"]
        assumptions.append(f"Pack capacity assumed from model reference ({capacity:g} kWh).")
        flags.append(flag("capacity_assumed", "info", f"Pack capacity not in documents; assumed {capacity:g} kWh from model reference", "Confirm pack capacity from the RC / spec sheet"))

    pack_costs = cfg.get("pack_cost_by_model_inr", {})
    pack_cost = float(pack_costs.get(model, float(capacity) * float(cfg["default_pack_cost_per_kwh_inr"])))

    low, soh, high = float(estimate["soh_p10"]), float(estimate["soh_p50"]), float(estimate["soh_p90"])
    if not (0 <= low <= soh <= high <= 100):
        raise PricingError("SoH estimate must satisfy 0 <= P10 <= P50 <= P90 <= 100")

    # ---- Battery condition (vs peers, or absolute) ----
    peer = estimate.get("peer_benchmark") or {}
    basis = cfg.get("pricing_basis", "peer_relative")
    if basis == "peer_relative" and peer.get("expected_soh_p50") is None:
        basis = "absolute"
        assumptions.append("Peer benchmark unavailable; full SoH gap deducted (absolute basis).")
    reference = float(peer["expected_soh_p50"]) if basis == "peer_relative" else 100.0
    mult = float(cfg["degradation_discount_multiplier"])
    cap = base_value * float(cfg.get("premium_cap_pct_of_base", 0)) / 100.0

    def condition(s: float) -> float:
        delta = s - reference
        if delta < 0:
            return pack_cost * delta / 100.0 * mult
        return min(pack_cost * delta / 100.0 * float(cfg.get("premium_share", 0)), cap)

    condition_adj = condition(soh)

    # ---- Warranty & downside reserve ----
    warranty = _warranty(profile, estimate, cfg)
    relief = float(cfg.get("warranty_reserve_relief_max", 0)) * (warranty["remaining_fraction"] if warranty else 0.0)
    rate = float(cfg["uncertainty_reserve_rate"])
    downside = max(0.0, soh - low)
    reserve = pack_cost * downside / 100.0 * rate * (1.0 - relief)

    # ---- Fault reserves ----
    fault_cfg = cfg.get("fault_reserve_inr", {})
    from .extraction import dedupe_faults

    seen, fault_lines = set(), []
    for f in dedupe_faults([f for f in (profile.get("faults") or []) if isinstance(f, dict)]):
        cat = str(f.get("category") or "other").lower()
        key = (str(f.get("code") or "").upper(), cat)
        if key in seen:
            continue
        seen.add(key)
        fault_lines.append({"code": f.get("code") or "unspecified", "category": cat, "reserve_inr": int(fault_cfg.get(cat, fault_cfg.get("other", 0)))})
    fault_reserve = float(sum(x["reserve_inr"] for x in fault_lines))

    def offer_for(adj: float, res: float) -> int:
        # Built from the rounded line items so the published waterfall always reconciles to the rupee.
        return max(0, base_value + int(round(adj)) - int(round(res)) - int(round(fault_reserve)))

    offer = offer_for(condition_adj, reserve)
    offer_low = offer_for(condition(low), 0.0)
    offer_high = offer_for(condition(high), 0.0)
    offer_low, offer_high = min(offer_low, offer), max(offer_high, offer)

    # ---- Value of information: would a battery test pay for itself? ----
    voi = None
    wim = estimate.get("what_if_measured")
    if wim:
        reserve_with_test = pack_cost * float(wim["expected_downside_pct_points"]) / 100.0 * rate * (1.0 - relief)
        release = max(0.0, reserve - reserve_with_test)
        test_cost = float(cfg.get("battery_test_cost_inr", 0))
        voi = {
            "reserve_now_inr": int(round(reserve)),
            "reserve_with_test_inr": int(round(reserve_with_test)),
            "reserve_released_inr": int(round(release)),
            "test_cost_inr": int(test_cost),
            "recommended": release > test_cost,
            "expected_width_with_test_pct_points": wim["expected_width_pct_points"],
        }

    # ---- Risk flags ----
    cats = {x["category"] for x in fault_lines}
    if "isolation" in cats:
        flags.append(flag("isolation_fault", "critical", "High-voltage isolation fault reported", "Do not retail until an HV isolation test is passed"))
    if "thermal" in cats:
        flags.append(flag("thermal_fault", "warning", "Thermal battery fault reported", "Inspect cooling system and read BMS temperature logs"))
    if "imbalance" in cats:
        flags.append(flag("imbalance_fault", "warning", "Cell imbalance fault reported", "Run a cell-balancing check / full charge cycle test"))
    if soh < 80:
        flags.append(flag("low_soh", "warning", f"Estimated SoH {soh:.1f}% is below 80%", "Price for reduced range; consider second-life channel"))
    meas = estimate.get("measurement") or {}
    if meas.get("conflict"):
        flags.append(flag("measurement_conflict", "critical",
                          f"Measured SoH {meas.get('measured_soh_pct')}% conflicts with usage evidence (z = {meas.get('z_score')})",
                          "Re-test the battery; check for a pack replacement record or an outdated / altered report"))
    for reason in estimate.get("out_of_distribution") or []:
        flags.append(flag("out_of_distribution", "warning", reason, "Treat the estimate as indicative; obtain a measured SoH"))
    width = high - low
    if width >= float(cfg["wide_interval_threshold_pct_points"]):
        flags.append(flag("wide_interval", "warning", f"SoH range is wide ({width:.1f} pts)", "Add missing documents or a battery test to narrow it"))
    if profile.get("measured_soh_pct") is None:
        flags.append(flag("missing_measured_soh", "info", "No measured SoH in the documents; estimate is usage-based", "A BMS SoH read-out would tighten the range"))
    if warranty and warranty["claim_possible"]:
        flags.append(flag("warranty_claim_possible", "info", f"P10 projection falls below the {warranty['terms']['min_soh_pct']}% warranty threshold before expiry", "Retain warranty documents for the next owner"))
    proj = estimate.get("projection") or {}
    if proj.get("annual_km_source") == "vehicle history" and proj.get("annual_km_assumed", 0) > float(cfg.get("high_annual_km", 1e9)):
        flags.append(flag("high_usage", "warning", f"High usage: ~{proj['annual_km_assumed']:,} km/year", "Check for commercial / fleet use"))

    # De-duplicate by (code, message) and sort by severity.
    uniq, keys = [], set()
    for f in flags:
        k = (f["code"], f["message"])
        if k not in keys:
            keys.add(k)
            uniq.append(f)
    flags = sorted(uniq, key=lambda f: SEVERITY_ORDER.get(f["severity"], 3))

    # ---- Decision ----
    severities = {f["severity"] for f in flags}
    tier = (estimate.get("evidence") or {}).get("tier")
    if "critical" in severities:
        decision = {"code": "hold", "label": "Hold — verify battery before committing", "tone": "critical"}
    elif "warning" in severities or estimate.get("confidence") == "low" or tier == "C":
        decision = {"code": "inspect", "label": "Proceed with inspection", "tone": "warning"}
    else:
        decision = {"code": "proceed", "label": "Proceed — battery evidence supports the offer", "tone": "ok"}

    thresholds = cfg["grade_thresholds"]
    grade = next((g for g in ("A", "B", "C", "D") if soh >= float(thresholds[g])), "D")

    waterfall = [
        {"label": "Base vehicle value", "amount_inr": base_value, "kind": "base"},
        {"label": "Battery condition vs peers" if basis == "peer_relative" else "Battery degradation (vs new)", "amount_inr": int(round(condition_adj)), "kind": "adjustment"},
        {"label": "Downside reserve (P50→P10)", "amount_inr": -int(round(reserve)), "kind": "reserve"},
    ]
    if fault_reserve:
        waterfall.append({"label": "Fault rectification reserve", "amount_inr": -int(round(fault_reserve)), "kind": "reserve"})
    waterfall.append({"label": "Recommended offer", "amount_inr": offer, "kind": "total"})

    return {
        "currency": cfg.get("currency", "INR"),
        "pricing_config_version": cfg.get("version", "pricing-v2"),
        "pricing_basis": basis,
        "reference_soh_pct": round(reference, 2),
        "base_value_inr": base_value,
        "replacement_pack_cost_inr": int(round(pack_cost)),
        "pack_capacity_kwh": float(capacity),
        "soh_gap_pct": round(100.0 - soh, 2),
        "soh_vs_reference_pct_points": round(soh - reference, 2),
        "battery_condition_adjustment_inr": int(round(condition_adj)),
        "degradation_discount_inr": int(round(max(0.0, -condition_adj))),
        "condition_premium_inr": int(round(max(0.0, condition_adj))),
        "uncertainty_reserve_inr": int(round(reserve)),
        "warranty_reserve_relief_pct": round(100 * relief, 1),
        "fault_reserve_inr": int(round(fault_reserve)),
        "fault_reserves": fault_lines,
        "total_battery_adjustment_inr": int(round(-condition_adj + reserve + fault_reserve)),
        "offer_inr": offer,
        "offer_range_inr": {"low": offer_low, "high": offer_high},
        "grade": grade,
        "decision": decision,
        "risk_flags": flags,
        "warranty": warranty,
        "battery_test_value": voi,
        "waterfall": waterfall,
        "assumptions": assumptions + [
            f"Pack replacement cost ₹{int(pack_cost):,} ({'model override' if model in pack_costs else f'{capacity:g} kWh × ₹{int(cfg['default_pack_cost_per_kwh_inr']):,}/kWh'}) — prototype assumption.",
            f"Downside reserve rate {rate:.0%} of pack cost per SoH point between P50 and P10.",
        ],
        "formula": (
            "offer = base + condition_adj - downside_reserve - fault_reserve; "
            "condition_adj = pack_cost × (P50 - reference SoH)/100 (premium × share, capped); "
            "downside_reserve = pack_cost × (P50 - P10)/100 × reserve_rate × (1 - warranty_relief)"
        ),
    }
