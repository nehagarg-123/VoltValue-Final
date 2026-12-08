/* Types mirror the FastAPI responses (backend/app/appraisal_routes.py::build_report). */

export type Profile = {
  model: string | null;
  battery_chemistry: string | null;
  battery_capacity_kwh: number | null;
  registration_year: number | null;
  registration_month: number | null;
  odometer_km: number | null;
  dc_fast_charge_pct: number | null;
  charging_sessions_total: number | null;
  climate: string | null;
  measured_soh_pct: number | null;
  faults: { code?: string | null; description?: string | null; category: string }[];
  base_value_inr: number | null;
  battery_events: string[];
};

export type FieldMeta = {
  value: unknown;
  source: string;
  confidence: number;
  evidence?: string | null;
  note?: string;
  conflict?: string;
  needs_review?: boolean;
  verified?: boolean;
  document?: string;
  previous?: unknown;
};

export type Flag = { code: string; severity: "critical" | "warning" | "info"; message: string; action: string };

export type Driver = {
  feature: string;
  label?: string;
  value_text?: string;
  contribution: number;
  observed?: boolean;
  kind?: string;
};

export type ProjectionPoint = { years_from_now: number; age_years: number; odometer_km: number; soh_p10: number; soh_p50: number; soh_p90: number };

export type Estimate = {
  soh_p10: number;
  soh_p50: number;
  soh_p90: number;
  interval_width_pct_points?: number;
  confidence?: string;
  confidence_score?: number;
  evidence?: { tier: string; label: string; data_completeness_pct: number; missing_fields: string[] };
  usage_prior?: { p10: number; p50: number; p90: number };
  measurement?: { measured_soh_pct: number; measurement_weight: number; z_score: number; conflict: boolean } | null;
  imputed_fields?: string[];
  out_of_distribution?: string[];
  baseline_soh?: number;
  drivers: Driver[];
  peer_benchmark?: { expected_soh_p50: number; expected_soh_p10: number; expected_soh_p90: number; delta_pct_points: number; percentile: number; definition: string };
  what_if_measured?: { expected_width_pct_points: number; current_width_pct_points: number } | null;
  projection?: {
    points: ProjectionPoint[];
    annual_km_assumed: number;
    annual_km_source: string;
    fade_rate_pts_per_year: number | null;
    relative_to_reference_curve: number | null;
    method: string;
  };
  model_version?: string;
  synthetic_model_warning?: string;
  legacy?: boolean;
};

export type Pricing = {
  currency?: string;
  pricing_basis?: string;
  reference_soh_pct?: number;
  base_value_inr?: number;
  replacement_pack_cost_inr?: number;
  pack_capacity_kwh?: number;
  battery_condition_adjustment_inr?: number;
  uncertainty_reserve_inr?: number;
  warranty_reserve_relief_pct?: number;
  fault_reserve_inr?: number;
  fault_reserves?: { code: string; category: string; reserve_inr: number }[];
  total_battery_adjustment_inr?: number;
  offer_inr: number;
  offer_range_inr?: { low: number; high: number };
  grade: string;
  decision?: { code: string; label: string; tone: string };
  risk_flags: Flag[];
  warranty?: {
    terms: { years: number; km: number; min_soh_pct: number };
    active: boolean;
    remaining_years: number;
    remaining_km: number;
    years_to_expiry: number;
    projected_soh_at_expiry_p50: number | null;
    projected_soh_at_expiry_p10: number | null;
    claim_possible: boolean;
  } | null;
  battery_test_value?: {
    reserve_now_inr: number;
    reserve_with_test_inr: number;
    reserve_released_inr: number;
    test_cost_inr: number;
    recommended: boolean;
    expected_width_with_test_pct_points: number;
  } | null;
  waterfall?: { label: string; amount_inr: number; kind: string }[];
  assumptions?: string[];
  legacy?: boolean;
};

export type Report = {
  appraisal_id: number;
  label: string | null;
  vin: string | null;
  source: string;
  is_demo: boolean;
  status: string;
  created_at: string | null;
  profile: Profile;
  extraction: {
    documents: { filename: string; kind: string; pages?: number; mode?: string; text_chars?: number; scanned?: boolean; warnings?: string[]; fields_found?: number }[];
    fields: Record<string, FieldMeta>;
    conflicts: { field: string; severity: string; message: string }[];
    service_visits: { date: string; odometer_km: number; description: string; document?: string }[];
    flags: Flag[];
    warnings: string[];
  };
  estimate: Estimate | null;
  pricing: Pricing | null;
  pricing_error: string | null;
  history: { prediction_id: number; created_at: string; trigger: string; soh_p50: number; offer_inr: number | null }[];
  verifications: { id: number; measured_soh_pct: number; method: string; technician: string | null; predicted_p50: number | null; predicted_p10: number | null; predicted_p90: number | null; error_pct_points: number | null; within_interval: boolean; created_at: string }[];
  audit: { action: string; actor: string | null; detail: Record<string, unknown>; created_at: string }[];
  pipeline?: { extract_ms: number; estimate_ms: number; pricing_ms: number; extractors: string[] };
  message?: string;
};

export type PortfolioItem = {
  id: number;
  label: string | null;
  vin: string | null;
  source: string;
  status: string;
  created_at: string;
  model_display: string | null;
  registration_year: number | null;
  odometer_km: number | null;
  soh_p10: number | null;
  soh_p50: number | null;
  soh_p90: number | null;
  confidence: string | null;
  tier: string | null;
  grade: string | null;
  offer_inr: number | null;
  offer_range_inr: { low: number; high: number } | null;
  base_value_inr: number | null;
  battery_adjustment_inr: number | null;
  decision: string | null;
  flags: { critical: number; warning: number; info: number };
  peer_percentile: number | null;
  verified: boolean;
};

export type Portfolio = {
  summary: {
    appraisals: number;
    priced: number;
    demo: number;
    avg_soh_p50: number | null;
    total_offer_inr: number;
    total_base_value_inr: number;
    total_battery_adjustment_inr: number;
    decisions: Record<string, number>;
    grades: Record<string, number>;
    verified: number;
  };
  items: PortfolioItem[];
};

export const emptyProfile: Profile = {
  model: null, battery_chemistry: null, battery_capacity_kwh: null, registration_year: null, registration_month: null,
  odometer_km: null, dc_fast_charge_pct: null, charging_sessions_total: null, climate: null, measured_soh_pct: null,
  faults: [], base_value_inr: null, battery_events: [],
};

export const MODELS: Record<string, string> = {
  nexon: "Tata Nexon EV", tiago: "Tata Tiago EV", zs: "MG ZS EV", comet: "MG Comet EV",
  kona: "Hyundai Kona Electric", atto3: "BYD Atto 3", other: "Other EV",
};

export const FIELD_LABELS: Record<string, string> = {
  model: "Vehicle model", battery_chemistry: "Cell chemistry", battery_capacity_kwh: "Pack capacity (kWh)",
  registration_year: "Registration year", registration_month: "Registration month", odometer_km: "Odometer (km)",
  dc_fast_charge_pct: "DC fast-charge share (%)", charging_sessions_total: "Charging sessions", climate: "Operating climate",
  measured_soh_pct: "Measured SoH (%)", base_value_inr: "Base vehicle value (₹)", faults: "Fault codes", battery_events: "Battery events",
};

/** Turn FastAPI errors (string or validation array) into one readable sentence. */
export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, init);
  } catch {
    throw new Error("Cannot reach the VoltValue API. Is the backend running on port 8000?");
  }
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  let body: unknown = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = text;
  }
  if (!res.ok) {
    const detail = (body as { detail?: unknown })?.detail;
    let msg = `Request failed (${res.status})`;
    if (typeof detail === "string") msg = detail;
    else if (Array.isArray(detail)) msg = detail.map((d: { loc?: string[]; msg?: string }) => `${(d.loc || []).slice(-1)[0] ?? "field"}: ${d.msg}`).join("; ");
    else if (res.status >= 502) msg = "The API is unavailable. Start the backend (uvicorn) and try again.";
    throw new Error(msg);
  }
  return body as T;
}

export const json = (method: string, body: unknown): RequestInit => ({
  method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
});

export const inr = (v?: number | null) =>
  v == null ? "—" : new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(v);

export const inrCompact = (v?: number | null) => {
  if (v == null) return "—";
  const a = Math.abs(v);
  const s = v < 0 ? "−" : "";
  if (a >= 1e7) return `${s}₹${(a / 1e7).toFixed(2)} Cr`;
  if (a >= 1e5) return `${s}₹${(a / 1e5).toFixed(2)} L`;
  if (a >= 1e3) return `${s}₹${(a / 1e3).toFixed(1)}K`;
  return `${s}₹${a.toFixed(0)}`;
};

export const signedInr = (v: number) => (v > 0 ? `+${inr(v)}` : v < 0 ? `−${inr(-v)}` : inr(0));
export const pct = (v?: number | null, d = 1) => (v == null ? "—" : `${v.toFixed(d)}%`);
export const km = (v?: number | null) => (v == null ? "—" : `${Math.round(v).toLocaleString("en-IN")} km`);
export const modelName = (m?: string | null) => (m ? MODELS[m] || m : "Model not stated");
export const fmtDate = (s?: string | null) =>
  s ? new Date(s).toLocaleString("en-IN", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }) : "—";
