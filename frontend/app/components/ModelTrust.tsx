"use client";

import { useEffect, useState } from "react";
import { api, inr, pct } from "../lib/api";

type Tier = { n: number; mae_pct_points: number; interval_coverage: number; mean_interval_width_pct_points: number };
type Card = {
  model_version: string; training_as_of: string; conformal_scale: number; measurement_sigma_pct_points: number;
  metrics: { rows: number; split: Record<string, number>; tiers: Record<string, Tier>; baseline_mae_age_km_percentage_points: number;
    monotonic_constraints_verified: boolean; target_interval_coverage: number; top_drivers: { feature: string; mean_abs_contribution: number }[] };
  method: string[]; limitations: string[]; pricing_config: Record<string, unknown>;
};
type Mon = { n: number; message?: string; mae_pct_points?: number; bias_pct_points?: number; interval_coverage?: number; within_3_pct_points?: number; note?: string;
  recent: { appraisal_id: number; measured: number; predicted_p50: number; p10: number; p90: number }[] };

const TIER_NAME: Record<string, string> = { A_measured: "A · measured SoH fused", B_usage_records: "B · usage records", C_basic_data: "C · model, year, odometer" };

export default function ModelTrust() {
  const [card, setCard] = useState<Card | null>(null);
  const [mon, setMon] = useState<Mon | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    api<Card>("/api/model/card").then(setCard).catch((e) => setError(e.message));
    api<Mon>("/api/model/monitoring").then(setMon).catch((e) => setError(e.message));
  }, []);
  const m = card?.metrics;
  const maxDriver = Math.max(...(m?.top_drivers || []).map((d) => d.mean_abs_contribution), 0.01);
  const cfg = card?.pricing_config as Record<string, any> | undefined; // eslint-disable-line @typescript-eslint/no-explicit-any

  return (
    <div className="dash page-soft">
      <section className="dash-head">
        <div><div className="crumbs"></div><h1>Model & trust</h1>
          <p className="sub">How the estimate is produced, how well it is calibrated, and what it cannot yet claim.</p></div>
      </section>
      {error && <div className="alert critical">{error}</div>}

      {card && m && (
        <>
          <section className="panel">
            <div className="panel-head"><div><div className="eyebrow">HOLD-OUT EVALUATION · {m.split.test} TEST VEHICLES</div><h3>Accuracy and calibration by evidence tier</h3></div>
            </div>
            <div className="table-wrap">
              <table className="ptable">
                <thead><tr><th>Evidence tier</th><th className="num">n</th><th className="num">MAE (pts)</th><th>P10–P90 coverage (target {Math.round(m.target_interval_coverage * 100)}%)</th><th className="num">Mean range width</th></tr></thead>
                <tbody>
                  {Object.entries(m.tiers).map(([k, t]) => (
                    <tr key={k}>
                      <td><b>{TIER_NAME[k] || k}</b></td>
                      <td className="num">{t.n}</td>
                      <td className="num">{t.mae_pct_points.toFixed(2)}</td>
                      <td>
                        <div className="covbar" title={`${(t.interval_coverage * 100).toFixed(1)}% of true values inside the range`}>
                          <span style={{ width: `${t.interval_coverage * 100}%` }} />
                          <i style={{ left: `${m.target_interval_coverage * 100}%` }} />
                          <em>{(t.interval_coverage * 100).toFixed(1)}%</em>
                        </div>
                      </td>
                      <td className="num">{t.mean_interval_width_pct_points.toFixed(1)} pts</td>
                    </tr>
                  ))}
                  <tr><td className="muted">Baseline: linear age + odometer</td><td /><td className="num muted">{m.baseline_mae_age_km_percentage_points.toFixed(2)}</td><td className="muted">no interval</td><td /></tr>
                </tbody>
              </table>
            </div>
            <p className="chart-note">Marker on each bar = target coverage. Monotonic physics constraints verified: {m.monotonic_constraints_verified ? "yes" : "NO"}. Conformal scale {card.conformal_scale}, measurement σ {card.measurement_sigma_pct_points} pts.</p>
          </section>

          <section className="grid-2">
            <div className="panel">
              <div className="panel-head"><div><div className="eyebrow">METHOD</div><h3>How an estimate is made</h3></div></div>
              <ol className="method">{card.method.map((x) => <li key={x}>{x}</li>)}</ol>
              <div className="eyebrow mt">LIMITATIONS</div>
              <ul className="limits">{card.limitations.map((x) => <li key={x}>{x}</li>)}</ul>
            </div>
            <div className="panel">
              <div className="panel-head"><div><div className="eyebrow">GLOBAL IMPORTANCE</div><h3>Average impact on SoH (pts)</h3></div></div>
              <div className="importance">
                {m.top_drivers.slice(0, 8).map((d) => (
                  <div key={d.feature} className="imp-row" title={`${d.mean_abs_contribution.toFixed(3)} SoH points on average`}>
                    <span>{d.feature.replace(/_/g, " ").replace("=", ": ")}</span>
                    <div><i style={{ width: `${(d.mean_abs_contribution / maxDriver) * 100}%` }} /></div>
                    <b>{d.mean_abs_contribution.toFixed(2)}</b>
                  </div>
                ))}
              </div>
            </div>
          </section>

          <section className="grid-2">
            <div className="panel">
              <div className="panel-head"><div><div className="eyebrow">LIVE MONITORING</div><h3>Technician-verified appraisals</h3></div></div>
              {!mon || mon.n === 0 ? <p className="muted">{mon?.message || "Loading…"}</p> : (
                <>
                  <div className="tiles small">
                    <div className="tile"><span>Verified</span><b>{mon.n}</b></div>
                    <div className="tile"><span>MAE</span><b>{mon.mae_pct_points?.toFixed(2)} pts</b></div>
                    <div className="tile"><span>Bias</span><b>{mon.bias_pct_points?.toFixed(2)} pts</b></div>
                    <div className="tile"><span>In P10–P90</span><b>{pct((mon.interval_coverage || 0) * 100, 0)}</b></div>
                  </div>
                  <ul className="verif">{mon.recent.slice(0, 6).map((r, i) => <li key={i}>#{r.appraisal_id}: measured <b>{pct(r.measured)}</b> vs predicted {pct(r.predicted_p50)} ({pct(r.p10)}–{pct(r.p90)})</li>)}</ul>
                  <p className="chart-note">{mon.note}</p>
                </>
              )}
            </div>
            {cfg && (
              <div className="panel">
                <div className="panel-head"><div><div className="eyebrow">COMMERCIAL ASSUMPTIONS</div><h3>Pricing assumptions</h3></div><span className="badge warn">prototype values</span></div>
                <div className="cfg">
                  <div><span>Pricing basis</span><b>{cfg.pricing_basis === "peer_relative" ? "Similar vehicle comparison" : String(cfg.pricing_basis)}</b></div>
                  <div><span>Pack cost</span><b>{inr(cfg.default_pack_cost_per_kwh_inr)} / kWh</b></div>
                  <div><span>Downside reserve rate</span><b>{Math.round(cfg.uncertainty_reserve_rate * 100)}%</b></div>
                  <div><span>Premium share / cap</span><b>{Math.round(cfg.premium_share * 100)}% / {cfg.premium_cap_pct_of_base}% of base</b></div>
                  <div><span>Warranty (default)</span><b>{cfg.warranty_default?.years} yr / {Number(cfg.warranty_default?.km).toLocaleString("en-IN")} km / {cfg.warranty_default?.min_soh_pct}%</b></div>
                  {Object.entries(cfg.fault_reserve_inr || {}).map(([k, v]) => <div key={k}><span>Fault reserve · {k}</span><b>{inr(v as number)}</b></div>)}
                  <div><span>Battery test cost</span><b>{inr(cfg.battery_test_cost_inr)}</b></div>
                </div>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
