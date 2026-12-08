"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import type { Portfolio as P, PortfolioItem } from "../lib/api";
import { api, inr, inrCompact, km, pct } from "../lib/api";

const DECISION: Record<string, { t: string; c: string }> = {
  proceed: { t: "Proceed", c: "ok" }, inspect: { t: "Inspect", c: "warn" }, hold: { t: "Hold", c: "critical" },
};
type SortKey = "id" | "soh_p50" | "offer_inr" | "battery_adjustment_inr";

export default function Portfolio({ onOpen }: { onOpen: (id: number) => void }) {
  const [data, setData] = useState<P | null>(null);
  const [error, setError] = useState("");
  const [q, setQ] = useState("");
  const [decision, setDecision] = useState("");
  const [hideDemo, setHideDemo] = useState(false);
  const [showDrafts, setShowDrafts] = useState(false);
  const [sort, setSort] = useState<{ k: SortKey; dir: 1 | -1 }>({ k: "id", dir: -1 });
  const [sel, setSel] = useState<number[]>([]);

  const load = useCallback(() => {
    setError("");
    api<P>("/api/portfolio?limit=200").then(setData).catch((e) => setError(e.message));
  }, []);
  useEffect(load, [load]);

  const rows = useMemo(() => {
    const items = (data?.items || []).filter((r) =>
      (!hideDemo || r.source !== "demo_sample") && (showDrafts || r.soh_p50 != null) && (!decision || r.decision === decision) &&
      (!q || `${r.label} ${r.vin} ${r.model_display} ${r.id}`.toLowerCase().includes(q.toLowerCase())));
    return [...items].sort((a, b) => ((a[sort.k] ?? -Infinity) as number) > ((b[sort.k] ?? -Infinity) as number) ? sort.dir : -sort.dir);
  }, [data, q, decision, hideDemo, showDrafts, sort]);

  const compare = (data?.items || []).filter((r) => sel.includes(r.id));
  const s = data?.summary;

  const del = async (r: PortfolioItem) => {
    if (!window.confirm(`Delete appraisal #${r.id} (${r.label || "EV appraisal"}) and its documents? This cannot be undone.`)) return;
    try {
      await api(`/api/appraisals/${r.id}`, { method: "DELETE" });
      setSel((x) => x.filter((i) => i !== r.id));
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Delete failed");
    }
  };

  const th = (k: SortKey, label: string) => (
    <th className="sortable" onClick={() => setSort((cur) => ({ k, dir: cur.k === k ? (cur.dir === 1 ? -1 : 1) : -1 }))}>
      {label}{sort.k === k ? (sort.dir === 1 ? " ▲" : " ▼") : ""}
    </th>
  );

  return (
    <div className="dash page-soft">
      <section className="dash-head">
        <div><div className="crumbs"><span>Dealer dashboard</span></div><h1>EV trade-in overview</h1>
          <p className="sub">View all your EV appraisals, battery health and estimated trade-in values in one place.</p></div>
        <div className="head-actions"><button className="btn-ghost" onClick={load}>↻ Refresh</button></div>
      </section>
      {error && <div className="alert critical">{error}</div>}

      {s && (
        <section className="tiles">
          <div className="tile"><span>Appraisals</span><b>{s.appraisals}</b><small>{s.priced} priced · {s.demo} demo</small></div>
          <div className="tile"><span>Average SoH (P50)</span><b>{pct(s.avg_soh_p50)}</b><small>across estimated vehicles</small></div>
          <div className="tile"><span>Offers outstanding</span><b>{inrCompact(s.total_offer_inr)}</b><small>vs {inrCompact(s.total_base_value_inr)} base value</small></div>
          <div className="tile"><span>Battery adjustments</span><b>{inrCompact(s.total_battery_adjustment_inr)}</b><small>reserves + condition, net</small></div>
        </section>
      )}

      {compare.length > 0 && (
        <section className="panel">
          <div className="panel-head"><div><div className="eyebrow">SIDE-BY-SIDE</div><h3>Compare {compare.length} appraisal{compare.length > 1 ? "s" : ""}</h3></div>
            <button className="btn-ghost" onClick={() => setSel([])}>Clear</button></div>
          <div className="compare">
            {compare.map((r) => (
              <div key={r.id} className="cmp">
                <small>#{r.id}{r.source === "demo_sample" ? " · DEMO" : ""}</small>
                <h4>{r.label || "EV appraisal"}</h4>
                <b className="cmp-price">{inr(r.offer_inr)}</b>
                {[
                  ["Vehicle", r.model_display || "—"], ["Odometer", km(r.odometer_km)], ["SoH P50", pct(r.soh_p50)],
                  ["SoH range", r.soh_p10 != null ? `${pct(r.soh_p10)} – ${pct(r.soh_p90)}` : "—"], ["Evidence tier", r.tier || "—"],
                  ["Peer percentile", r.peer_percentile != null ? `${r.peer_percentile}th` : "—"], ["Grade", r.grade || "—"],
                  ["Battery adjustment", inr(r.battery_adjustment_inr)], ["Decision", r.decision ? DECISION[r.decision].t : "—"],
                  ["Critical / warning flags", `${r.flags.critical} / ${r.flags.warning}`],
                ].map(([a, b]) => <div key={a} className="cmp-row"><span>{a}</span><b>{b}</b></div>)}
                <button className="btn-ghost small" onClick={() => onOpen(r.id)}>Open report →</button>
              </div>
            ))}
          </div>
        </section>
      )}

      <section className="panel">
        <div className="filters">
          <input placeholder="Search label, VIN, model or #id" value={q} onChange={(e) => setQ(e.target.value)} />
          <select value={decision} onChange={(e) => setDecision(e.target.value)} aria-label="Decision filter">
            <option value="">All decisions</option><option value="proceed">Proceed</option><option value="inspect">Inspect</option><option value="hold">Hold</option>
          </select>
          <label className="check"><input type="checkbox" checked={hideDemo} onChange={(e) => setHideDemo(e.target.checked)} />Hide demo data</label>
          <label className="check"><input type="checkbox" checked={showDrafts} onChange={(e) => setShowDrafts(e.target.checked)} />Show extraction-only drafts ({(data?.items || []).filter((r) => r.soh_p50 == null).length})</label>
          <span className="muted">Select up to 3 rows to compare</span>
        </div>
        <div className="table-wrap">
          <table className="ptable">
            <thead><tr><th></th>{th("id", "Appraisal")}<th>Vehicle</th>{th("soh_p50", "SoH (P10–P90)")}<th>Tier</th><th>Grade</th>{th("offer_inr", "Offer")}{th("battery_adjustment_inr", "Battery adj.")}<th>Flags</th><th></th></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id} className={sel.includes(r.id) ? "selected" : undefined}>
                  <td><input type="checkbox" aria-label={`Select appraisal ${r.id}`} checked={sel.includes(r.id)} disabled={!sel.includes(r.id) && sel.length >= 3}
                    onChange={(e) => setSel((x) => (e.target.checked ? [...x, r.id] : x.filter((i) => i !== r.id)))} /></td>
                  <td><button className="link" onClick={() => onOpen(r.id)}>#{r.id} · {r.label || "EV appraisal"}</button>
                    {r.source === "demo_sample" && <span className="badge demo ml">DEMO</span>}{r.verified && <span className="badge ok ml">verified</span>}</td>
                  <td>{r.model_display || "—"}<small className="cell-sub">{r.registration_year ?? "—"} · {km(r.odometer_km)}</small></td>
                  <td className="num">{r.soh_p50 != null ? <>{pct(r.soh_p50)}<small className="cell-sub">{pct(r.soh_p10)} – {pct(r.soh_p90)}</small></> : "—"}</td>
                  <td>{r.tier ? <span className={`tier tier-${r.tier} sm`}>{r.tier}</span> : "—"}</td>
                  <td>{r.grade ? <span className={`grade-pill g-${r.grade}`}>{r.grade}</span> : "—"}</td>
                  <td className="num">{inr(r.offer_inr)}</td>
                  <td className="num">{r.battery_adjustment_inr != null ? inr(-r.battery_adjustment_inr) : "—"}</td>
                  <td>{r.flags.critical > 0 && <span className="badge critical">{r.flags.critical} critical</span>}{r.flags.warning > 0 && <span className="badge warn ml">{r.flags.warning}</span>}</td>
                  <td><button className="icon-btn" aria-label={`Delete appraisal ${r.id}`} onClick={() => del(r)}>🗑</button></td>
                </tr>
              ))}
              {!rows.length && <tr><td colSpan={10} className="muted center">{data ? "No appraisals match these filters." : "Loading…"}</td></tr>}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
