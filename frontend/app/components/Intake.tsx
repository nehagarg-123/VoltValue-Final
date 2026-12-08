"use client";

import { DragEvent, useEffect, useState } from "react";
import type { Report } from "../lib/api";
import { MODELS, api, json, km, modelName } from "../lib/api";

type Sample = { case_id: string; layout: string; dialect: string; scanned: string; tags: string[]; model: string | null; registration_year: number | null; odometer_km: number | null };
type Mode = "upload" | "quick" | "demo";

const STAGES = ["Reading documents", "Extracting & cross-checking fields", "Estimating battery health", "Pricing the trade-in"];

function Stages({ active }: { active: boolean }) {
  const [i, setI] = useState(0);
  useEffect(() => {
    if (!active) { setI(0); return; }
    const t = setInterval(() => setI((x) => Math.min(x + 1, STAGES.length - 1)), 1800);
    return () => clearInterval(t);
  }, [active]);
  if (!active) return null;
  return (
    <div className="stages" aria-live="polite">
      {STAGES.map((s, k) => (
        <div key={s} className={k < i ? "done" : k === i ? "now" : ""}>
          <span>{k < i ? "✓" : k === i ? <i className="spinner" /> : k + 1}</span>{s}
        </div>
      ))}
    </div>
  );
}

export default function Intake({ onDone, gemini }: { onDone: (r: Report) => void; gemini: boolean }) {
  const [mode, setMode] = useState<Mode>("upload");
  const [files, setFiles] = useState<{ file: File; kind: string }[]>([]);
  const [drag, setDrag] = useState(false);
  const [label, setLabel] = useState("");
  const [vin, setVin] = useState("");
  const [base, setBase] = useState("");
  const [cap, setCap] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [samples, setSamples] = useState<Sample[]>([]);
  const [q, setQ] = useState({ model: "", registration_year: "", registration_month: "", odometer_km: "", battery_capacity_kwh: "", dc_fast_charge_pct: "", climate: "", measured_soh_pct: "", base_value_inr: "" });

  useEffect(() => {
    if (mode === "demo" && !samples.length) api<Sample[]>("/api/samples").then(setSamples).catch((e) => setError(e.message));
  }, [mode, samples.length]);

  const addFiles = (list: FileList | null) => {
    if (!list) return;
    const pdfs = Array.from(list).filter((f) => f.type === "application/pdf" || f.name.toLowerCase().endsWith(".pdf"));
    if (pdfs.length < list.length) setError("Only PDF documents are accepted; other files were ignored.");
    else setError("");
    setFiles((cur) => [...cur, ...pdfs.map((file) => ({ file, kind: /serv|history/i.test(file.name) ? "service_history" : /diag/i.test(file.name) ? "diagnostic" : "auto" }))].slice(0, 5));
  };

  const vinOk = !vin || /^[A-HJ-NPR-Z0-9]{17}$/i.test(vin.trim());

  const run = async (fn: () => Promise<Report>) => {
    setBusy(true);
    setError("");
    try {
      onDone(await fn());
    } catch (e) {
      setError(e instanceof Error ? e.message : "Appraisal failed");
    } finally {
      setBusy(false);
    }
  };

  const submitUpload = () => {
    if (!files.length) return setError("Add at least one diagnostic report or service-history PDF.");
    if (!vinOk) return setError("VIN must be 17 characters (letters and digits, no I, O or Q).");
    if (base && (!Number.isFinite(+base) || +base < 0)) return setError("Enter a valid base vehicle value.");
    if (cap && (!Number.isFinite(+cap) || +cap <= 0 || +cap > 250)) return setError("Pack capacity must be between 0 and 250 kWh.");
    const form = new FormData();
    files.forEach((f) => form.append("files", f.file));
    form.append("kinds", files.map((f) => f.kind).join(","));
    if (label.trim()) form.append("label", label.trim());
    if (vin.trim()) form.append("vin", vin.trim().toUpperCase());
    if (base) form.append("base_value_inr", String(Math.round(+base)));
    if (cap) form.append("battery_capacity_kwh", cap);
    run(() => api<Report>("/api/appraise", { method: "POST", body: form }));
  };

  const submitQuick = () => {
    if (!vinOk) return setError("VIN must be 17 characters (letters and digits, no I, O or Q).");
    const n = (v: string) => (v.trim() === "" ? null : Number(v));
    const profile = {
      model: q.model || null, registration_year: n(q.registration_year), registration_month: n(q.registration_month),
      odometer_km: n(q.odometer_km), battery_capacity_kwh: n(q.battery_capacity_kwh), dc_fast_charge_pct: n(q.dc_fast_charge_pct),
      climate: q.climate || null, measured_soh_pct: n(q.measured_soh_pct), base_value_inr: n(q.base_value_inr), faults: [], battery_events: [],
    };
    if (!profile.registration_year && !profile.odometer_km) return setError("Enter at least the registration year or the odometer reading.");
    run(() => api<Report>("/api/appraisals/quick", json("POST", { label: label.trim() || null, vin: vin.trim() || null, profile })));
  };

  return (
    <section className="intake">
      <div className="panel intake-main">
        <div className="seg" role="tablist">
          {([["upload", "Upload documents"], ["quick", "Quick appraisal"], ["demo", "Demo cases"]] as [Mode, string][]).map(([m, t]) => (
            <button key={m} role="tab" aria-selected={mode === m} className={mode === m ? "on" : ""} onClick={() => { setMode(m); setError(""); }} disabled={busy}>{t}</button>
          ))}
        </div>

        {mode !== "demo" && (
          <div className="grid2">
            <label className="fld">Appraisal label<input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="e.g. Nexon EV · MH12AB1234" maxLength={200} /></label>
            <label className="fld">VIN <span className="opt">optional</span>
              <input value={vin} onChange={(e) => setVin(e.target.value.toUpperCase())} placeholder="17 characters" maxLength={17} className={vinOk ? "" : "invalid"} aria-invalid={!vinOk} />
            </label>
          </div>
        )}

        {mode === "upload" && (
          <>
            <label className={`dropzone ${drag ? "drag" : ""}`}
              onDragOver={(e: DragEvent) => { e.preventDefault(); setDrag(true); }}
              onDragLeave={() => setDrag(false)}
              onDrop={(e: DragEvent) => { e.preventDefault(); setDrag(false); addFiles(e.dataTransfer.files); }}>
              <input type="file" accept="application/pdf,.pdf" multiple onChange={(e) => { addFiles(e.target.files); e.target.value = ""; }} />
              <span className="dz-icon">⇪</span>
              <b>Drop diagnostic reports and service histories</b>
              <small>PDF · up to 5 files · 20 MB each</small>
            </label>
            {files.length > 0 && (
              <ul className="filelist">
                {files.map((f, i) => (
                  <li key={i}>
                    <span className="file-ico">PDF</span>
                    <span className="file-name">{f.file.name}<small>{(f.file.size / 1024).toFixed(0)} KB</small></span>
                    <select value={f.kind} onChange={(e) => setFiles((cur) => cur.map((x, k) => (k === i ? { ...x, kind: e.target.value } : x)))} aria-label="Document type">
                      <option value="auto">Detect type</option>
                      <option value="diagnostic">Diagnostic report</option>
                      <option value="service_history">Service history</option>
                    </select>
                    <button className="icon-btn" onClick={() => setFiles((cur) => cur.filter((_, k) => k !== i))} aria-label={`Remove ${f.file.name}`}>✕</button>
                  </li>
                ))}
              </ul>
            )}
            <div className="grid2">
              <label className="fld">Base vehicle value (₹) <span className="opt">if not in documents</span>
                <input type="number" min={0} value={base} onChange={(e) => setBase(e.target.value)} placeholder="Used-car guide price" />
              </label>
              <label className="fld">Pack capacity (kWh) <span className="opt">if not in documents</span>
                <input type="number" min={0.1} step={0.1} value={cap} onChange={(e) => setCap(e.target.value)} placeholder="e.g. 40.5" />
              </label>
            </div>
            <button className="btn-primary wide" disabled={busy || !files.length} onClick={submitUpload}>
              {busy ? <><i className="spinner" />Appraising…</> : `Run battery appraisal${files.length > 1 ? ` on ${files.length} documents` : ""} →`}
            </button>
          </>
        )}

        {mode === "quick" && (
          <>
            <p className="hint">No documents? Enter the details you know.</p>
            <div className="grid3">
              <label className="fld">Vehicle model
                <select value={q.model} onChange={(e) => setQ({ ...q, model: e.target.value })}>
                  <option value="">Not known</option>
                  {Object.entries(MODELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                </select>
              </label>
              <label className="fld">Registration year<input type="number" min={2005} max={2027} value={q.registration_year} onChange={(e) => setQ({ ...q, registration_year: e.target.value })} /></label>
              <label className="fld">Registration month<input type="number" min={1} max={12} value={q.registration_month} onChange={(e) => setQ({ ...q, registration_month: e.target.value })} /></label>
              <label className="fld">Odometer (km)<input type="number" min={0} value={q.odometer_km} onChange={(e) => setQ({ ...q, odometer_km: e.target.value })} /></label>
              <label className="fld">Pack capacity (kWh)<input type="number" step={0.1} value={q.battery_capacity_kwh} onChange={(e) => setQ({ ...q, battery_capacity_kwh: e.target.value })} /></label>
              <label className="fld">DC fast-charge share (%)<input type="number" min={0} max={100} value={q.dc_fast_charge_pct} onChange={(e) => setQ({ ...q, dc_fast_charge_pct: e.target.value })} /></label>
              <label className="fld">Operating climate
                <select value={q.climate} onChange={(e) => setQ({ ...q, climate: e.target.value })}>
                  <option value="">Not known</option><option value="hot">Hot</option><option value="moderate">Moderate</option><option value="cool">Cool</option>
                </select>
              </label>
              <label className="fld">Measured SoH (%) <span className="opt">from a test</span><input type="number" min={30} max={100} step={0.1} value={q.measured_soh_pct} onChange={(e) => setQ({ ...q, measured_soh_pct: e.target.value })} /></label>
              <label className="fld">Base vehicle value (₹)<input type="number" min={0} value={q.base_value_inr} onChange={(e) => setQ({ ...q, base_value_inr: e.target.value })} /></label>
            </div>
            <button className="btn-primary wide" disabled={busy} onClick={submitQuick}>
              {busy ? <><i className="spinner" />Appraising…</> : "Run quick appraisal →"}
            </button>
          </>
        )}

        {mode === "demo" && (
          <>
            <div className="sample-grid">
              {samples.map((s) => (
                <button key={s.case_id} className="sample" disabled={busy} onClick={() => run(() => api<Report>(`/api/samples/${s.case_id}/appraise`, { method: "POST" }))}>
                  <span className="sample-id">{s.case_id}</span>
                  <b>{modelName(s.model)}</b>
                  <small>{s.registration_year ?? "year ?"} · {km(s.odometer_km)}</small>
                </button>
              ))}
              {!samples.length && !error && <p className="muted">Loading demo cases…</p>}
            </div>
          </>
        )}
        <Stages active={busy} />
        {error && <div className="alert critical" role="alert">{error}</div>}
      </div>

      <aside className="panel intake-side">
        <div className="eyebrow">HOW IT WORKS</div>
        <h3>From report to estimated value</h3>
        <ol className="how">
          <li><span>1</span><div><b>Upload your report</b><small>Add your battery diagnostic report or service history.</small></div></li>
          <li><span>2</span><div><b>Check battery health</b><small>VoltValue reviews the available battery information and estimates its health.</small></div></li>
          <li><span>3</span><div><b>Get an estimated value</b><small>See the battery health range and estimated trade-in value.</small></div></li>
        </ol>
      </aside>
    </section>
  );
}
