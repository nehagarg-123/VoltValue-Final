"use client";

import { useEffect, useMemo, useState } from "react";
import type { FieldMeta, Profile, Report } from "../lib/api";
import { FIELD_LABELS, MODELS, api, fmtDate, inr, json, km, modelName, pct } from "../lib/api";
import { ConfidenceMeter, DriverBars, OdometerTimeline, ProjectionChart, Waterfall } from "./charts";

const NUMERIC = ["battery_capacity_kwh", "registration_year", "registration_month", "odometer_km", "dc_fast_charge_pct", "charging_sessions_total", "measured_soh_pct", "base_value_inr"];
const EDITABLE = ["model", "battery_chemistry", "battery_capacity_kwh", "registration_year", "registration_month", "odometer_km", "dc_fast_charge_pct", "charging_sessions_total", "climate", "measured_soh_pct", "base_value_inr"];
const SOURCE_LABEL: Record<string, string> = {
  "rules+llm": "Parser + LLM agree", rules: "Document parser", llm: "LLM (text)", llm_vision: "LLM (scanned image)",
  manual: "Entered / corrected", technician: "Technician test",
};

function SourceBadge({ m }: { m?: FieldMeta }) {
  if (!m) return <span className="badge ghost">Not found</span>;
  const tone = m.source === "rules+llm" || m.source === "technician" || m.source === "manual" ? "ok" : m.needs_review ? "warn" : "neutral";
  return <span className={`badge ${tone}`}>{SOURCE_LABEL[m.source] || m.source}</span>;
}

function ConfBar({ v }: { v?: number }) {
  if (v == null) return <span className="muted">—</span>;
  const tone = v >= 0.9 ? "ok" : v >= 0.7 ? "mid" : "low";
  return (
    <span className="confbar" title={`Field confidence ${(v * 100).toFixed(0)}%`}>
      <span><span className={tone} style={{ width: `${v * 100}%` }} /></span>
      <em>{(v * 100).toFixed(0)}%</em>
    </span>
  );
}

export default function Dashboard({ report, onChange, onNew }: { report: Report; onChange: (r: Report) => void; onNew: () => void }) {
  const est = report.estimate;
  const pr = report.pricing;
  const [draft, setDraft] = useState<Profile>(report.profile);
  const [verified, setVerified] = useState<string[]>([]);
  const [actor, setActor] = useState("");
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState<{ tone: string; text: string } | null>(null);
  const [tech, setTech] = useState({ soh: "", method: "OBD / BMS read-out", technician: "", notes: "" });

  useEffect(() => { setDraft(report.profile); setVerified([]); }, [report]);

  const dirty = useMemo(() => JSON.stringify(draft) !== JSON.stringify(report.profile) || verified.length > 0, [draft, report.profile, verified]);
  const fields = report.extraction.fields || {};
  const needsReview = EDITABLE.filter((k) => fields[k]?.needs_review && !fields[k]?.verified);
  const flags = pr?.risk_flags?.length ? pr.risk_flags : report.extraction.flags || [];
  const rollback = flags.some((f) => f.code === "odometer_rollback");

  const setField = (k: string, v: string) =>
    setDraft((d) => ({ ...d, [k]: v === "" ? null : NUMERIC.includes(k) ? Number(v) : v }));

  const act = async (key: string, fn: () => Promise<Report>, ok: string) => {
    setBusy(key);
    setMsg(null);
    try {
      onChange(await fn());
      setMsg({ tone: "ok", text: ok });
    } catch (e) {
      setMsg({ tone: "critical", text: e instanceof Error ? e.message : "Request failed" });
    } finally {
      setBusy("");
    }
  };

  const saveReview = () =>
    act("review", () => api<Report>(`/api/appraisals/${report.appraisal_id}/review`, json("PUT", { profile: draft, actor: actor.trim() || null, verified_fields: verified })),
      "Review saved. Estimate and offer recalculated; changes recorded in the audit trail.");

  const submitTech = () => {
    const v = Number(tech.soh);
    if (!tech.soh || !Number.isFinite(v) || v < 30 || v > 100) { setMsg({ tone: "critical", text: "Enter a measured SoH between 30 and 100%." }); return; }
    act("verify", () => api<Report>(`/api/appraisals/${report.appraisal_id}/verification`, json("POST", { measured_soh_pct: v, method: tech.method, technician: tech.technician || null, notes: tech.notes || null })),
      "Technician result recorded. The appraisal was re-run with the measured SoH (Tier A) and logged for model monitoring.");
  };


  return (
    <div className="dash">
      {/* ---------- header ---------- */}
      <section className="dash-head">
        <div>
          <div className="crumbs"><span className="muted">{fmtDate(report.created_at)}</span></div>
          <h1>{(report.label || modelName(report.profile.model)).replace(/^DEMO\s+/, "").replace(/\s*·\s*synthetic documents$/i, "")}</h1>
          <p className="sub">
            {modelName(report.profile.model)} · {report.profile.registration_year ?? "year ?"} · {km(report.profile.odometer_km)}
            {report.vin && <> · VIN <code>{report.vin}</code></>}
          </p>
        </div>
        <div className="head-actions no-print">
          <button className="btn-ghost" onClick={() => window.print()}>Battery certificate (PDF)</button>
          <button className="btn-primary" onClick={onNew}>+ New appraisal</button>
        </div>
      </section>

      {report.pricing_error && <div className="alert warning">Offer pending — {report.pricing_error} Add it in the review panel below and save.</div>}
      {(est?.legacy || !est) && (
        <div className="alert info rerun">
          {est ? "This appraisal was created by an earlier model version." : "This appraisal has extracted data but no estimate yet."}
          <button className="btn-ghost small-inline" disabled={busy === "review"} onClick={() =>
            act("review", () => api<Report>(`/api/appraisals/${report.appraisal_id}/review`, json("PUT", { profile: report.profile, actor: "system re-run", note: "Re-run with current model" })), "Re-run complete with the current model and pricing engine.")}>
            {busy === "review" ? "Running…" : "Re-run with current model"}
          </button>
        </div>
      )}

      {/* ---------- KPI row ---------- */}
      {est && (
        <section className="kpis">
          <div className="panel kpi kpi-soh">
            <div className="kpi-label">Estimated state of health</div>
            <div className="kpi-big">{pct(est.soh_p50)}<span className="grade-pill">Grade {pr?.grade ?? "—"}</span></div>
            <div className="kpi-sub">P10–P90 range {pct(est.soh_p10)} – {pct(est.soh_p90)}</div>
            {est.confidence_score != null && (
              <div className="kpi-row"><span>Confidence · {est.confidence}</span><ConfidenceMeter score={est.confidence_score} label={est.confidence || "low"} /></div>
            )}
          </div>

          <div className="panel kpi kpi-offer">
            <div className="kpi-label">Recommended trade-in offer</div>
            <div className="kpi-big">{pr ? inr(pr.offer_inr) : "Pending"}</div>
            {pr?.offer_range_inr && <div className="kpi-sub">Negotiation range {inr(pr.offer_range_inr.low)} – {inr(pr.offer_range_inr.high)}</div>}
          </div>

          {est.projection && (
            <div className="panel kpi">
              <div className="kpi-label">Degradation rate</div>
              <div className="kpi-big">{est.projection.fade_rate_pts_per_year != null ? est.projection.fade_rate_pts_per_year.toFixed(2) : "—"}<small>pts / yr</small></div>
              <div className="kpi-sub">
                {est.projection.relative_to_reference_curve != null
                  ? `Ageing at ${est.projection.relative_to_reference_curve.toFixed(2)}× the reference curve`
                  : "Too young to compare with the reference curve"}
              </div>
              {pr?.warranty && (
                <div className="kpi-row small">
                  <span>Battery warranty</span>
                  <b>{pr.warranty.active ? `${pr.warranty.remaining_years.toFixed(1)} yr / ${km(pr.warranty.remaining_km)} left` : "Expired"}</b>
                </div>
              )}
            </div>
          )}
        </section>
      )}

      {/* ---------- valuation + drivers ---------- */}
      <section className="grid-2">
        {pr?.waterfall && (
          <div className="panel">
            <div className="panel-head"><div><div className="eyebrow">TRANSPARENT VALUATION</div><h3>How the offer is built</h3></div>
              <span className="badge neutral">{pr.pricing_basis === "peer_relative" ? "Peer-relative pricing" : "Absolute pricing"}</span></div>
            <Waterfall steps={pr.waterfall} />
            {pr.battery_test_value && (
              <div className={`voi ${pr.battery_test_value.recommended ? "yes" : ""}`}>
                <b>{pr.battery_test_value.recommended ? "Recommended next step: run a battery SoH test" : "Battery test optional"}</b>
                <span>
                  A ~{inr(pr.battery_test_value.test_cost_inr)} BMS test is expected to narrow the range to ±{(pr.battery_test_value.expected_width_with_test_pct_points / 2).toFixed(1)} pts and
                  release about <b>{inr(pr.battery_test_value.reserve_released_inr)}</b> of downside reserve.
                </span>
              </div>
            )}
            <details className="assumptions">
              <summary>Formula &amp; commercial assumptions</summary>
              <ul>
                <li>Reference SoH for pricing: {pct(pr.reference_soh_pct)} ({pr.pricing_basis === "peer_relative" ? "expected for same model, age and mileage" : "new battery"})</li>
                {pr.warranty_reserve_relief_pct ? <li>Warranty relief on reserve: {pr.warranty_reserve_relief_pct}%</li> : null}
                {pr.fault_reserves?.map((f) => <li key={f.code}>Fault reserve {f.code} ({f.category}): {inr(f.reserve_inr)}</li>)}
                {pr.assumptions?.map((a) => <li key={a}>{a}</li>)}
              </ul>
            </details>
          </div>
        )}
        {est && est.drivers?.length > 0 && (
          <div className="panel">
            <div className="panel-head"><div><div className="eyebrow">EXPLAINABLE ESTIMATE</div><h3>What moves the SoH estimate</h3></div></div>
            <DriverBars drivers={est.drivers.slice(0, 7)} baseline={est.baseline_soh} />
            {est.measurement && (
              <p className="chart-note">
                Reported SoH {pct(est.measurement.measured_soh_pct)} fused with the usage model ({pct(est.usage_prior?.p50)}) — measurement weight {Math.round(est.measurement.measurement_weight * 100)}%
                {est.measurement.conflict ? `; disagreement z = ${est.measurement.z_score}, flagged as an evidence conflict.` : "; consistent with usage evidence."}
              </p>
            )}
            {!!est.imputed_fields?.length && <p className="chart-note">Unknown inputs handled by multiple imputation (range widened): {est.imputed_fields.join(", ")}.</p>}
            {!!est.out_of_distribution?.length && <p className="chart-note warn-text">Outside training envelope: {est.out_of_distribution.join("; ")}.</p>}
          </div>
        )}
      </section>

      {/* ---------- projection + risks ---------- */}
      <section className="grid-2">
        {est?.projection?.points && (
          <div className="panel">
            <div className="panel-head"><div><div className="eyebrow">DEGRADATION OUTLOOK</div><h3>Projected SoH over the next 6 years</h3></div></div>
            <ProjectionChart points={est.projection.points} warrantyMin={pr?.warranty?.terms.min_soh_pct}
              warrantyYears={pr?.warranty?.active ? pr.warranty.years_to_expiry : null} />
            <p className="chart-note">
              Assumes {km(est.projection.annual_km_assumed)}/year ({est.projection.annual_km_source}). {est.projection.method}
              {pr?.warranty?.active && pr.warranty.projected_soh_at_expiry_p50 != null && ` Expected SoH at warranty expiry: ${pct(pr.warranty.projected_soh_at_expiry_p50)}.`}
            </p>
          </div>
        )}
        <div className="panel">
          <div className="panel-head"><div><div className="eyebrow">RISK REVIEW</div><h3>Flags &amp; recommended actions</h3></div>
            <span className="badge neutral">{flags.length} flag{flags.length === 1 ? "" : "s"}</span></div>
          {flags.length ? (
            <ul className="flags">
              {flags.map((f, i) => (
                <li key={i} className={`sev-${f.severity}`}>
                  <span className="sev">{f.severity === "critical" ? "Critical" : f.severity === "warning" ? "Warning" : "Info"}</span>
                  <div><b>{f.message}</b>{f.action && <small>→ {f.action}</small>}</div>
                </li>
              ))}
            </ul>
          ) : <p className="muted">No risk flags raised.</p>}
        </div>
      </section>

      {/* ---------- evidence review ---------- */}
      <section className="panel no-print-edit">
        <div className="panel-head">
          <div><div className="eyebrow">HUMAN-IN-THE-LOOP</div><h3>Evidence review</h3>
            <p className="muted">Every value shows where it came from. {needsReview.length ? `${needsReview.length} field(s) need review.` : "No fields are flagged for review."}</p></div>
          <div className="review-actions no-print">
            <input placeholder="Reviewer name" value={actor} onChange={(e) => setActor(e.target.value)} maxLength={120} />
            <button className="btn-primary" disabled={!dirty || busy === "review"} onClick={saveReview}>{busy === "review" ? "Saving…" : "Save review & recalculate"}</button>
          </div>
        </div>
        {report.extraction.documents.length > 0 && (
          <div className="docs">
            {report.extraction.documents.map((d, i) => (
              <span key={i} className="doc"><b>{d.filename}</b><small>{d.kind.replace("_", " ")} · {d.pages ?? "?"} p · {d.scanned ? "scanned" : "text"} · {d.mode || "—"}</small></span>
            ))}
          </div>
        )}
        {[...report.extraction.warnings].map((w, i) => <div key={i} className="alert info">{w}</div>)}
        <div className="table-wrap">
          <table className="evidence">
            <thead><tr><th>Field</th><th>Value</th><th>Source</th><th>Confidence</th><th>Evidence in document</th><th className="no-print">Confirm</th></tr></thead>
            <tbody>
              {EDITABLE.map((k) => {
                const m = fields[k];
                const v = (draft as Record<string, unknown>)[k];
                return (
                  <tr key={k} className={m?.needs_review && !m?.verified ? "review" : ""}>
                    <td>{FIELD_LABELS[k]}</td>
                    <td>
                      {k === "model" ? (
                        <select value={(v as string) || ""} onChange={(e) => setField(k, e.target.value)}>
                          <option value="">Not stated</option>{Object.entries(MODELS).map(([a, b]) => <option key={a} value={a}>{b}</option>)}
                        </select>
                      ) : k === "battery_chemistry" ? (
                        <select value={(v as string) || ""} onChange={(e) => setField(k, e.target.value)}>
                          <option value="">Not stated</option>{["LFP", "NMC", "NCA", "OTHER"].map((x) => <option key={x}>{x}</option>)}
                        </select>
                      ) : k === "climate" ? (
                        <select value={(v as string) || ""} onChange={(e) => setField(k, e.target.value)}>
                          <option value="">Not stated</option>{["hot", "moderate", "cool"].map((x) => <option key={x}>{x}</option>)}
                        </select>
                      ) : (
                        <input type="number" value={v == null ? "" : String(v)} onChange={(e) => setField(k, e.target.value)} />
                      )}
                    </td>
                    <td><SourceBadge m={m} />{m?.verified && <span className="badge ok ml">verified</span>}</td>
                    <td><ConfBar v={m?.confidence} /></td>
                    <td className="evid">
                      {m?.evidence ? <q>{m.evidence}</q> : <span className="muted">—</span>}
                      {m?.conflict && <small className="warn-text">Conflict: {m.conflict}</small>}
                      {m?.note && <small>{m.note}</small>}
                    </td>
                    <td className="no-print">
                      {m && !m.verified && (
                        <input type="checkbox" aria-label={`Confirm ${FIELD_LABELS[k]}`} checked={verified.includes(k)}
                          onChange={(e) => setVerified((s) => (e.target.checked ? [...s, k] : s.filter((x) => x !== k)))} />
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <div className="faults-row">
          <b>Fault codes</b>
          {draft.faults.length ? draft.faults.map((f, i) => (
            <span key={i} className={`chip cat-${f.category}`}>{f.code || "fault"} · {f.category}
              <button className="no-print" aria-label="Remove fault" onClick={() => setDraft((d) => ({ ...d, faults: d.faults.filter((_, k) => k !== i) }))}>✕</button>
            </span>
          )) : <span className="muted">None reported</span>}
        </div>
        {msg && <div className={`alert ${msg.tone}`}>{msg.text}</div>}
      </section>

      {/* ---------- history: odometer / verification / audit ---------- */}
      <section className="grid-2">
        <div className="panel">
          <div className="panel-head"><div><div className="eyebrow">SERVICE HISTORY</div><h3>Odometer integrity</h3></div></div>
          <OdometerTimeline visits={report.extraction.service_visits || []} rollback={rollback} />
        </div>
        <div className="panel no-print">
          <div className="panel-head"><div><div className="eyebrow">CLOSE THE LOOP</div><h3>Technician verification</h3></div></div>
          <p className="muted">Record a measured SoH. It re-runs this appraisal at Tier A and feeds model monitoring.</p>
          <div className="grid2">
            <label className="fld">Measured SoH (%)<input type="number" min={30} max={100} step={0.1} value={tech.soh} onChange={(e) => setTech({ ...tech, soh: e.target.value })} /></label>
            <label className="fld">Method
              <select value={tech.method} onChange={(e) => setTech({ ...tech, method: e.target.value })}>
                <option>OBD / BMS read-out</option><option>Full capacity discharge test</option><option>OEM service tool</option>
              </select>
            </label>
            <label className="fld">Technician<input value={tech.technician} onChange={(e) => setTech({ ...tech, technician: e.target.value })} maxLength={120} /></label>
            <label className="fld">Notes<input value={tech.notes} onChange={(e) => setTech({ ...tech, notes: e.target.value })} maxLength={1000} /></label>
          </div>
          <button className="btn-secondary" disabled={busy === "verify"} onClick={submitTech}>{busy === "verify" ? "Recording…" : "Record verified SoH"}</button>
          {report.verifications.length > 0 && (
            <ul className="verif">
              {report.verifications.map((v) => (
                <li key={v.id}>
                  <b>{pct(v.measured_soh_pct)}</b> measured vs {pct(v.predicted_p50)} predicted
                  <span className={`badge ${v.within_interval ? "ok" : "warn"}`}>{v.within_interval ? "inside P10–P90" : "outside range"}</span>
                  <small>{v.method} · {v.technician || "technician"} · {fmtDate(v.created_at)}</small>
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>

      <section className="panel no-print">
        <div className="panel-head"><div><div className="eyebrow">AUDIT TRAIL</div><h3>Versions &amp; changes</h3></div></div>
        <ul className="timeline">
          {report.history.map((h) => (
            <li key={`p${h.prediction_id}`}><span className="dot" /><div><b>{h.trigger === "initial" ? "Initial appraisal" : h.trigger === "review" ? "Re-run after review" : "Re-run after technician verification"}</b>
              <small>{fmtDate(h.created_at)} · SoH {pct(h.soh_p50)} · offer {inr(h.offer_inr)}</small></div></li>
          ))}
          {report.audit.filter((a) => a.action === "review").map((a, i) => {
            const ch = (a.detail?.changes as { field: string; from: unknown; to: unknown }[]) || [];
            return (
              <li key={`a${i}`}><span className="dot alt" /><div><b>Reviewed by {a.actor || "appraiser"}</b>
                <small>{fmtDate(a.created_at)} · {ch.length ? ch.map((c) => `${FIELD_LABELS[c.field] || c.field}: ${String(c.from ?? "—")} → ${String(c.to ?? "—")}`).join("; ") : "fields confirmed, no changes"}</small></div></li>
            );
          })}
        </ul>
      </section>


    </div>
  );
}
