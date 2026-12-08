"use client";

import { useState } from "react";
import type { Driver, ProjectionPoint } from "../lib/api";
import { inr, km, pct, signedInr } from "../lib/api";

/* Chart tokens (validated: blue/red diverging pair passes CVD + contrast; gray is de-emphasis only, always labelled). */
const C = {
  blue: "#257de0",
  red: "#ec4647",
  gray: "#7a7a7a",
  grid: "#e7e7e7",
  axis: "#c2c2c2",
  ink: "#191919",
  ink2: "#666666",
  warn: "#f2a600",
};

/** Rounded data-end, square at the baseline (horizontal bar). */
function hbarPath(x0: number, x1: number, y: number, h: number, r = 4) {
  const left = Math.min(x0, x1), right = Math.max(x0, x1);
  const w = right - left;
  const rr = Math.min(r, w / 2, h / 2);
  if (w <= 0.5) return "";
  if (x1 >= x0) return `M${left},${y} H${right - rr} Q${right},${y} ${right},${y + rr} V${y + h - rr} Q${right},${y + h} ${right - rr},${y + h} H${left} Z`;
  return `M${right},${y} H${left + rr} Q${left},${y} ${left},${y + rr} V${y + h - rr} Q${left},${y + h} ${left + rr},${y + h} H${right} Z`;
}

export function ConfidenceMeter({ score, label }: { score: number; label: string }) {
  const segs = 10;
  const on = Math.round((score / 100) * segs);
  return (
    <div className="confmeter" aria-label={`Confidence ${label}, score ${score} of 100`}>
      <div className="confmeter-segs">
        {Array.from({ length: segs }).map((_, i) => (
          <span key={i} className={i < on ? `on tone-${label}` : ""} />
        ))}
      </div>
      <span className="confmeter-val">{score}<small>/100</small></span>
    </div>
  );
}

/* ------------------------------------------------------------------ Valuation waterfall */
export function Waterfall({ steps }: { steps: { label: string; amount_inr: number; kind: string }[] }) {
  const [hover, setHover] = useState<number | null>(null);
  const W = 560, rowH = 40, barH = 22, labelW = 190, valueW = 120;
  const plotW = W - labelW - valueW;
  const H = steps.length * rowH + 8;
  let running = 0;
  const bars = steps.map((s) => {
    if (s.kind === "base" || s.kind === "total") {
      const b = { ...s, from: 0, to: s.amount_inr };
      running = s.amount_inr;
      return b;
    }
    const b = { ...s, from: running, to: running + s.amount_inr };
    running += s.amount_inr;
    return b;
  });
  const maxV = Math.max(...bars.map((b) => Math.max(b.from, b.to)), 1);
  const minV = Math.min(...bars.filter((b) => b.kind !== "base" && b.kind !== "total").map((b) => Math.min(b.from, b.to)), maxV);
  const floor = Math.max(0, minV - (maxV - minV) * 0.6); // zoom so small adjustments stay visible
  const sx = (v: number) => labelW + ((v - floor) / (maxV - floor)) * plotW;
  return (
    <div className="chart">
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label="Valuation waterfall">
        {floor > 0 && (
          <text x={labelW} y={H - 1} className="axis-note">axis starts at {inr(Math.round(floor))}</text>
        )}
        {bars.map((b, i) => {
          const y = i * rowH + (rowH - barH) / 2;
          const total = b.kind === "base" || b.kind === "total";
          const fill = total ? C.ink : b.amount_inr >= 0 ? C.blue : C.red;
          const x0 = total ? labelW : sx(b.from);
          const x1 = sx(b.to);
          return (
            <g key={i} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)} style={{ cursor: "default" }}>
              <rect x={0} y={i * rowH} width={W} height={rowH} fill={hover === i ? "#f4f7f6" : "transparent"} />
              <text x={0} y={y + barH / 2 + 4} className={total ? "wf-label strong" : "wf-label"}>{b.label}</text>
              {i > 0 && !total && <line x1={sx(b.from)} x2={sx(b.from)} y1={y - (rowH - barH)} y2={y} stroke={C.axis} strokeWidth={1} />}
              <path d={hbarPath(x0, Math.abs(x1 - x0) < 2 ? x0 + (b.amount_inr >= 0 ? 2 : -2) : x1, y, barH)} fill={fill} opacity={total ? 0.9 : 1} />
              <text x={W} y={y + barH / 2 + 4} textAnchor="end" className={total ? "wf-value strong" : "wf-value"}>
                {total ? inr(b.amount_inr) : signedInr(b.amount_inr)}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

/* ------------------------------------------------------------------ SoH drivers (diverging) */
export function DriverBars({ drivers, baseline }: { drivers: Driver[]; baseline?: number }) {
  const W = 560, rowH = 44, barH = 18, labelW = 230, valueW = 70;
  const plotW = W - labelW - valueW;
  const maxAbs = Math.max(0.5, ...drivers.map((d) => Math.abs(d.contribution)));
  const mid = labelW + plotW / 2;
  const sx = (v: number) => mid + (v / maxAbs) * (plotW / 2);
  const H = drivers.length * rowH + 22;
  return (
    <div className="chart">
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label="Factors moving the SoH estimate">
        <line x1={mid} x2={mid} y1={0} y2={H - 18} stroke={C.axis} strokeWidth={1} />
        <text x={labelW} y={H - 4} className="axis-note">← lowers SoH</text>
        <text x={W - valueW} y={H - 4} textAnchor="end" className="axis-note">raises SoH →</text>
        {drivers.map((d, i) => {
          const y = i * rowH + 6;
          const v = d.contribution;
          return (
            <g key={d.feature}>
              <title>{`${d.label || d.feature}: ${v >= 0 ? "+" : ""}${v.toFixed(2)} SoH points${d.value_text ? ` (${d.value_text})` : ""}`}</title>
              <text x={0} y={y + 8} className="wf-label strong">{d.label || d.feature}</text>
              <text x={0} y={y + 24} className="wf-sub">
                {d.value_text}{d.observed === false ? " · imputed" : ""}
              </text>
              <path d={hbarPath(mid, sx(v), y + 4, barH)} fill={d.kind === "measurement" ? C.ink : v >= 0 ? C.blue : C.red} />
              <text x={W} y={y + 18} textAnchor="end" className="wf-value">{v >= 0 ? "+" : "−"}{Math.abs(v).toFixed(2)} pts</text>
            </g>
          );
        })}
      </svg>
      {baseline != null && <p className="chart-note">Contributions are SoH points relative to the synthetic-fleet baseline of {baseline.toFixed(1)}%.</p>}
    </div>
  );
}

/* ------------------------------------------------------------------ Degradation projection */
export function ProjectionChart({
  points, warrantyMin, warrantyYears,
}: { points: ProjectionPoint[]; warrantyMin?: number; warrantyYears?: number | null }) {
  const [hover, setHover] = useState<number | null>(null);
  const W = 560, H = 250, L = 40, R = 16, T = 14, B = 34;
  const xs = points.map((p) => p.years_from_now);
  const yMin = Math.min(...points.map((p) => p.soh_p10), warrantyMin ?? 100) - 3;
  const lo = Math.max(0, Math.floor(yMin / 5) * 5);
  const hi = 100;
  const sx = (v: number) => L + ((v - xs[0]) / (xs[xs.length - 1] - xs[0] || 1)) * (W - L - R);
  const sy = (v: number) => T + ((hi - v) / (hi - lo)) * (H - T - B);
  const band = points.map((p) => `${sx(p.years_from_now)},${sy(p.soh_p90)}`).join(" ") + " " +
    [...points].reverse().map((p) => `${sx(p.years_from_now)},${sy(p.soh_p10)}`).join(" ");
  const line = points.map((p, i) => `${i ? "L" : "M"}${sx(p.years_from_now)},${sy(p.soh_p50)}`).join(" ");
  const yt: number[] = [];
  for (let t = lo; t <= hi; t += 5) yt.push(t);
  const hp = hover != null ? points[hover] : null;
  const last = points[points.length - 1];
  return (
    <div className="chart" style={{ position: "relative" }}>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label="Projected state of health over the next years"
        onMouseLeave={() => setHover(null)}
        onMouseMove={(e) => {
          const r = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
          const px = ((e.clientX - r.left) / r.width) * W;
          let best = 0;
          points.forEach((p, i) => { if (Math.abs(sx(p.years_from_now) - px) < Math.abs(sx(points[best].years_from_now) - px)) best = i; });
          setHover(best);
        }}>
        {yt.map((t) => (
          <g key={t}>
            <line x1={L} x2={W - R} y1={sy(t)} y2={sy(t)} stroke={C.grid} strokeWidth={1} />
            <text x={L - 8} y={sy(t) + 4} textAnchor="end" className="tick">{t}%</text>
          </g>
        ))}
        {points.filter((p) => Number.isInteger(p.years_from_now)).map((p) => (
          <text key={p.years_from_now} x={sx(p.years_from_now)} y={H - 14} textAnchor="middle" className="tick">
            {p.years_from_now === 0 ? "Today" : `+${p.years_from_now}y`}
          </text>
        ))}
        {warrantyMin != null && warrantyMin > lo && (
          <g>
            <line x1={L} x2={W - R} y1={sy(warrantyMin)} y2={sy(warrantyMin)} stroke={C.warn} strokeWidth={1.5} />
            <text x={L + 6} y={sy(warrantyMin) + 14} className="tick strong">Warranty SoH floor {warrantyMin}%</text>
          </g>
        )}
        {warrantyYears != null && warrantyYears > 0 && warrantyYears <= xs[xs.length - 1] && (
          <g>
            <line x1={sx(warrantyYears)} x2={sx(warrantyYears)} y1={T} y2={H - B} stroke={C.ink2} strokeWidth={1} />
            <text x={sx(warrantyYears) + 4} y={T + 10} className="tick">warranty ends</text>
          </g>
        )}
        <polygon points={band} fill={C.blue} opacity={0.12} />
        <path d={line} fill="none" stroke={C.blue} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
        <circle cx={sx(last.years_from_now)} cy={sy(last.soh_p50)} r={4} fill={C.blue} stroke="#fff" strokeWidth={2} />
        <text x={sx(last.years_from_now) - 6} y={sy(last.soh_p50) - 9} textAnchor="end" className="tick strong">{pct(last.soh_p50)}</text>
        {hp && (
          <g>
            <line x1={sx(hp.years_from_now)} x2={sx(hp.years_from_now)} y1={T} y2={H - B} stroke={C.axis} strokeWidth={1} />
            <circle cx={sx(hp.years_from_now)} cy={sy(hp.soh_p50)} r={5} fill={C.blue} stroke="#fff" strokeWidth={2} />
          </g>
        )}
      </svg>
      {hp && (
        <div className="tooltip" style={{ left: `${(sx(hp.years_from_now) / W) * 100}%` }}>
          <b>{hp.years_from_now === 0 ? "Today" : `In ${hp.years_from_now} yr`}</b>
          <span>SoH P50 <b>{pct(hp.soh_p50)}</b></span>
          <span>Range {pct(hp.soh_p10)} – {pct(hp.soh_p90)}</span>
          <span>{km(hp.odometer_km)} · age {hp.age_years.toFixed(1)} y</span>
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ Odometer history */
export function OdometerTimeline({ visits, rollback }: { visits: { date: string; odometer_km: number; description: string }[]; rollback: boolean }) {
  const [hover, setHover] = useState<number | null>(null);
  if (visits.length < 2) return <p className="muted">Fewer than two dated service visits — no odometer trend available.</p>;
  const W = 560, H = 190, L = 56, R = 16, T = 12, B = 30;
  const t = (d: string) => { const [y, m] = d.split("-").map(Number); return y + (m - 1) / 12; };
  const x0 = t(visits[0].date), x1 = t(visits[visits.length - 1].date);
  const maxKm = Math.max(...visits.map((v) => v.odometer_km)) * 1.08;
  const sx = (d: string) => L + ((t(d) - x0) / (x1 - x0 || 1)) * (W - L - R);
  const sy = (k: number) => T + (1 - k / maxKm) * (H - T - B);
  const step = maxKm > 100000 ? 50000 : maxKm > 40000 ? 20000 : 10000;
  const yt: number[] = [];
  for (let k = 0; k <= maxKm; k += step) yt.push(k);
  const years = Array.from(new Set(visits.map((v) => v.date.slice(0, 4))));
  return (
    <div className="chart" style={{ position: "relative" }}>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label="Odometer readings from service history">
        {yt.map((k) => (
          <g key={k}>
            <line x1={L} x2={W - R} y1={sy(k)} y2={sy(k)} stroke={C.grid} strokeWidth={1} />
            <text x={L - 8} y={sy(k) + 4} textAnchor="end" className="tick">{k >= 1000 ? `${k / 1000}K` : k}</text>
          </g>
        ))}
        {years.map((y) => (
          <text key={y} x={sx(`${y}-01`) < L ? L : sx(`${y}-01`)} y={H - 10} textAnchor="middle" className="tick">{y}</text>
        ))}
        <path d={visits.map((v, i) => `${i ? "L" : "M"}${sx(v.date)},${sy(v.odometer_km)}`).join(" ")} fill="none" stroke={C.blue} strokeWidth={2} />
        {visits.map((v, i) => {
          const back = i > 0 && v.odometer_km + 50 < visits[i - 1].odometer_km;
          return (
            <g key={i} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
              <circle cx={sx(v.date)} cy={sy(v.odometer_km)} r={12} fill="transparent" />
              <circle cx={sx(v.date)} cy={sy(v.odometer_km)} r={back ? 6 : 4} fill={back ? C.red : C.blue} stroke="#fff" strokeWidth={2} />
              {back && <text x={sx(v.date)} y={sy(v.odometer_km) + 20} textAnchor="middle" className="tick strong">rollback</text>}
            </g>
          );
        })}
      </svg>
      {hover != null && (
        <div className="tooltip" style={{ left: `${(sx(visits[hover].date) / W) * 100}%` }}>
          <b>{visits[hover].date}</b>
          <span>{km(visits[hover].odometer_km)}</span>
          <span>{visits[hover].description}</span>
        </div>
      )}
      <p className="chart-note">{rollback ? "⚠ Odometer decreased between visits — verify before purchase." : "✓ Odometer readings increase monotonically across service visits."}</p>
    </div>
  );
}
