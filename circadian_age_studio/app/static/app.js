/* Circadian Age Studio – React (htm, no build step) + Plotly */
const { useState, useEffect, useRef, useMemo } = React;
const html = htm.bind(React.createElement);

/* Theme-driven chart colours, read from the CSS tokens (light/dark) */
const COL = {};
let PC_COL = [];
let HEAT = [];
function readTheme() {
  const cs = getComputedStyle(document.documentElement), v = n => cs.getPropertyValue(n).trim();
  Object.assign(COL, { cur: v("--series-1"), base: v("--series-2"), pop: v("--series-3"), c4: v("--series-4"),
    muted: v("--text-muted"), text: v("--text-primary"), text2: v("--text-secondary"), grid: v("--grid"), axis: v("--axis"),
    surface: v("--surface-1"), surface2: v("--surface-2"), invalid: v("--border-strong"), band1: v("--band-1"), band2: v("--band-2"),
    good: v("--good"), crit: v("--critical") });
  PC_COL = [COL.cur, COL.base, COL.pop, COL.c4];
  const dark = cs.getPropertyValue("color-scheme").trim() === "dark";
  HEAT = dark ? [[0, "#1a1a19"], [0.08, "#104281"], [0.3, "#1c5cab"], [0.55, "#3987e5"], [0.8, "#86b6ef"], [1, "#cde2fb"]]
              : [[0, "#f3f7fd"], [0.08, "#cde2fb"], [0.3, "#86b6ef"], [0.55, "#3987e5"], [0.8, "#1c5cab"], [1, "#0d366b"]];
}

const METRICS = [
  ["mesor", "MESOR", "Intensity"], ["amplitude", "Amplitude", "Intensity"], ["acrophase", "Acrophase", "Timing"],
  ["m10", "M10", "Intensity"], ["l5", "L5", "Rest"], ["ra", "Relative amplitude", "Intensity"],
  ["is_", "Interdaily stability", "Regularity"], ["iv", "Intradaily variability", "Fragmentation"],
  ["m10_start", "M10 start time", "Timing"], ["l5_start", "L5 start time", "Timing"],
];
const CLOCK = new Set(["acrophase", "m10_start", "l5_start"]);
const UNIT = { mesor: "steps/10 min", amplitude: "steps/10 min", m10: "steps/10 min", l5: "steps/10 min" };

/* Plain-language framing of the paper's ten biomarkers */
const META = {
  mesor: { name: "Average activity", tech: "MESOR", g: "intensity", blurb: "Your rhythm-adjusted average activity level across the 24-hour day." },
  amplitude: { name: "Rhythm strength", tech: "Amplitude", g: "intensity", blurb: "How far activity swings above and below your average over the day." },
  m10: { name: "Most active 10 hours", tech: "M10", g: "intensity", blurb: "Average activity during your busiest 10 consecutive hours." },
  ra: { name: "Day–night contrast", tech: "Relative amplitude", g: "intensity", blurb: "(M10 − L5) / (M10 + L5). Closer to 1 means a sharper contrast between active and rest periods." },
  acrophase: { name: "Peak activity time", tech: "Acrophase", g: "timing", blurb: "Clock time at which your fitted 24-hour activity curve peaks." },
  m10_start: { name: "Active period begins", tech: "M10 start", g: "timing", blurb: "When your most active 10-hour stretch typically starts." },
  l5_start: { name: "Rest period begins", tech: "L5 start", g: "timing", blurb: "When your least active 5-hour stretch (usually sleep) typically starts." },
  is_: { name: "Day-to-day consistency", tech: "Interdaily stability", g: "regularity", blurb: "How closely each day follows your average daily pattern (0–1; higher is more regular)." },
  iv: { name: "Activity fragmentation", tech: "Intradaily variability", g: "regularity", blurb: "How often you switch between rest and activity within a day (0–2; higher is more fragmented)." },
  l5: { name: "Least active 5 hours", tech: "L5", g: "regularity", blurb: "Average activity during your quietest 5 consecutive hours." },
};
const GROUPS = [
  ["intensity", "Activity strength", "How much you move and how pronounced your daily rhythm is"],
  ["timing", "Timing", "When your active and rest periods happen"],
  ["regularity", "Regularity & rest", "How consistent and consolidated your days are"],
];

async function api(path, opts) {
  const r = await fetch("api/" + path, opts);
  if (!r.ok) { let t = await r.text(); try { t = JSON.parse(t).detail; } catch (e) {} throw new Error(t || r.status); }
  return r.json();
}
function useApi(path, deps) {
  const [st, set] = useState({ loading: true });
  useEffect(() => {
    let live = true; set(s => ({ ...s, loading: true }));
    api(path).then(d => live && set({ data: d }), e => live && set({ error: e.message }));
    return () => { live = false; };
  }, deps || [path]);
  return st;
}
const isNum = v => typeof v === "number" && isFinite(v);
function clock(h) { if (!isNum(h)) return "–"; h = ((h % 24) + 24) % 24; let m = Math.round(h * 60); return String(Math.floor(m / 60) % 24).padStart(2, "0") + ":" + String(m % 60).padStart(2, "0"); }
function fmt(k, v) {
  if (!isNum(v)) return "–";
  if (CLOCK.has(k)) return clock(v);
  if (k === "ra" || k === "is_" || k === "iv") return v.toFixed(k === "ra" ? 3 : 2);
  return v >= 100 ? v.toFixed(0) : v.toFixed(1);
}
function fmtDelta(k, d) {
  if (!isNum(d)) return "–";
  if (CLOCK.has(k)) { const m = Math.round(d * 60); return (m >= 0 ? "+" : "−") + Math.abs(m) + " min"; }
  const s = d >= 0 ? "+" : "−";
  return s + fmt(k, Math.abs(d));
}
const iso = d => d.toISOString().slice(0, 10);
const addDays = (s, n) => { const d = new Date(s + "T12:00:00Z"); d.setUTCDate(d.getUTCDate() + n); return iso(d); };
const niceDate = s => s ? new Date(s + "T12:00:00Z").toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" }) : "–";
const hoursAxis = { tickvals: [0, 3, 6, 9, 12, 15, 18, 21, 24], ticktext: ["00", "03", "06", "09", "12", "15", "18", "21", "24"], range: [0, 24], title: { text: "Local clock time (h)" } };

function Plot({ data, layout, height = 300, config }) {
  const ref = useRef(null);
  useEffect(() => {
    const L = Object.assign({
      height, margin: { l: 56, r: 16, t: 10, b: 44 }, paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
      font: { color: COL.text2, size: 12, family: "Inter, system-ui, sans-serif" }, showlegend: false, hovermode: "x unified",
      hoverlabel: { bgcolor: COL.surface, bordercolor: COL.invalid, font: { color: COL.text } },
    }, layout || {});
    for (const ax of ["xaxis", "yaxis", "xaxis2", "yaxis2"]) if (L[ax] !== undefined || ax === "xaxis" || ax === "yaxis")
      L[ax] = Object.assign({ gridcolor: COL.grid, zerolinecolor: COL.axis, linecolor: COL.axis, automargin: true }, L[ax] || {});
    const w = ref.current.clientWidth;
    if (w > 0) L.width = w;
    Plotly.react(ref.current, data, L, Object.assign({ displayModeBar: false }, config || {}));
  }, [data, layout, height]);
  useEffect(() => {
    const el = ref.current;
    let last = el.clientWidth;
    const ro = new ResizeObserver(() => {
      const w = el.clientWidth;
      if (el && el.data && w > 0 && Math.abs(w - last) > 2) { last = w; Plotly.relayout(el, { width: w }); }
    });
    ro.observe(el);
    return () => { ro.disconnect(); Plotly.purge(el); };
  }, []);
  return html`<div ref=${ref} class="plot" style=${{ height: height + "px" }}></div>`;
}
const Legend = ({ items }) => html`<div class="legend">${items.map(([c, l, dash]) => html`<span key=${l}><i class=${dash === "band" ? "band" : dash ? "dash" : ""} style=${{ background: c, color: c }}></i>${l}</span>`)}</div>`;
const Loading = ({ st }) => st.error ? html`<div class="banner warn">Error: ${st.error}</div>` : html`<div class="muted">Loading…</div>`;
const Pill = ({ kind, children }) => html`<span class=${"pill " + (kind || "")}>${children}</span>`;

/* ------------------------------------------------------------------ icons */
const ICONS = {
  dashboard: html`<g><rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/></g>`,
  trends: html`<g><path d="M3 17l6-6 4 4 8-8"/><path d="M15 7h6v6"/></g>`,
  compare: html`<g><path d="M7 4v16M17 4v16"/><path d="M3 8h8M13 16h8"/></g>`,
  wave: html`<path d="M2 12c2.5-6 5.5-6 8 0s5.5 6 8 0c1-2.4 2.2-3.6 4-3.6"/>`,
  book: html`<g><path d="M4 5.5A2.5 2.5 0 016.5 3H20v15H6.5A2.5 2.5 0 004 20.5z"/><path d="M4 20.5V5.5"/></g>`,
  data: html`<g><ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5"/><path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/></g>`,
  settings: html`<g><path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1"/><circle cx="15" cy="6" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="18" r="2"/></g>`,
  refresh: html`<g><path d="M20 11a8 8 0 10-2.3 5.7"/><path d="M20 4v7h-7"/></g>`,
  info: html`<g><circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/></g>`,
  menu: html`<path d="M4 7h16M4 12h16M4 17h16"/>`,
  close: html`<path d="M6 6l12 12M18 6L6 18"/>`,
  sun: html`<g><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></g>`,
  moon: html`<path d="M20 14.5A8 8 0 119.5 4a6.5 6.5 0 0010.5 10.5z"/>`,
  auto: html`<g><circle cx="12" cy="12" r="9"/><path d="M12 3v18" /><path d="M12 3a9 9 0 010 18z" fill="currentColor"/></g>`,
  link: html`<g><path d="M14 4h6v6"/><path d="M20 4l-9 9"/><path d="M18 14v5a1 1 0 01-1 1H5a1 1 0 01-1-1V7a1 1 0 011-1h5"/></g>`,
  download: html`<g><path d="M12 4v11M7 10l5 5 5-5"/><path d="M5 20h14"/></g>`,
  shield: html`<g><path d="M12 3l8 3v6c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V6z"/></g>`,
};
const Icon = ({ n }) => html`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[n]}</svg>`;
const Logo = ({ size = 18 }) => html`<svg width=${size} height=${size} viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><path d="M2 12c2.5-6 5.5-6 8 0s5.5 6 8 0c1-2.4 2.2-3.6 4-3.6"/></svg>`;

/* ------------------------------------------------------------------ Connect (onboarding) */
function Connect({ conn, onImport }) {
  const c = conn || {}, p = c.pipeline || {}, prog = p.progress;
  const connected = c.connected, importing = p.running, imported = c.has_results;
  const s1 = connected ? "done" : "active", s2 = imported ? "done" : connected ? "active" : "", s3 = imported ? "active" : "";
  return html`<div class="connect">
    <div class="hero"><div class="logo"><${Logo} size=${28} /></div>
      <h1>See your circadian rhythm</h1>
      <p>Connect Google Health and get the ten rest-activity rhythm biomarkers from Shim & Onnela's 2026 <i>Nature Communications</i> study, calculated from your own Fitbit data.</p></div>
    <div class="steps">
      <div class=${"step " + s1}><div class="n">${connected ? "✓" : 1}</div>
        <div><b>Connect Google Health</b><div class="d">${connected
          ? html`Connected · read-only access${c.integration?.read_only ? "" : html` <span class="tag-diff">(write scopes present)</span>`}`
          : "Add Home Assistant's Google Health integration and sign in with the Google account your Fitbit uses. Only read access is requested."}</div></div>
        ${!connected && html`<a class="btn primary" href=${c.add_integration_path || "/config/integrations/dashboard/add?domain=google_health"} target="_top"><${Icon} n="link" />Connect</a>`}
      </div>
      <div class=${"step " + s2}><div class="n">${imported ? "✓" : 2}</div>
        <div><b>Import your history</b><div class="d">${importing
          ? html`<div style=${{ display: "flex", gap: "10px", alignItems: "center", marginTop: "4px" }}><span>${p.message || "Importing…"}</span>${prog && html`<div class="bar"><i style=${{ width: (100 * prog.done / Math.max(1, prog.total)) + "%" }}></i></div><span class="small">${prog.done}/${prog.total} days</span>`}</div>`
          : imported ? `${c.data?.valid_days || 0} valid days imported${c.history_start ? " since " + niceDate(c.history_start) : ""}${c.device ? " from " + c.device : ""}`
          : "Minute-by-minute steps and wear time are downloaded once, then updated daily. The first import can take 30–60 minutes for two years of data."}</div>
          ${connected && p.last_error && !importing && html`<div class="small tag-diff" style=${{ marginTop: "4px" }}>${p.last_error}</div>`}</div>
        ${connected && !imported && !importing && html`<button class="btn primary" onClick=${onImport}>Start import</button>`}
      </div>
      <div class=${"step " + s3}><div class="n">3</div>
        <div><b>See your metrics</b><div class="d">Rhythm strength, timing and regularity, with uncertainty, trends over time and what the study found.</div></div>
      </div>
    </div>
    <div class="trust">
      <div><b>Stays in Home Assistant</b>Your data is stored only in this add-on and never sent to other services.</div>
      <div><b>Read-only</b>Reuses the integration's sign-in. Nothing is ever written to your Google account.</div>
      <div><b>Not a diagnosis</b>No biological age or personal risk is calculated. These are research measures.</div>
    </div>
  </div>`;
}

/* ------------------------------------------------------------------ Dashboard */
function trendText(k, tr) {
  if (!tr || !isNum(tr.slope_per_year)) return null;
  const clockM = CLOCK.has(k);
  const f = x => clockM ? `${x >= 0 ? "+" : "−"}${Math.abs(x * 60).toFixed(0)} min` : `${x >= 0 ? "+" : "−"}${Math.abs(x) < 1 ? Math.abs(x).toFixed(3) : Math.abs(x).toPrecision(2)}`;
  const clear = (tr.lo > 0 && tr.hi > 0) || (tr.lo < 0 && tr.hi < 0);
  return { text: f(tr.slope_per_year) + " / yr", clear, ci: `${f(tr.lo)} to ${f(tr.hi)}`, arrow: tr.slope_per_year >= 0 ? "↑" : "↓" };
}
function circMean(vals) { let sx = 0, sy = 0; vals.forEach(v => { const a = v / 24 * 2 * Math.PI; sx += Math.cos(a); sy += Math.sin(a); }); return ((Math.atan2(sy, sx) / (2 * Math.PI) * 24) + 24) % 24; }
function unwrapTo(v, c) { let d = ((v - c) % 24 + 24) % 24; if (d > 12) d -= 24; return c + d; }
function Spark({ k, monthly }) {
  const m = monthly.filter(x => x.ok && x.values && isNum(x.values[k])).slice(-12);
  if (m.length < 2) return html`<div class="spark"></div>`;
  let ys = m.map(x => x.values[k]);
  if (CLOCK.has(k)) { const c = circMean(ys); ys = ys.map(y => unwrapTo(y, c)); }
  const lo = Math.min(...ys), hi = Math.max(...ys), W = 240, H = 34, pad = 4;
  const X = i => pad + i * (W - 2 * pad) / (m.length - 1), Y = y => hi === lo ? H / 2 : H - pad - (y - lo) / (hi - lo) * (H - 2 * pad);
  const d = ys.map((y, i) => (i ? "L" : "M") + X(i).toFixed(1) + " " + Y(y).toFixed(1)).join(" ");
  return html`<svg class="spark" viewBox=${`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img" aria-label=${"Monthly values, last " + m.length + " months"}>
    <title>${m.map(x => x.month + ": " + fmt(k, x.values[k])).join("\n")}</title>
    <path d=${d} vector-effect="non-scaling-stroke" /></svg>`;
}
function MetricCard({ k, w, monthly, trend, onOpen }) {
  const M = META[k], ok = w && w.status === "ok", v = ok ? w.values[k] : null, ci = ok && w.ci ? w.ci[k] : null;
  const tt = trendText(k, trend?.[k]);
  return html`<button class="mcard" onClick=${() => onOpen(k)} aria-label=${"Details for " + M.name}>
    <div class="top"><div><div class="name">${M.name}</div><div class="tech">${M.tech}</div></div></div>
    ${isNum(v) ? html`<div class="val">${fmt(k, v)}<span class="unit">${UNIT[k] || ""}</span></div>
      <div class="ci">${ci && isNum(ci[0]) ? `95% CI ${fmt(k, ci[0])} – ${fmt(k, ci[1])}` : "CI not available"}</div>`
      : html`<div class="na">${ok ? "Not estimable for this period" : "Not enough data"}</div>`}
    <${Spark} k=${k} monthly=${monthly} />
    <div class="foot">${tt ? html`<span title=${"Theil–Sen trend over all months, 95% CI " + tt.ci}>${tt.arrow} ${tt.text}</span><span class="muted">${tt.clear ? "clear trend" : "uncertain trend"}</span>` : html`<span class="muted">No trend yet</span>`}</div>
  </button>`;
}
function Dashboard({ conn, onRefresh }) {
  const [win, setWin] = useState(() => { try { return Number(localStorage.getItem("cas.win")) || 30; } catch (e) { return 30; } });
  useEffect(() => { try { localStorage.setItem("cas.win", String(win)); } catch (e) {} }, [win]);
  const R = useApi("research");
  const rh = useApi(`rhythms?window=${win}`, [win]);
  const [open, setOpen] = useState(null);
  if (!R.data) return html`<${Loading} st=${R} />`;
  const wins = R.data.windows?.windows || {}, w = wins[String(win)], monthly = R.data.monthly || [], trend = R.data.trend || {};
  const daily = rh.data?.daily || [];
  const inWin = w ? daily.filter(d => d.date >= w.start && d.date <= w.end && d.valid) : [];
  const avgSteps = inWin.length ? inWin.reduce((a, d) => a + d.steps, 0) / inWin.length : null;
  const avgWear = inWin.length ? inWin.reduce((a, d) => a + (d.wear_h || 0), 0) / inWin.length : null;
  const running = conn?.pipeline?.running;
  const avail = Object.keys(wins).map(Number).sort((a, b) => a - b);
  return html`<div>
    <div class="phead"><div><h1>Your circadian rhythm</h1>
        <p>${w ? html`${niceDate(w.start)} – ${niceDate(w.end)} · ${w.n_valid_days} of ${w.length} days usable` : "No results yet"}</p></div>
      <div class="actions"><div class="seg" role="tablist">${avail.map(n => html`<button key=${n} class=${win === n ? "on" : ""} onClick=${() => setWin(n)}>${n === 365 ? "1 year" : n + " days"}</button>`)}</div>
        <button class="btn" disabled=${running} onClick=${onRefresh} title="Fetch the latest data from Google Health"><${Icon} n="refresh" />${running ? "Updating…" : "Refresh"}</button></div></div>
    ${w && w.status !== "ok" && html`<div class="banner warn">Not enough valid days in this period (${w.reason}). Metrics are withheld rather than estimated from too little data.</div>`}
    <div class="kpis">
      <div class="kpi"><div class="k">Usable days</div><div class="v">${w ? w.n_valid_days : "–"}<span class="muted" style=${{ fontSize: "15px", fontWeight: 500 }}> / ${w ? w.length : "–"}</span></div><div class="s">≥ 10 h worn and ≥ 100 steps</div></div>
      <div class="kpi"><div class="k">Average daily steps</div><div class="v">${isNum(avgSteps) ? Math.round(avgSteps).toLocaleString() : "–"}</div><div class="s">on usable days</div></div>
      <div class="kpi"><div class="k">Average wear time</div><div class="v">${isNum(avgWear) ? avgWear.toFixed(1) + " h" : "–"}</div><div class="s">per usable day</div></div>
      <div class="kpi"><div class="k">Data through</div><div class="v date">${niceDate(R.data.windows?.end)}</div><div class="s">${conn?.device ? conn.device + " · " : ""}updated daily</div></div>
    </div>
    ${GROUPS.map(([g, title, sub]) => html`<div class="group" key=${g}>
      <div class="group-h"><h2>${title}</h2><span>${sub}</span></div>
      <div class="mgrid">${Object.keys(META).filter(k => META[k].g === g).map(k => html`<${MetricCard} key=${k} k=${k} w=${w} monthly=${monthly} trend=${trend} onOpen=${setOpen} />`)}</div>
    </div>`)}
    <div class="card" style=${{ marginTop: "26px" }}><h2>Your average day</h2>
      <div class="note">Mean steps per 10 minutes over the usable days of this period, with the fitted 24-hour cosine and your most active 10 h and least active 5 h windows.</div>
      ${rh.data && rh.data.window ? html`<div><${Legend} items=${[[COL.cur, "Average activity"], [COL.c4, "24-hour cosine fit", true], [COL.band1, "Most active 10 h", "band"], [COL.band2, "Least active 5 h", "band"]]} />
        <${CosinorPlot} d=${rh.data} /></div>` : html`<${Loading} st=${rh} />`}
    </div>
    <div class="disclaimer mt"><${Icon} n="info" /><div>These are research measures of your activity rhythm, not a biological age or a health risk. The study's findings are population-level associations and don't predict what a change would do for you individually. Intensity values are steps per 10 minutes on an average day, so they can't be compared numerically with the paper's tables.</div></div>
    ${open && html`<${MetricDrawer} k=${open} wins=${wins} win=${win} monthly=${monthly} rolling=${rh.data?.rolling || []} trend=${trend} refd=${R.data.reference} onClose=${() => setOpen(null)} />`}
  </div>`;
}
function MetricDrawer({ k, wins, win, monthly, rolling, trend, refd: R, onClose }) {
  const M = META[k], P = R.metrics[k], w = wins[String(win)], ok = w && w.status === "ok";
  const v = ok ? w.values[k] : null, ci = ok && w.ci ? w.ci[k] : null, tt = trendText(k, trend[k]);
  useEffect(() => { const f = e => e.key === "Escape" && onClose(); window.addEventListener("keydown", f); return () => window.removeEventListener("keydown", f); }, []);
  const or = x => x ? `${x[0].toFixed(2)} (95% CI ${x[1].toFixed(2)}–${x[2].toFixed(2)})` : "–";
  return html`<div><div class="scrim" onClick=${onClose}></div>
    <aside class="drawer" role="dialog" aria-label=${M.name}>
      <div class="dh"><div><div class="muted small">${M.tech}</div><h2>${M.name}</h2></div>
        <button class="iconbtn" onClick=${onClose} aria-label="Close"><${Icon} n="close" /></button></div>
      <div class="bigval">${fmt(k, v)}<span class="unit muted" style=${{ fontSize: "15px", fontWeight: 500, marginLeft: "6px" }}>${UNIT[k] || ""}</span></div>
      <div class="muted small">${ok ? `Last ${win === 365 ? "year" : win + " days"}${ci && isNum(ci[0]) ? ` · 95% CI ${fmt(k, ci[0])} – ${fmt(k, ci[1])}` : ""}` : "Not enough data for this period"}</div>
      <section><h3>Across periods</h3>
        <table><thead><tr><th>Period</th><th class="num">Value</th><th class="num">95% CI</th><th class="num">Usable days</th></tr></thead><tbody>
          ${Object.entries(wins).map(([L, x]) => html`<tr key=${L}><td>${L === "365" ? "1 year" : L + " days"}</td>
            <td class="num">${x.status === "ok" ? fmt(k, x.values[k]) : html`<span class="muted">–</span>`}</td>
            <td class="num muted">${x.status === "ok" && x.ci && x.ci[k] && isNum(x.ci[k][0]) ? fmt(k, x.ci[k][0]) + " – " + fmt(k, x.ci[k][1]) : "–"}</td>
            <td class="num">${x.n_valid_days}</td></tr>`)}</tbody></table></section>
      <section><h3>Over time</h3>
        <div class="muted small" style=${{ marginBottom: "4px" }}>${tt ? `Trend ${tt.text} (95% CI ${tt.ci})${tt.clear ? "" : ", not distinguishable from no change"}` : "Not enough months for a trend"}</div>
        <${Legend} items=${[[COL.cur, "Calendar month (± 95% CI)"], [COL.c4, "Rolling 30 days"]]} />
        <${TrendPlot} k=${k} monthly=${monthly} rolling=${rolling} height=${230} /></section>
      <section><h3>What it measures</h3><p>${M.blurb}</p><p class="small muted">${P.definition} ${P.calculation}</p></section>
      <section><h3>What the study found <${Pill} kind="pop">population</${Pill}></h3>
        <p>${P.direction}</p>
        <dl class="kv small"><dt>Longitudinal model (Table 3)</dt><dd>OR ${or(P.t3)}</dd><dt>Baseline (Table 2)</dt><dd>OR ${or(P.t2_base)}</dd></dl>
        <p class="small muted" style=${{ marginTop: "8px" }}>Odds ratios of being a fast biological ager per one-quartile increase, among 2,222 adults. Observational associations, not causal effects, and not a personal risk.</p></section>
    </aside></div>`;
}

/* ------------------------------------------------------------------ Overview */
function Overview({ status }) {
  const last = status?.windows_end;
  const defW = status?.settings?.default_window || 30;
  const [range, setRange] = useState(null);
  useEffect(() => { if (last && !range) setRange({ start: addDays(last, -(defW - 1)), end: last }); }, [last]);
  const st = useApi(range ? `overview?start=${range.start}&end=${range.end}` : "status", [range && range.start, range && range.end]);
  if (!last) return html`<div class="card"><h2>No valid data yet</h2><div class="note">The first data import is running. Progress is shown at the top.</div></div>`;
  const d = st.data && st.data.window ? st.data : null;
  const quick = n => setRange({ start: addDays(last, -(n - 1)), end: last });
  return html`<div>
    <div class="disclaimer">Research tool for digital phenotyping, <b>not</b> a biological-age calculator. Your values are individual
      measurements. The paper's results are population-level associations and are not your personal risk.</div>
    <div class="toolbar">
      <div class="seg">${[7, 30, 90, 365].map(n => html`<button key=${n} class=${range && range.end === last && range.start === addDays(last, -(n - 1)) ? "on" : ""} onClick=${() => quick(n)}>${n} d</button>`)}</div>
      <label>From</label><input type="date" value=${range?.start || ""} onChange=${e => setRange({ ...range, start: e.target.value })} />
      <label>to</label><input type="date" value=${range?.end || ""} max=${last} onChange=${e => setRange({ ...range, end: e.target.value })} />
      ${d && html`<span class="muted small">${d.availability.valid} valid of ${d.availability.days} days · ${d.window.method}</span>`}
    </div>
    ${!d ? html`<${Loading} st=${st} />` : html`<${OverviewBody} d=${d} />`}
  </div>`;
}
function OverviewBody({ d }) {
  const w = d.window, base = d.baseline;
  const ok = w.status === "ok";
  return html`<div>
    ${!ok && html`<div class="banner warn">Not enough valid data in this range: ${w.reason}. No estimate is shown rather than a misleading one.</div>`}
    <div class="cards">${METRICS.map(([k, label, dom]) => {
      const v = ok ? w.values[k] : null, ci = ok && w.ci ? w.ci[k] : null, dl = d.deltas[k];
      return html`<div class="metric" key=${k}>
        <div class="lbl"><span>${label}</span><span class="dom">${dom}</span></div>
        ${isNum(v) ? html`<div class="val">${fmt(k, v)}<span class="unit">${UNIT[k] || ""}</span></div>
          <div class="ci">${ci && isNum(ci[0]) ? `95 % CI ${fmt(k, ci[0])} – ${fmt(k, ci[1])}` : "CI not available"}</div>`
          : html`<div class="na">${ok ? (w.metric_status?.[k] || "not estimable") : "insufficient data"}</div>`}
        <div class="delta">${base && base.status === "ok" ? html`Baseline ${fmt(k, base.values[k])}${dl ? html` · <b>${fmtDelta(k, dl.delta)}</b>${isNum(dl.pct) ? ` (${dl.pct >= 0 ? "+" : ""}${dl.pct.toFixed(0)} %)` : ""}${isNum(dl.z) ? html` <span class="muted">· ${dl.z.toFixed(1)} SD of baseline months</span>` : ""}` : ""}` : html`<span class="muted">baseline not estimable</span>`}</div>
      </div>`;
    })}</div>
    <div class="grid g2">
      <div class="card"><h2>Average 24-hour activity profile</h2>
        <div class="note">Mean steps per 10-min epoch over the valid days (unobserved epochs excluded, not counted as zero).</div>
        <${Legend} items=${[[COL.cur, `Selected range (${d.profile?.n_days || 0} days)`], [COL.base, `Baseline ${d.baseline_range.start} – ${d.baseline_range.end}`], [COL.pop, "Population mean, Shim & Onnela Fig. 2 (context only)", true]]} />
        <${Plot} height=${300} data=${[
          d.baseline_profile && { x: d.baseline_profile.t, y: d.baseline_profile.mean, name: "Baseline", line: { color: COL.base, width: 2 }, type: "scatter" },
          d.profile && { x: d.profile.t, y: d.profile.mean, name: "Selected", line: { color: COL.cur, width: 2 }, type: "scatter" },
          { x: d.population_profile.t, y: d.population_profile.steps_per_10min, name: "Population (paper)", line: { color: COL.pop, width: 2, dash: "dot" }, type: "scatter" },
        ].filter(Boolean)} layout=${{ xaxis: hoursAxis, yaxis: { title: { text: "Steps / 10 min" }, rangemode: "tozero" } }} />
      </div>
      <div class="card"><h2>Current vs historical rhythm</h2>
        <div class="note">Difference between the selected range and your baseline profile, by time of day.</div>
        ${d.profile && d.baseline_profile ? html`<${Plot} height=${300} data=${[{
          x: d.profile.t, y: d.profile.mean.map((v, i) => isNum(v) && isNum(d.baseline_profile.mean[i]) ? v - d.baseline_profile.mean[i] : null),
          type: "bar", marker: { color: d.profile.mean.map((v, i) => (v - d.baseline_profile.mean[i]) >= 0 ? COL.cur : COL.base) }, name: "Selected − baseline",
          hovertemplate: "%{y:.1f} steps/10 min<extra></extra>" }]} layout=${{ xaxis: hoursAxis, yaxis: { title: { text: "Δ steps / 10 min" } }, bargap: 0.1 }} />
          <${Legend} items=${[[COL.cur, "More active than baseline"], [COL.base, "Less active than baseline"]]} />` : html`<div class="muted">Baseline profile unavailable.</div>`}
      </div>
    </div>
    <div class="grid g3" style=${{ marginTop: "14px" }}>
      <div class="card"><h2>Data availability</h2>
        <dl class="kv">
          <dt>Days in range</dt><dd>${d.availability.days}</dd>
          <dt>Days with data</dt><dd>${d.availability.with_data}</dd>
          <dt>Valid days</dt><dd>${d.availability.valid} (${(100 * d.availability.valid / d.availability.days).toFixed(0)} %)</dd>
          <dt>Estimation</dt><dd>${w.method}; ${w.n_valid_blocks}/${w.n_blocks} block(s) usable</dd>
          <dt>Cosinor R²</dt><dd>${ok && isNum(w.values.cosinor_r2) ? w.values.cosinor_r2.toFixed(2) : "–"}</dd>
        </dl>
      </div>
      <div class="card"><h2>Baseline</h2>
        <dl class="kv"><dt>Period</dt><dd>${d.baseline_range.start} – ${d.baseline_range.end}</dd>
          <dt>Status</dt><dd>${base?.status === "ok" ? html`<${Pill} kind="ok">${base.n_valid_days} valid days</${Pill}>` : html`<${Pill} kind="bad">${base?.reason || "none"}</${Pill}>`}</dd></dl>
        <div class="note" style=${{ marginTop: "8px" }}>Change it in Settings. "SD of baseline months" compares the change with how much your 30-day estimates varied during the baseline period.</div>
      </div>
      <div class="card"><h2>How to read this</h2>
        <ul class="tight"><li>CIs come from a day-level bootstrap and show sampling uncertainty only.</li>
          <li>Intensity metrics are per-day steps per 10-min epoch, so they are not on the paper's (unstated) scale.</li>
          <li>Nothing here is a biological age or a risk estimate.</li></ul>
      </div>
    </div>
  </div>`;
}

/* ------------------------------------------------------------------ Rhythms */
function Rhythms({ status }) {
  const [win, setWin] = useState(30);
  const st = useApi(`rhythms?window=${win}`, [win]);
  const d = st.data;
  const heat = useApi(d && d.start ? `heatmap?start=${d.start}&end=${d.end}` : "status", [d && d.start, d && d.end]);
  const avail = status?.summary?.valid_days || 0;
  return html`<div>
    <div class="toolbar"><label>Analysis window</label>
      <div class="seg">${[7, 30, 90, 365].map(n => html`<button key=${n} class=${win === n ? "on" : ""} disabled=${avail < Math.min(n * 0.7, n - 2)} title=${avail < n * 0.7 ? "not enough valid days" : ""} onClick=${() => setWin(n)}>${n} days</button>`)}</div>
      ${d && d.end && html`<span class="muted small">${d.start} – ${d.end} · ${d.window.n_valid_days} valid days · ${d.window.method}${d.window.status !== "ok" ? " · " + d.window.reason : ""}</span>`}
    </div>
    ${!d ? html`<${Loading} st=${st} />` : html`<div>
      <div class="grid g2">
        <div class="card"><h2>Fitted cosinor & M10 / L5</h2>
          <div class="note">Mean 10-min profile of the window with the fixed-24 h cosine fitted to all valid epochs. Shaded: M10 and L5 windows.</div>
          <${Legend} items=${[[COL.cur, "Mean profile"], [COL.c4, "Cosinor fit", true], [COL.band1, "M10 window", "band"], [COL.band2, "L5 window", "band"]]} />
          <${CosinorPlot} d=${d} />
          ${d.cosinor && html`<div class="small muted">MESOR ${d.cosinor.mesor.toFixed(1)} · amplitude ${d.cosinor.amplitude.toFixed(1)} · acrophase ${clock(d.cosinor.acrophase)} · R² ${d.cosinor.r2.toFixed(2)}</div>`}
        </div>
        <div class="card"><h2>Activity heatmap</h2>
          <div class="note">Each row is a day and each column a 10-min epoch. Blank cells are unobserved (non-wear), not zero. Rows marked ✕ are invalid days.</div>
          ${heat.data && heat.data.dates ? html`<${Heatmap} h=${heat.data} />` : html`<${Loading} st=${heat} />`}
        </div>
      </div>
      <div class="card" style=${{ marginTop: "14px" }}><h2>Daily activity time series</h2>
        <div class="note">Total steps per local day. Grey bars are days that fail the paper's valid-day rule (≥ 10 h wear, ≥ 100 steps).</div>
        <${DailyPlot} daily=${d.daily} start=${d.start} end=${d.end} />
      </div>
      <div class="section-title">Longitudinal trends of every biomarker</div>
      <div class="note muted small" style=${{ marginTop: "-6px", marginBottom: "10px" }}>Points: calendar-month estimates with 95 % bootstrap CI (the paper's aggregation unit). Line: rolling 30-day estimate, stepped weekly. Slope: Theil–Sen over complete months. Months with too few valid days are omitted.</div>
      <${Legend} items=${[[COL.cur, "Calendar month (± 95 % CI)"], [COL.c4, "Rolling 30 days"]]} />
      <div class="grid g3">${METRICS.map(([k, label]) => html`<${TrendCard} key=${k} k=${k} label=${label} d=${d} />`)}</div>
    </div>`}
  </div>`;
}
function CosinorPlot({ d }) {
  const p = d.profile, w = d.window, shapes = [];
  if (w.status === "ok") {
    const band = (s, len, color) => { const e = s + len; const parts = e <= 24 ? [[s, e]] : [[s, 24], [0, e - 24]];
      parts.forEach(([a, b]) => shapes.push({ type: "rect", xref: "x", yref: "paper", x0: a, x1: b, y0: 0, y1: 1, fillcolor: color, opacity: 1, layer: "below", line: { width: 0 } })); };
    if (isNum(w.values.m10_start)) band(w.values.m10_start, 10, COL.band1);
    if (isNum(w.values.l5_start)) band(w.values.l5_start, 5, COL.band2);
  }
  const data = [];
  if (p) data.push({ x: p.t, y: p.mean, type: "scatter", mode: "lines", line: { color: COL.cur, width: 2 }, name: "Mean profile", hovertemplate: "%{y:.1f}<extra>mean</extra>" });
  if (d.cosinor) data.push({ x: d.cosinor.t, y: d.cosinor.y, type: "scatter", mode: "lines", line: { color: COL.c4, width: 2, dash: "dash" }, name: "Cosinor", hovertemplate: "%{y:.1f}<extra>cosinor</extra>" });
  if (d.cosinor) data.push({ x: [d.cosinor.acrophase], y: [d.cosinor.mesor + d.cosinor.amplitude], mode: "markers", marker: { color: COL.c4, size: 9, line: { color: COL.surface, width: 2 } }, name: "Acrophase", hovertemplate: "acrophase %{x:.2f} h<extra></extra>" });
  return html`<${Plot} height=${310} data=${data} layout=${{ shapes, xaxis: hoursAxis, yaxis: { title: { text: "Steps / 10 min" }, rangemode: "tozero" } }} />`;
}
function Heatmap({ h }) {
  const n = h.dates.length;
  const height = Math.max(240, Math.min(900, n * 4 + 80));
  return html`<${Plot} height=${height} data=${[{
    type: "heatmap", z: h.z, x: h.t.map(t => t + 5 / 60), y: h.dates.map((d, i) => h.valid[i] ? d : d + " ✕"), colorscale: HEAT, zmin: 0,
    zmax: Math.max(50, quantile(h.z.flat().filter(isNum), 0.98)), hoverongaps: false,
    colorbar: { title: { text: "steps/10 min", side: "right" }, thickness: 10, outlinewidth: 0, tickfont: { color: COL.text2 } },
    hovertemplate: "%{y}<br>%{x:.2f} h: %{z:.0f} steps<extra></extra>" }]}
    layout=${{ hovermode: "closest", xaxis: hoursAxis, yaxis: { autorange: "reversed", type: "category", showgrid: false, tickfont: { size: 10 }, nticks: 20 }, margin: { l: 90, r: 10, t: 6, b: 44 } }} />`;
}
function quantile(a, q) { if (!a.length) return 0; const s = a.slice().sort((x, y) => x - y); return s[Math.floor(q * (s.length - 1))]; }
function DailyPlot({ daily, start, end }) {
  const rows = daily.filter(r => r.date >= addDays(start, -60) && r.date <= end);
  return html`<${Plot} height=${240} data=${[{
    type: "bar", x: rows.map(r => r.date), y: rows.map(r => r.steps), marker: { color: rows.map(r => r.valid ? COL.cur : COL.invalid) },
    customdata: rows.map(r => [r.wear_h ? r.wear_h.toFixed(1) : "?", r.valid ? "valid" : r.reason]),
    hovertemplate: "%{x}<br>%{y:,.0f} steps<br>wear %{customdata[0]} h · %{customdata[1]}<extra></extra>" }]}
    layout=${{ bargap: 0.15, hovermode: "closest", yaxis: { title: { text: "Steps / day" } }, xaxis: { type: "date" },
      shapes: [{ type: "rect", xref: "x", yref: "paper", x0: start, x1: addDays(end, 1), y0: 0, y1: 1, fillcolor: COL.band1, opacity: 1, line: { width: 0 } }] }} />`;
}
function TrendPlot({ k, monthly, rolling, height = 200 }) {
  const mon = (monthly || []).filter(m => m.ok && m.values && isNum(m.values[k]));
  const rol = (rolling || []).filter(r => r.ok && r.values && isNum(r.values[k]));
  if (!mon.length && !rol.length) return html`<div class="muted">No estimable months yet.</div>`;
  const mid = m => addDays(m.start, Math.round((new Date(m.end) - new Date(m.start)) / 864e5 / 2));
  const isClock = CLOCK.has(k);
  // clock metrics: unwrap around the circular mean so 23:50 -> 00:10 is a 20-min step, not a 23-h jump
  const c = isClock ? circMean(mon.map(m => m.values[k]).concat(rol.map(r => r.values[k]))) : 0;
  const yv = v => isClock ? unwrapTo(v, c) : v;
  const err = mon.map(m => m.ci && m.ci[k] && isNum(m.ci[k][0]) ? m.ci[k] : null);
  const data = [
    { x: rol.map(r => r.end), y: rol.map(r => yv(r.values[k])), type: "scatter", mode: "lines", line: { color: COL.c4, width: 2 }, name: "Rolling 30 d",
      customdata: rol.map(r => isClock ? clock(r.values[k]) : fmt(k, r.values[k])), hovertemplate: "%{x}: %{customdata}<extra>rolling 30 d</extra>" },
    { x: mon.map(mid), y: mon.map(m => yv(m.values[k])), type: "scatter", mode: "markers", marker: { color: COL.cur, size: 8, line: { color: COL.surface, width: 2 } },
      error_y: { type: "data", symmetric: false,
        array: mon.map((m, i) => err[i] ? (isClock ? Math.max(0, unwrapTo(err[i][1], yv(m.values[k])) - yv(m.values[k])) : err[i][1] - m.values[k]) : 0),
        arrayminus: mon.map((m, i) => err[i] ? (isClock ? Math.max(0, yv(m.values[k]) - unwrapTo(err[i][0], yv(m.values[k]))) : m.values[k] - err[i][0]) : 0),
        color: COL.cur, thickness: 1.5, width: 0 },
      name: "Month", customdata: mon.map(m => [m.month, m.n_valid, fmt(k, m.values[k])]), hovertemplate: "%{customdata[0]} (%{customdata[1]} valid days): %{customdata[2]}<extra></extra>" },
  ];
  let yaxis = { title: { text: UNIT[k] || "" } };
  if (isClock) {
    const ys = data.flatMap(t => t.y);
    const lo = Math.floor(Math.min(...ys)), hi = Math.ceil(Math.max(...ys));
    const step = hi - lo > 8 ? 3 : hi - lo > 4 ? 2 : 1, tv = [];
    for (let t = Math.floor(lo / step) * step; t <= hi; t += step) tv.push(t);
    yaxis = { title: { text: "clock time" }, tickvals: tv, ticktext: tv.map(t => String(((t % 24) + 24) % 24).padStart(2, "0") + ":00") };
  }
  return html`<${Plot} height=${height} data=${data} layout=${{ hovermode: "closest", margin: { l: 50, r: 10, t: 6, b: 30 }, yaxis, xaxis: { type: "date" } }} />`;
}
function TrendCard({ k, label, d }) {
  const tt = trendText(k, d.trend?.[k]);
  return html`<div class="card"><h2>${META[k] ? META[k].name : label}</h2>
    <div class="note">${META[k] ? META[k].tech + " · " : ""}${tt ? `trend ${tt.text} (95% CI ${tt.ci}; ${d.trend[k].n_months} months)` : (d.trend?.[k]?.reason || "trend not estimable")}</div>
    <${TrendPlot} k=${k} monthly=${d.monthly} rolling=${d.rolling} />
  </div>`;
}

/* ------------------------------------------------------------------ FPCA */
function Fpca() {
  const st = useApi("fpca");
  const f = st.data;
  const [day, setDay] = useState(null);
  useEffect(() => { if (f && f.last && !day) setDay(f.last); }, [f]);
  const rec = useApi(day ? `fpca/day?date=${day}` : "status", [day]);
  if (!f) return html`<${Loading} st=${st} />`;
  if (f.status !== "ok") return html`<div class="card"><h2>Functional PCA not available</h2><div class="note">${f.reason || f.status}</div></div>`;
  const t = f.grid_hours, K = f.components.length;
  return html`<div>
    <div class="disclaimer"><b>Personally derived components.</b> ${f.population_note}</div>
    <div class="grid g2">
      <div class="card"><h2>Explained variance</h2>
        <div class="note">${f.n_days} days (of ${f.n_valid_days} valid) with ≥ 90 % of 5-min epochs observed, ${f.first} – ${f.last}. Fourier basis with ${f.n_basis} terms (paper: nine-term Fourier basis).</div>
        <${Legend} items=${[[COL.cur, "Each component"], [COL.c4, "Cumulative"]]} />
        <${Plot} height=${250} data=${[
          { type: "bar", x: f.explained_all.map((_, i) => "PC" + (i + 1)), y: f.explained_all.map(v => 100 * v), marker: { color: COL.cur }, name: "Component", hovertemplate: "%{x}: %{y:.1f} %<extra></extra>" },
          { type: "scatter", mode: "lines+markers", x: f.cumulative.map((_, i) => "PC" + (i + 1)), y: f.cumulative.map(v => 100 * v), line: { color: COL.c4, width: 2 }, marker: { size: 8 }, name: "Cumulative", hovertemplate: "cumulative %{y:.1f} %<extra></extra>" }]}
          layout=${{ hovermode: "closest", yaxis: { title: { text: "% of variance" }, range: [0, 100] } }} />
        <div class="small muted">Paper (population, participant-years): fPC1 51 %, fPC2 18 %, fPC3 13 %, fPC4 6 % (88 %). Day-to-day variation within one person is a different quantity, so the percentages are not expected to match.</div>
      </div>
      <div class="card"><h2>Mean activity function & eigenfunctions</h2>
        <div class="note">Mean smoothed day (steps per 5 min, left) and the first ${K} personal eigenfunctions (right).</div>
        <${Legend} items=${[[COL.text, "Mean function"]].concat(f.components.map((c, j) => [PC_COL[j], c.name]))} />
        <${Plot} height=${270} data=${[{ x: t, y: f.mean_fn, type: "scatter", line: { color: COL.text, width: 2 }, name: "Mean", hovertemplate: "%{y:.1f}<extra>mean</extra>" }]
          .concat(f.components.map((c, j) => ({ x: t, y: c.eigenfunction, xaxis: "x2", yaxis: "y2", type: "scatter", line: { color: PC_COL[j], width: 2 }, name: c.name, hovertemplate: "%{y:.3f}<extra>" + c.name + "</extra>" })))}
          layout=${{ grid: { rows: 1, columns: 2, pattern: "independent" }, xaxis: { ...hoursAxis, title: { text: "h" } }, xaxis2: { ...hoursAxis, title: { text: "h" } }, yaxis: { title: { text: "steps / 5 min" } }, yaxis2: { zeroline: true } }} />
      </div>
    </div>
    <div class="section-title">Components</div>
    <div class="grid g2">${f.components.map((c, j) => html`<div class="card" key=${j}>
      <h2>${c.name} · ${(100 * c.explained).toFixed(1)} % of variance</h2>
      <div class="note">${c.interpretation}</div>
      <${Legend} items=${[[COL.text, "Mean"], [PC_COL[j], "Mean + 2√λ·ξ (high score)"], [PC_COL[j], "Mean − 2√λ·ξ (low score)", true]]} />
      <${Plot} height=${220} data=${[
        { x: t, y: f.mean_fn, type: "scatter", line: { color: COL.text, width: 2 }, hovertemplate: "%{y:.1f}<extra>mean</extra>" },
        { x: t, y: c.plus, type: "scatter", line: { color: PC_COL[j], width: 2 }, hovertemplate: "%{y:.1f}<extra>high</extra>" },
        { x: t, y: c.minus, type: "scatter", line: { color: PC_COL[j], width: 2, dash: "dot" }, hovertemplate: "%{y:.1f}<extra>low</extra>" }]}
        layout=${{ xaxis: hoursAxis, yaxis: { title: { text: "steps / 5 min" } }, margin: { l: 50, r: 10, t: 6, b: 40 } }} />
      <div class="small muted">Correlations of daily scores: ${Object.entries(c.correlations).map(([k, r]) => `${k.replace("_", " ")} ${r >= 0 ? "+" : ""}${r.toFixed(2)}`).join(" · ")}</div>
    </div>`)}</div>
    <div class="card" style=${{ marginTop: "14px" }}><h2>Component scores over time</h2>
      <div class="note">Dots: daily scores. Lines: calendar-month means.</div>
      <${Legend} items=${f.components.map((c, j) => [PC_COL[j], c.name])} />
      <${Plot} height=${300} data=${f.components.flatMap((c, j) => [
        { x: f.scores.map(s => s.date), y: f.scores.map(s => s["pc" + (j + 1)]), type: "scatter", mode: "markers", marker: { color: PC_COL[j], size: 4, opacity: 0.35 }, name: c.name + " daily", hoverinfo: "skip" },
        { x: f.monthly_scores.map(m => m.month + "-15"), y: f.monthly_scores.map(m => m["pc" + (j + 1)]), type: "scatter", mode: "lines+markers", line: { color: PC_COL[j], width: 2 }, marker: { size: 8 }, name: c.name, hovertemplate: "%{y:.1f}<extra>" + c.name + " month</extra>" }])}
        layout=${{ hovermode: "closest", xaxis: { type: "date" }, yaxis: { title: { text: "score" } } }} />
    </div>
    <div class="card" style=${{ marginTop: "14px" }}><h2>Reconstructed activity curves</h2>
      <div class="toolbar" style=${{ marginBottom: "4px" }}><label>Day</label><input type="date" value=${day || ""} min=${f.first} max=${f.last} onChange=${e => setDay(e.target.value)} />
        ${rec.data && rec.data.scores && html`<span class="small muted">scores: ${rec.data.scores.map((s, j) => `PC${j + 1} ${s.toFixed(1)}`).join(" · ")}</span>`}</div>
      ${rec.data && rec.data.observed ? html`<div>
        ${rec.data.status !== "ok" && html`<div class="banner warn">${rec.data.status}</div>`}
        <${Legend} items=${[[COL.muted, "Observed 5-min steps"], [COL.text, "Fourier-smoothed"]].concat((rec.data.recon || []).map((_, k) => [PC_COL[k], `Mean + ${k + 1} component${k ? "s" : ""}`, k < 3]))} />
        <${Plot} height=${300} data=${[{ x: rec.data.grid_hours, y: rec.data.observed, type: "bar", marker: { color: COL.invalid }, name: "Observed", hovertemplate: "%{y:.0f}<extra>observed</extra>" }]
          .concat(rec.data.smoothed ? [{ x: rec.data.grid_hours, y: rec.data.smoothed, type: "scatter", line: { color: COL.text, width: 2 }, name: "Smoothed", hovertemplate: "%{y:.1f}<extra>smoothed</extra>" }] : [])
          .concat((rec.data.recon || []).map((r, k) => ({ x: rec.data.grid_hours, y: r, type: "scatter", line: { color: PC_COL[k], width: 2, dash: k < 3 ? "dot" : "solid" }, name: "K=" + (k + 1), hovertemplate: "%{y:.1f}<extra>K=" + (k + 1) + "</extra>" })))}
          layout=${{ xaxis: hoursAxis, yaxis: { title: { text: "steps / 5 min" } }, bargap: 0 }} /></div>` : html`<${Loading} st=${rec} />`}
    </div>
  </div>`;
}

/* ------------------------------------------------------------------ Research */
function orTxt(x) { return x ? html`<span class="mono">${x[0].toFixed(3)} (${x[1].toFixed(3)}–${x[2].toFixed(3)})</span><br/><span class="muted small">p = ${x[3]}</span>` : html`<span class="muted">–</span>`; }
function Research() {
  const st = useApi("research");
  const [wl, setWl] = useState("30");
  if (!st.data) return html`<${Loading} st=${st} />`;
  const R = st.data.reference, P = R.paper, wins = st.data.windows?.windows || {};
  const w = wins[wl];
  const mon = st.data.monthly.filter(m => m.ok);
  return html`<div>
    <div class="card"><h2>${P.title}</h2>
      <div class="note">${P.authors} · ${P.journal} · <a href=${P.url} target="_blank" rel="noreferrer">doi:${P.doi}</a> · <a href=${P.pmc} target="_blank" rel="noreferrer">PMC full text</a></div>
      <dl class="kv"><dt>Cohort</dt><dd>${P.cohort}</dd><dt>Outcome</dt><dd>${P.outcome}</dd><dt>Effect scale</dt><dd>${P.effect_scale}</dd></dl>
      <h3>Key findings</h3>
      <ul class="tight"><li>Higher rhythm intensity (fPC1, MESOR, amplitude, M10, RA) was associated with lower odds of fast biological aging, cross-sectionally and longitudinally. M10 had the strongest association (Table 3 OR 0.537).</li>
        <li>Later timing (acrophase, L5 and M10 start) was associated with higher odds, which was weaker and mostly significant at one time point only.</li>
        <li>Greater interdaily stability was associated with lower odds at baseline (OR 0.889), and with lower ΔAge in within-person change models (Supplementary Table 4), but it was not significant in the longitudinal GLMM.</li>
        <li>Within-person increases in MESOR, amplitude and M10 tracked decreases in ΔAge (Supplementary Table 4).</li></ul>
    </div>
    <div class="disclaimer" style=${{ marginTop: "14px" }}><${Pill} kind="pop">Population</${Pill}> columns are published associations in 2,222 people (odds ratios per one-quartile-category increase). They are observational, not causal, and <b>cannot</b> be converted into a personal risk or a personal risk reduction. <${Pill} kind="me">You</${Pill}> columns are your own measurements.</div>
    <div class="toolbar"><label>Your value from the last</label><div class="seg">${Object.keys(wins).map(k => html`<button key=${k} class=${wl === k ? "on" : ""} onClick=${() => setWl(k)}>${k} days</button>`)}</div>
      ${w && w.status !== "ok" && html`<span class="tag-diff">${w.reason}</span>`}</div>
    <div class="card scroll" style=${{ maxHeight: "none" }}><table>
      <thead><tr><th>Biomarker</th><th>Definition & calculation</th><th>Table 2 baseline OR (95 % CI) <${Pill} kind="pop">pop.</${Pill}></th><th>Table 2 follow-up</th><th>Table 3 longitudinal</th><th>Supp. Table 4 Δ–Δ β (years ΔAge)</th><th>Paper year-1 means (slow / fast agers)</th><th>Your value <${Pill} kind="me">you</${Pill}></th><th>Your monthly trend</th></tr></thead>
      <tbody>${METRICS.map(([k]) => { const m = R.metrics[k]; const f3 = R.fig3_year1[m.fig3];
        const v = w && w.status === "ok" ? w.values[k] : null, ci = w && w.ci ? w.ci[k] : null;
        const unitFree = !UNIT[k];
        return html`<tr key=${k}>
          <td><b>${m.label}</b><br/><span class="muted small">${m.domain}</span></td>
          <td style=${{ minWidth: "240px" }}>${m.definition}<br/><span class="muted small">${m.calculation}</span><br/><span class="small">${m.direction}</span></td>
          <td>${orTxt(m.t2_base)}</td><td>${orTxt(m.t2_fu)}</td><td>${orTxt(m.t3)}</td><td>${orTxt(m.s4)}</td>
          <td class="small">${f3 ? (unitFree ? `${fmt(k, f3.slow)} / ${fmt(k, f3.fast)}` : html`<span class="muted">${f3.slow.toFixed(0)} / ${f3.fast.toFixed(0)} (paper's scale, not comparable)</span>`) : "–"}<br/><span class="muted">Fig. 3 source data</span></td>
          <td>${isNum(v) ? html`<b>${fmt(k, v)}</b> <span class="muted small">${UNIT[k] || ""}</span><br/><span class="muted small">${ci && isNum(ci[0]) ? fmt(k, ci[0]) + "–" + fmt(k, ci[1]) : ""}</span>` : html`<span class="muted">insufficient data</span>`}</td>
          <td style=${{ width: "150px" }}>${mon.length > 1 ? html`<${Plot} height=${60} data=${[{ x: mon.map(x => x.month), y: mon.map(x => x.values[k]), type: "scatter", mode: "lines+markers", line: { color: COL.cur, width: 2 }, marker: { size: 4 }, hovertemplate: "%{x}: %{y:.3~f}<extra></extra>" }]} layout=${{ margin: { l: 4, r: 4, t: 4, b: 4 }, xaxis: { visible: false }, yaxis: { visible: false }, hovermode: "closest" }} />` : html`<span class="muted small">needs ≥ 2 months</span>`}</td>
        </tr>`; })}</tbody></table>
      <div class="small muted" style=${{ marginTop: "8px" }}>Sources: Table 2 (cross-sectional logistic models, baseline and 5-year follow-up), Table 3 (GLMM with participant random intercepts), Supplementary Table 4 (change–change linear regression), Fig. 3 Source Data (year-1 group means). All values are transcribed as published (the M10 row of Supplementary Table 4 prints β −0.374 with CI −0.940 to −0.207, which does not contain β; reproduced unchanged). ${R.units_note}</div>
    </div>
    <div class="section-title">Population functional principal components (paper only, not computed for you)</div>
    <div class="card"><table><thead><tr><th>fPC</th><th>Variance</th><th>Meaning (paper)</th><th>Table 2 baseline</th><th>Table 2 follow-up</th><th>Table 3 longitudinal</th><th>Supp. Table 5 IPTW</th></tr></thead>
      <tbody>${Object.entries(R.fpcs).map(([k, f]) => html`<tr key=${k}><td><b>${k}</b></td><td>${(100 * f.variance).toFixed(0)} %</td><td>${f.meaning}</td><td>${orTxt(f.t2_base)}</td><td>${orTxt(f.t2_fu)}</td><td>${orTxt(f.t3)}</td><td>${orTxt(f.s5)}</td></tr>`)}</tbody></table>
      <div class="small muted" style=${{ marginTop: "6px" }}>The paper's eigenfunctions are not published, so your profile cannot be scored on these components. The Functional PCA tab shows components derived from your own data instead.</div></div>
    <div class="grid g2" style=${{ marginTop: "14px" }}>
      <div class="card"><h2>Paper preprocessing</h2><ul class="tight">${P.preprocessing.map(x => html`<li key=${x}>${x}</li>`)}</ul></div>
      <div class="card"><h2>Stated limitations</h2><ul class="tight">${P.limitations.map(x => html`<li key=${x}>${x}</li>`)}</ul></div>
    </div>
  </div>`;
}

/* ------------------------------------------------------------------ Quality */
function Quality() {
  const st = useApi("quality");
  const [showAll, setShowAll] = useState(false);
  const q = st.data;
  const wins = useApi("windows");
  if (!q) return html`<${Loading} st=${st} />`;
  if (!q.days) return html`<div class="card">No data yet.</div>`;
  const rows = showAll ? q.table.slice().reverse() : q.table.slice(-60).reverse();
  return html`<div>
    <div class="grid g3">
      <div class="card"><h2>Historical availability</h2><dl class="kv">
        <dt>First / last day</dt><dd>${q.days.first} – ${q.days.last}</dd><dt>Calendar span</dt><dd>${q.days.span} days</dd>
        <dt>Days with data</dt><dd>${q.days.with_data}</dd><dt>Valid recording days</dt><dd>${q.days.valid}</dd>
        <dt>Mean wear (valid days)</dt><dd>${isNum(q.days.mean_wear_h_valid) ? q.days.mean_wear_h_valid.toFixed(1) + " h" : "–"}</dd>
        <dt>Clock time</dt><dd>${q.clock_time.mode === "device" ? "tracker's local time" : "fixed time zone"}: ${Object.entries(q.clock_time.days_by_zone).map(([z, n]) => `${z} ${n} d`).join(" · ")}</dd>
        <dt>Missing day ranges</dt><dd>${q.days.missing_ranges.length ? q.days.missing_ranges.map(r => r[0] === r[1] ? r[0] : r[0] + "–" + r[1]).join(", ") : "none"}</dd></dl></div>
      <div class="card"><h2>Google Health API (primary)</h2><dl class="kv">
        <dt>Integration entry</dt><dd>${q.google_entry.available ? "connected · read-only scopes: " + (q.google_entry.read_only ? "yes" : "NO") : q.google_entry.reason}</dd>
        <dt>Resolution</dt><dd>${q.api.resolution}</dd><dt>Days fetched</dt><dd>${q.api.days_fetched} (${q.api.empty_days} empty, ${q.api.not_final_days} still refreshing)</dd>
        <dt>History starts</dt><dd>${q.api.earliest_probe || "backfill start set in Settings"}</dd>
        <dt>Devices</dt><dd>${Object.entries(q.api.devices).map(([k, v]) => `${k}: ${v.toLocaleString()} records`).join(", ")}</dd>
        <dt>Multi-minute records</dt><dd>${q.api.multi_minute_records}</dd></dl></div>
      <div class="card"><h2>Synchronisation</h2>${q.sync ? html`<dl class="kv">
        <dt>Sensor</dt><dd class="mono">${q.sync.entity}</dd><dt>Distinct syncs</dt><dd>${q.sync.n}</dd>
        <dt>Typical gap between syncs</dt><dd>${q.sync.median_between_syncs_min?.toFixed(0)} min (90th pct ${q.sync.p90_between_syncs_min?.toFixed(0)} min, max ${q.sync.max_between_syncs_h?.toFixed(1)} h)</dd>
        <dt>HA notices a sync after</dt><dd>${q.sync.median_detect_lag_min?.toFixed(0)} min (median)</dd>
        <dt>Last sync</dt><dd>${q.sync.last_sync} (${q.sync.last_sync_age_h.toFixed(1)} h ago)</dd></dl>
        <div class="note">API minute data are time-stamped when the steps happened, so sync delays only delay availability. The last ${q.settings.refetch_days} days are re-fetched on every update.</div>` : html`<div class="muted">No sync sensor history.</div>`}</div>
    </div>
    <div class="card" style=${{ marginTop: "14px" }}><h2>Connected Home Assistant entities</h2>
      <div class="note">Health-integration entities found in the entity registry. History of the step counters is used to cross-check the API daily totals.</div>
      <div class="scroll"><table><thead><tr><th>Entity</th><th>Platform</th><th>State</th><th>Unit</th><th>State class</th></tr></thead><tbody>
        ${q.discovery.map(e => html`<tr key=${e.entity_id}><td class="mono">${e.entity_id}${[q.settings_entities.steps, q.settings_entities.sync].concat(q.settings_entities.legacy || []).includes(e.entity_id) ? html` <${Pill} kind="ok">used</${Pill}>` : ""}</td><td>${e.platform}</td><td>${e.state}</td><td>${e.unit || ""}</td><td>${e.state_class || ""}</td></tr>`)}
      </tbody></table></div>
      <h3>Step-counter history (recorder)</h3>
      <table><thead><tr><th>Entity</th><th>Rows</th><th>Range</th><th class="num">Days</th><th class="num">Median / p90 sampling interval</th><th>Kind</th><th>Day flags</th></tr></thead><tbody>
        ${q.ha_entities.map(e => html`<tr key=${e.entity}><td class="mono">${e.entity}</td><td>${e.rows} (${e.unavailable_rows} unavailable)</td><td class="small">${(e.first || "").slice(0, 10)} – ${(e.last || "").slice(0, 10)}</td><td class="num">${e.days}</td><td class="num">${e.median_interval_min?.toFixed(0)} / ${e.p90_interval_min?.toFixed(0)} min</td><td class="small">${e.kind}</td><td class="small">${Object.entries(e.day_flags).map(([k, v]) => `${k} ${v}`).join(", ")}</td></tr>`)}
      </tbody></table>
      <div class="note" style=${{ marginTop: "6px" }}>HA stores a row only when the counter changes, and the counter moves only when the tracker syncs (about hourly). Increments therefore can't be placed in 10-min epochs. That's why the minute-level API stream is the primary source.</div>
    </div>
    <div class="grid g2" style=${{ marginTop: "14px" }}>
      <div class="card"><h2>API vs Home Assistant daily totals</h2>
        <div class="note">${q.agreement_summary.n} day(s) compared · median absolute difference ${isNum(q.agreement_summary.median_abs_diff_pct) ? q.agreement_summary.median_abs_diff_pct.toFixed(2) + " %" : "–"}</div>
        <${Legend} items=${[...new Set(q.agreement.map(a => a.entity))].map((e, i) => [PC_COL[i], e])} />
        <${Plot} height=${240} data=${[...new Set(q.agreement.map(a => a.entity))].map((e, i) => { const r = q.agreement.filter(a => a.entity === e);
          return { x: r.map(a => a.date), y: r.map(a => a.diff_pct), type: "scatter", mode: "markers", marker: { color: PC_COL[i], size: 7 }, name: e, hovertemplate: "%{x}: %{y:.2f} %<extra>" + e + "</extra>" }; })}
          layout=${{ hovermode: "closest", xaxis: { type: "date" }, yaxis: { title: { text: "(HA − API) / API, %" } } }} /></div>
      <div class="card"><h2>Can each biomarker be calculated reliably?</h2>
        ${wins.data && wins.data.windows ? html`<table><thead><tr><th>Biomarker</th>${Object.keys(wins.data.windows).map(k => html`<th key=${k}>${k} d</th>`)}</tr></thead><tbody>
          ${METRICS.map(([k, l]) => html`<tr key=${k}><td>${l}</td>${Object.entries(wins.data.windows).map(([L, w]) => html`<td key=${L}>${w.status !== "ok" ? html`<${Pill} kind="bad">insufficient</${Pill}>` : isNum(w.values[k]) ? html`<${Pill} kind="ok">ok</${Pill}>` : html`<${Pill} kind="warn">not estimable</${Pill}>`}</td>`)}</tr>`)}
        </tbody></table>
        <div class="note" style=${{ marginTop: "6px" }}>A window needs ≥ ${Math.round(100 * q.settings.min_valid_day_fraction)} % valid days (per ${q.settings.block_days}-day block for longer windows). M10/L5/RA need every 10-min clock slot observed on ≥ ${Math.round(100 * q.settings.profile_min_day_fraction)} % of days. IS depends on window length, so compare it only across equal windows.</div>` : html`<${Loading} st=${wins} />`}
      </div>
    </div>
    <div class="card" style=${{ marginTop: "14px" }}><h2>Valid recording days</h2>
      <div class="toolbar"><button class="btn" onClick=${() => setShowAll(!showAll)}>${showAll ? "Show last 60 days" : "Show all " + q.table.length + " days"}</button></div>
      <div class="scroll"><table><thead><tr><th>Date</th><th>Source</th><th class="num">Steps (API)</th><th class="num">Wear h</th><th class="num">10-min coverage</th><th>HA counters</th><th>Status</th></tr></thead><tbody>
        ${rows.map(r => html`<tr key=${r.date}><td>${r.date}</td><td class="small">${r.source}</td><td class="num">${isNum(r.steps) ? Math.round(r.steps).toLocaleString() : "–"}</td><td class="num">${isNum(r.wear_h) ? r.wear_h.toFixed(1) : "–"}</td><td class="num">${(100 * r.coverage10).toFixed(0)} %</td>
          <td class="small">${Object.entries(r.ha).map(([e, v]) => `${e.replace("sensor.", "")}: ${Math.round(v).toLocaleString()}`).join(" · ")}</td>
          <td>${r.valid ? html`<${Pill} kind="ok">valid</${Pill}>` : html`<${Pill} kind="bad">${r.reason}</${Pill}>`}</td></tr>`)}
      </tbody></table></div></div>
    <div class="grid g2" style=${{ marginTop: "14px" }}>
      <div class="card"><h2>Preprocessing decisions & differences from the paper</h2><ul class="tight">${q.decisions.map(x => html`<li key=${x}>${x}</li>`)}</ul></div>
      <div class="card"><h2>Analysis log</h2><div class="logs">${q.logs.map((l, i) => html`<div key=${i} class=${l.level}>${new Date(l.ts * 1000).toLocaleString()} · ${l.level} · ${l.msg}</div>`)}</div></div>
    </div>
  </div>`;
}

/* ------------------------------------------------------------------ Settings */
const FIELDS = [
  ["steps_entity", "Google Health steps sensor", "entity", "Daily cumulative step counter, used to cross-check daily totals."],
  ["legacy_steps_entities", "Legacy step sensors (history only)", "list", "Comma-separated, e.g. old Fitbit integration sensors."],
  ["sync_entity", "Tracker last-sync sensor", "entity", ""],
  ["clock_time", "Clock time source", "select:device=Tracker's local time (travel-aware),timezone=Fixed time zone below", "Device time follows the UTC offset the tracker reports (handles travel)."],
  ["timezone", "Time zone", "text", "IANA name. Blank = Home Assistant's time zone. Used for fetch-day bounds, and for clock time if 'Fixed time zone' is selected."],
  ["default_window", "Default overview window (days)", "number", ""],
  ["analysis_windows", "Analysis windows (days)", "list", "Comma-separated, e.g. 7, 30, 90, 365"],
  ["baseline_start", "Personal baseline start", "date", "Blank = first valid day"],
  ["baseline_end", "Personal baseline end", "date", "Blank = start + 89 days"],
  ["min_wear_minutes", "Valid day: minimum wear minutes", "number", "Paper: 600 (10 h)"],
  ["min_daily_steps", "Valid day: minimum steps", "number", "Paper: 100"],
  ["epoch_min_wear_fraction", "Epoch: minimum worn fraction", "number", "0-1; below this an epoch is missing"],
  ["min_valid_day_fraction", "Window/block: minimum valid-day fraction", "number", "0-1"],
  ["profile_min_day_fraction", "Profile: minimum days per clock slot", "number", "0-1"],
  ["block_days", "Block length for long windows (days)", "number", "Paper aggregates monthly (30)"],
  ["min_block_fraction", "Long windows: minimum usable block fraction", "number", "0-1"],
  ["bootstrap_reps", "Bootstrap replicates", "number", "0 disables CIs"],
  ["fpca_n_basis", "FPCA Fourier basis terms", "number", "Paper: nine-term"],
  ["fpca_components", "FPCA components", "number", "Paper: 4"],
  ["fpca_min_coverage", "FPCA: minimum observed 5-min epochs per day", "number", "0.5-1"],
  ["fpca_min_days", "FPCA: minimum days", "number", ""],
  ["update_hour", "Daily update hour (local)", "number", "0-23"],
  ["update_interval_hours", "Update interval (hours)", "number", "24 = once a day at the update hour"],
  ["refetch_days", "Re-fetch last N days on each update", "number", "Catches late tracker syncs"],
  ["backfill_start", "Backfill start date", "date", "Blank = earliest date the API has"],
  ["device_filter", "Device filter", "text", "Blank = dominant device per day (the tracker's name as Google Health reports it)"],
  ["use_ha_history_fallback", "Use HA counter history for days without API data", "bool", "Low resolution, no wear information; off by default"],
];
function Settings({ status, conn, onRefresh }) {
  const st = useApi("settings");
  const [form, setForm] = useState(null);
  const [msg, setMsg] = useState("");
  useEffect(() => { if (st.data) setForm(st.data.settings); }, [st.data]);
  if (!form) return html`<${Loading} st=${st} />`;
  const disc = st.data.discovery || {};
  const set = (k, v) => setForm({ ...form, [k]: v });
  const save = async () => {
    try { const r = await api("settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(form) });
      setMsg(r.changed.length ? "Saved: " + r.changed.join(", ") + ". Recomputing in the background." : "No changes."); }
    catch (e) { setMsg("Error: " + e.message); }
  };
  const input = ([k, label, type, help]) => {
    const v = form[k];
    let el;
    if (type.startsWith("select:")) el = html`<select value=${v} onChange=${e => set(k, e.target.value)}>${type.slice(7).split(",").map(o => { const [val, lab] = o.split("="); return html`<option key=${val} value=${val}>${lab}</option>`; })}</select>`;
    else if (type === "bool") el = html`<select value=${v ? "1" : "0"} onChange=${e => set(k, e.target.value === "1")}><option value="0">Off</option><option value="1">On</option></select>`;
    else if (type === "list") el = html`<input value=${(v || []).join(", ")} onChange=${e => set(k, e.target.value.split(",").map(x => x.trim()).filter(Boolean).map(x => k === "analysis_windows" ? Number(x) : x))} />`;
    else if (type === "entity") el = html`<input list=${"dl-" + k} value=${v || ""} onChange=${e => set(k, e.target.value)} />
      <datalist id=${"dl-" + k}>${(disc.entities || []).map(e => html`<option key=${e.entity_id} value=${e.entity_id} />`)}</datalist>`;
    else el = html`<input type=${type === "date" ? "date" : type === "number" ? "number" : "text"} step="any" value=${v ?? ""} onChange=${e => set(k, type === "number" ? Number(e.target.value) : e.target.value)} />`;
    return html`<label class="field" key=${k}><span>${label}</span>${el}${help && html`<small>${help}${k === "timezone" ? ` (HA: ${st.data.ha_timezone})` : ""}</small>`}</label>`;
  };
  const running = status?.pipeline?.running;
  return html`<div>
    <div class="grid g3">
      <div class="card"><h2>Google Health connection</h2>
        ${conn && conn.connected ? html`<div><dl class="kv"><dt>Status</dt><dd><${Pill} kind="ok">connected</${Pill}></dd>
          <dt>Access</dt><dd>${conn.integration.read_only ? "read-only" : "includes write scopes"}</dd>
          <dt>Device</dt><dd>${conn.device || "–"}</dd><dt>History from</dt><dd>${niceDate(conn.history_start)}</dd></dl>
          <div class="note" style=${{ marginTop: "8px" }}>Uses the sign-in of Home Assistant's Google Health integration. Manage or remove it there.</div>
          <a class="btn" href=${conn.integration_page_path} target="_top"><${Icon} n="link" />Manage integration</a></div>`
        : html`<div><div class="note">Not connected: ${conn?.integration?.reason || "no Google Health integration"}.</div>
          <a class="btn primary" href=${conn?.add_integration_path} target="_top"><${Icon} n="link" />Connect Google Health</a></div>`}</div>
      <div class="card"><h2>Data refresh</h2>
        <div class="note">Last update: ${status?.pipeline?.last_update ? new Date(status.pipeline.last_update * 1000).toLocaleString() : "never"} · next scheduled: ${status?.pipeline?.next_due ? new Date(status.pipeline.next_due * 1000).toLocaleString() : "–"}</div>
        <button class="btn primary" disabled=${running} onClick=${onRefresh}><${Icon} n="refresh" />${running ? "Update running…" : "Refresh data now"}</button></div>
      <div class="card"><h2>CSV export</h2><div class="note">All files are generated locally from the add-on's database.</div>
        <div style=${{ display: "flex", flexWrap: "wrap", gap: "8px" }}>${[["daily", "Daily summary"], ["epochs", "10-min epochs"], ["monthly", "Monthly biomarkers + CI"], ["fpca", "Personal FPCA scores"], ["minutes", "Raw minute data"]].map(([k, l]) => html`<a key=${k} class="btn" href=${"api/export/" + k + ".csv"}><${Icon} n="download" />${l}</a>`)}</div></div>
    </div>
    <div class="card mt"><h2>Analysis settings</h2>
      <div class="note">Defaults follow the paper where it specifies a value. Changing thresholds or the time zone rebuilds all epochs.</div>
      <div class="form">${FIELDS.map(input)}</div>
      <div class="toolbar" style=${{ marginTop: "14px" }}><button class="btn primary" onClick=${save}>Save settings</button>
        <button class="btn" onClick=${() => setForm({ ...st.data.defaults, steps_entity: form.steps_entity, legacy_steps_entities: form.legacy_steps_entities, sync_entity: form.sync_entity })}>Reset analysis defaults</button><span class="small muted">${msg}</span></div>
    </div>
  </div>`;
}

/* ------------------------------------------------------------------ App shell */
const NAV = [
  ["main", [["dashboard", "Dashboard", "dashboard"], ["trends", "Trends", "trends"], ["compare", "Compare periods", "compare"]]],
  ["Explore", [["fpca", "Daily patterns", "wave"], ["research", "The study", "book"]]],
  ["Account", [["quality", "Data & sync", "data"], ["settings", "Settings", "settings"]]],
];
const PAGES = {
  dashboard: null,
  trends: ["Trends", "How each biomarker has changed month by month, with your daily activity and heatmap."],
  compare: ["Compare periods", "Any date range against your personal baseline."],
  fpca: ["Daily patterns", "Functional principal components of your own 24-hour activity curves."],
  research: ["The study", "Shim & Onnela, Nature Communications 2026: what was measured and what was found."],
  quality: ["Data & sync", "Where the data comes from, what is usable, and how it was processed."],
  settings: ["Settings", "Connection, analysis options, refresh and export."],
};
const LEGACY_TAB = { overview: "compare", rhythms: "trends" };
const THEMES = [["auto", "System theme", "auto"], ["light", "Light theme", "sun"], ["dark", "Dark theme", "moon"]];
function applyTheme(t) { if (t === "auto") delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = t; readTheme(); }

function App() {
  const [tab, setTab] = useState(() => { let h = location.hash.slice(1); h = LEGACY_TAB[h] || h; if (h in PAGES) return h;
    try { const s = localStorage.getItem("cas.page"); return s in PAGES ? s : "dashboard"; } catch (e) { return "dashboard"; } });
  const [theme, setTheme] = useState(() => { try { return localStorage.getItem("cas.theme") || "auto"; } catch (e) { return "auto"; } });
  const [themeTick, setThemeTick] = useState(0);
  const [status, setStatus] = useState(null);
  const [conn, setConn] = useState(null);
  const [tick, setTick] = useState(0);
  const [menu, setMenu] = useState(false);
  useEffect(() => { try { localStorage.setItem("cas.page", tab); } catch (e) {} history.replaceState(null, "", "#" + tab); }, [tab]);
  useEffect(() => { try { localStorage.setItem("cas.theme", theme); } catch (e) {} applyTheme(theme); setThemeTick(t => t + 1); }, [theme]);
  useEffect(() => { const mq = matchMedia("(prefers-color-scheme: dark)"); const f = () => { readTheme(); setThemeTick(t => t + 1); };
    mq.addEventListener("change", f); return () => mq.removeEventListener("change", f); }, []);
  useEffect(() => {
    let alive = true, timer;
    const poll = () => Promise.all([api("status"), api("connection")]).then(([s, c]) => { if (!alive) return;
      setStatus(prev => { if (prev && prev.pipeline.running && !s.pipeline.running) setTick(t => t + 1); return s; });
      setConn(c); timer = setTimeout(poll, s.pipeline.running ? 4000 : 30000); }).catch(() => { timer = setTimeout(poll, 10000); });
    poll(); return () => { alive = false; clearTimeout(timer); };
  }, []);
  const refresh = () => api("refresh", { method: "POST" }).then(() => Promise.all([api("status").then(setStatus), api("connection").then(setConn)]));
  if (!status || !conn) return html`<div class="boot">Loading…</div>`;
  const p = status.pipeline, prog = p.progress;
  const onboarding = !conn.has_results;
  const go = k => { setTab(k); setMenu(false); window.scrollTo(0, 0); };
  const nextTheme = THEMES[(THEMES.findIndex(t => t[0] === theme) + 1) % THEMES.length];
  const curTheme = THEMES.find(t => t[0] === theme) || THEMES[0];
  const connDot = !conn.connected ? "bad" : p.running ? "warn pulse" : p.last_error ? "warn" : "ok";
  const side = html`<aside class=${"side" + (menu ? " open" : "")}>
    <div class="brand"><div class="logo"><${Logo} /></div><div><b>Circadian Age</b><small>Rest-activity rhythms</small></div></div>
    ${NAV.map(([g, items]) => html`<div key=${g}>${g !== "main" && html`<div class="navgroup">${g}</div>`}
      ${items.map(([k, l, ic]) => html`<button key=${k} class=${"navbtn" + (tab === k ? " on" : "")} onClick=${() => go(k)}><${Icon} n=${ic} />${l}</button>`)}</div>`)}
    <div class="grow"></div>
    <div class="conn"><div><span class=${"dot " + connDot}></span><b>${conn.connected ? "Google Health" : "Not connected"}</b></div>
      <div style=${{ marginTop: "2px" }}>${p.running ? (p.message || "Updating…") : conn.connected ? `${conn.device || "Connected"} · through ${niceDate(conn.data?.last)}` : html`<a href=${conn.add_integration_path} target="_top">Connect Google Health</a>`}</div></div>
    <button class="iconbtn" style=${{ marginTop: "8px" }} onClick=${() => setTheme(nextTheme[0])} title=${"Switch to " + nextTheme[1].toLowerCase()}><${Icon} n=${curTheme[2]} />${curTheme[1]}</button>
  </aside>`;
  const head = PAGES[tab];
  return html`<div class=${"shell" + (onboarding ? " solo" : "")}>
    ${!onboarding && side}
    ${menu && html`<div class="scrim" style=${{ zIndex: 44 }} onClick=${() => setMenu(false)}></div>`}
    <div class="content">
      ${!onboarding && html`<div class="mobilebar"><button class="iconbtn" onClick=${() => setMenu(true)} aria-label="Menu"><${Icon} n="menu" /></button><b>Circadian Age</b><span class=${"dot " + connDot}></span></div>`}
      <main key=${themeTick}>
        ${onboarding ? html`<${Connect} conn=${conn} onImport=${refresh} />` : html`<div>
          ${p.running && tab !== "dashboard" && html`<div class="banner info"><b>Updating</b><span>${p.message || p.phase}</span>${prog && html`<div class="bar"><i style=${{ width: (100 * prog.done / Math.max(1, prog.total)) + "%" }}></i></div><span class="small">${prog.done}/${prog.total}</span>`}</div>`}
          ${!conn.connected && html`<div class="banner warn">Google Health is not connected, so no new data is arriving. Your stored results are shown. <a href=${conn.add_integration_path} target="_top">Reconnect</a></div>`}
          ${conn.connected && p.last_error && !p.running && html`<div class="banner warn">Last update problem: ${p.last_error}</div>`}
          ${status.summary?.partial && html`<div class="banner warn">Results are provisional while the first import finishes (no confidence intervals yet).</div>`}
          ${head && html`<div class="phead"><div><h1>${head[0]}</h1><p>${head[1]}</p></div></div>`}
          <div key=${tab + ":" + tick}>
            ${tab === "dashboard" && html`<${Dashboard} conn=${conn} onRefresh=${refresh} />`}
            ${tab === "trends" && html`<${Rhythms} status=${status} />`}
            ${tab === "compare" && html`<${Overview} status=${status} />`}
            ${tab === "fpca" && html`<${Fpca} />`}
            ${tab === "research" && html`<${Research} />`}
            ${tab === "quality" && html`<${Quality} />`}
            ${tab === "settings" && html`<${Settings} status=${status} conn=${conn} onRefresh=${refresh} />`}
          </div></div>`}
      </main></div></div>`;
}
readTheme();
try { applyTheme(localStorage.getItem("cas.theme") || "auto"); } catch (e) { readTheme(); }
ReactDOM.createRoot(document.getElementById("root")).render(html`<${App} />`);
