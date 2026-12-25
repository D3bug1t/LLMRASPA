"use strict";

const $ = (id) => document.getElementById(id);
const EXAMPLES = [
  "CO2 adsorption isotherm at 298 K on a high surface area MOF, 5 points up to 1 bar, 2000 cycles after 500 initialization cycles",
  "GCMC of CO2 at 298 K and 1 bar on a high surface area microporous MOF, 3000 cycles after 1000 initialization cycles",
  "Methane uptake in hMOF-0 at 25 C at 1, 5 and 10 bar, 2000 cycles after 500 initialization cycles",
];
const DEFAULTS = { molecule: "CO2", temperature_k: 298, cycles: 25000, init_cycles: 5000 };

let state = { query: "", intent: null, candidates: [], selected: null, jobId: null };

// ---------- helpers ----------
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (v !== null && v !== undefined) node.setAttribute(k, v);
  }
  for (const c of children) node.append(c instanceof Node ? c : document.createTextNode(c ?? ""));
  return node;
}
const fmt = (x, d = 2) => (x === null || x === undefined || Number.isNaN(x) ? "–" : Number(x).toFixed(d));
const fmtP = (pa) => `${+(pa / 1e5).toPrecision(4)}`;

async function api(path, options = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...options });
  let body = null;
  try { body = await res.json(); } catch { /* non-JSON error */ }
  if (!res.ok) throw new Error((body && body.detail) || `${res.status} ${res.statusText}`);
  return body;
}

function showError(message) {
  const box = $("error");
  box.textContent = message;
  box.classList.toggle("hidden", !message);
  if (message) box.scrollIntoView({ behavior: "smooth", block: "nearest" });
}
const show = (id, visible = true) => $(id).classList.toggle("hidden", !visible);

// ---------- status ----------
async function loadStatus() {
  try {
    const s = await api("/api/status");
    const box = $("status");
    box.replaceChildren(
      chip(s.llm ? `LLM: ${s.llm}` : "No API key: mock intent", s.llm ? "var(--good)" : "var(--warning)"),
      chip(s.raspa_dir ? "RASPA ready" : "RASPA_DIR not set", s.raspa_dir ? "var(--good)" : "var(--critical)"),
    );
  } catch { /* status is informational */ }
}
function chip(text, color) {
  const dot = el("span", { class: "dot" });
  dot.style.background = color;
  return el("span", { class: "chip" }, dot, text);
}

// ---------- step 1: search ----------
function renderExamples() {
  $("examples").replaceChildren(...EXAMPLES.map((q) =>
    el("button", { type: "button", onclick: () => { $("query").value = q; $("query").focus(); } },
      q.length > 64 ? q.slice(0, 62) + "…" : q)));
}

async function onSearch(event) {
  event.preventDefault();
  const query = $("query").value.trim();
  if (!query) { $("query").focus(); return; }
  showError("");
  ["step-review", "step-progress", "step-results"].forEach((id) => show(id, false));
  $("search-btn").disabled = true;
  $("search-hint").textContent = "Reading your request and searching MOFdb…";
  try {
    const data = await api("/api/search", { method: "POST", body: JSON.stringify({ query }) });
    state = { ...state, query, intent: data.intent, candidates: data.candidates, selected: null };
    renderReview(data);
    $("search-hint").textContent = "";
  } catch (err) {
    $("search-hint").textContent = "";
    showError(`Search failed: ${err.message}`);
  } finally {
    $("search-btn").disabled = false;
  }
}

// ---------- step 2: review ----------
function renderReview(data) {
  const sim = data.intent.simulation;
  $("f-molecule").value = sim.molecule ?? DEFAULTS.molecule;
  $("f-temp").value = sim.temperature_k ?? DEFAULTS.temperature_k;
  $("f-pressures").value = (data.pressures_pa ?? [1e5]).map(fmtP).join(", ");
  $("f-cycles").value = sim.cycles ?? DEFAULTS.cycles;
  $("f-init").value = sim.init_cycles ?? DEFAULTS.init_cycles;

  const defaulted = [];
  if (sim.cycles == null) defaulted.push("production cycles");
  if (sim.init_cycles == null) defaulted.push("initialization cycles");
  if (sim.temperature_k == null) defaulted.push("temperature");
  if (data.pressures_pa == null) defaulted.push("pressure");
  $("defaults-note").textContent = defaulted.length
    ? `Not in your request, so defaults were filled in: ${defaulted.join(", ")}. Long default runs (25,000 cycles) take minutes.`
    : "";

  const filters = Object.entries(data.intent.discovery).filter(([k, v]) => v !== null && k !== "limit");
  const labels = { vf_min: "void fraction ≥", vf_max: "void fraction ≤", lcd_min: "LCD ≥", lcd_max: "LCD ≤",
    pld_min: "PLD ≥", pld_max: "PLD ≤", sa_m2g_min: "surface area ≥", sa_m2g_max: "surface area ≤", name: "name" };
  $("filters").replaceChildren(...(sim.framework_name
    ? [el("span", { class: "chip" }, `Named MOF: ${sim.framework_name}`)]
    : filters.map(([k, v]) => el("span", { class: "chip" }, `${labels[k] ?? k} ${v}`))));

  const body = $("cand-body");
  body.replaceChildren(...data.candidates.map((c, i) => {
    const radio = el("input", { type: "radio", name: "mof", value: c.name, "aria-label": c.name });
    const row = el("tr", { onclick: () => select(i) },
      el("td", {}, radio), el("td", {}, c.name),
      el("td", { class: "num" }, fmt(c.void_fraction, 3)), el("td", { class: "num" }, fmt(c.pld)),
      el("td", { class: "num" }, fmt(c.lcd)), el("td", { class: "num" }, fmt(c.sa_m2g, 0)));
    return row;
  }));
  $("cand-count").textContent = `(${data.candidates.length})`;
  if (!data.candidates.length) showError("No MOFs matched this request. Try loosening the description.");
  if (data.candidates.length === 1) select(0);
  else { $("run-btn").disabled = true; $("run-hint").textContent = "Pick a MOF to continue."; }
  show("step-review");
  $("step-review").scrollIntoView({ behavior: "smooth", block: "start" });
}

function select(index) {
  state.selected = state.candidates[index].name;
  [...$("cand-body").children].forEach((row, i) => {
    row.classList.toggle("selected", i === index);
    row.querySelector("input").checked = i === index;
  });
  $("run-btn").disabled = false;
  $("run-hint").textContent = `Ready to simulate ${state.selected}.`;
}

function editedIntent() {
  const intent = structuredClone(state.intent);
  const sim = intent.simulation;
  const pressures = $("f-pressures").value.split(/[,\s]+/).filter(Boolean).map(Number);
  if (!pressures.length || pressures.some((p) => !(p > 0))) throw new Error("Pressures must be positive numbers in bar, separated by commas.");
  const int = (id, min) => { const v = Number($(id).value); if (!Number.isInteger(v) || v < min) throw new Error(`Check "${$(id).parentElement.firstChild.textContent.trim()}".`); return v; };
  sim.molecule = $("f-molecule").value.trim() || DEFAULTS.molecule;
  sim.temperature_k = Number($("f-temp").value);
  if (!(sim.temperature_k > 0)) throw new Error("Temperature must be positive (K).");
  sim.pressure = { values_pa: pressures.map((p) => p * 1e5) };
  sim.cycles = int("f-cycles", 1);
  sim.init_cycles = int("f-init", 0);
  sim.framework_name = state.selected;
  return intent;
}

async function onRun() {
  showError("");
  let intent;
  try { intent = editedIntent(); } catch (err) { showError(err.message); return; }
  $("run-btn").disabled = true;
  show("step-results", false);
  try {
    const { id } = await api("/api/jobs", { method: "POST", body: JSON.stringify({ query: state.query, intent, mof: state.selected }) });
    state.jobId = id;
    show("step-progress");
    $("step-progress").scrollIntoView({ behavior: "smooth", block: "start" });
    poll(id);
  } catch (err) {
    showError(`Could not start the simulation: ${err.message}`);
    $("run-btn").disabled = false;
  }
}

// ---------- step 3: progress ----------
async function poll(id) {
  let job;
  try { job = await api(`/api/jobs/${id}`); } catch (err) { showError(err.message); return; }
  if (id !== state.jobId) return;
  const bar = $("progressbar");
  bar.setAttribute("aria-valuemax", job.total);
  bar.setAttribute("aria-valuenow", job.done);
  bar.classList.toggle("indeterminate", job.status === "queued" || (job.status === "running" && job.done === 0));
  $("progress-fill").style.width = job.done ? `${(100 * job.done) / job.total}%` : "";
  $("progress-title").textContent = job.status === "queued" ? "Queued" : `Running RASPA on ${job.framework}`;
  $("progress-text").textContent = job.status === "queued"
    ? "Waiting for the previous simulation to finish…"
    : `${job.done} of ${job.total} pressure point${job.total > 1 ? "s" : ""} finished. Points run in parallel, so they tend to finish together.`;

  if (job.status === "running" || job.status === "queued") { setTimeout(() => poll(id), 1500); return; }
  show("step-progress", false);
  $("run-btn").disabled = false;
  if (job.status === "failed") { showError(`Simulation failed: ${job.error}`); return; }
  renderResults(job);
}

// ---------- step 4: results ----------
function renderResults(job) {
  const r = job.result, cfg = r.config;
  $("summary").textContent = `${r.framework} · ${cfg.molecule} at ${cfg.temperature_k} K · ${cfg.cycles.toLocaleString()} cycles after ${cfg.init_cycles.toLocaleString()} · ${cfg.unit_cells.join("×")} unit cells · ${cfg.forcefield} · finished in ${r.elapsed_s} s`;

  const notes = [];
  if (cfg.charge_method === "qeq") notes.push(`${r.framework} has no partial charges in its CIF, so they were assigned with RASPA charge equilibration (Qeq). Qeq charges are approximate; results can differ from DFT-derived charges.`);
  if (cfg.charge_method === "none" && ["CO2", "N2", "O2"].includes(cfg.molecule)) notes.push("Framework electrostatics are off, so uptake of this quadrupolar gas is underestimated.");
  if (cfg.cycles < 5000) notes.push("Short run: averages are noisy. Use 10,000+ production cycles for numbers you want to report.");
  const failed = r.runs.filter((x) => x.status !== "success");
  if (failed.length) notes.push(`${failed.length} of ${r.runs.length} points failed. See the table and raspa.log in the job folder.`);
  $("notes").replaceChildren(...notes.map((n) => el("div", { class: "note" }, n)));

  $("results-body").replaceChildren(...r.runs.map((x) => el("tr", {},
    el("td", { class: "num" }, fmtP(x.requested_pressure_pa)),
    el("td", { class: "num" }, fmt(x.loading_absolute_mol_kg, 4)),
    el("td", { class: "num" }, fmt(x.loading_absolute_mol_kg_err, 4)),
    el("td", { class: "num" }, fmt(x.loading_excess_mol_kg, 4)),
    el("td", { class: "num" }, fmt(x.loading_absolute_cm3stp_g)),
    el("td", { class: "num" }, fmt(x.enthalpy_kj_mol)),
    el("td", { class: x.status === "success" ? "status-ok" : "status-bad" }, x.status === "success" ? "✓ success" : "✕ failed"))));

  const points = r.isotherm;
  const multi = points.length > 1;
  show("chart-block", multi);
  show("tiles", !multi && r.runs.length === 1);
  if (multi) { drawChart(points, r); setView("chart"); }
  else { show("table-view"); renderTiles(r.runs[0]); }

  $("dl-json").href = `/api/jobs/${job.id}/files/job.json`;
  $("dl-png").href = `/api/jobs/${job.id}/files/isotherm.png`;
  show("dl-png", Boolean(r.isotherm_file));
  $("jobdir").textContent = `Files: ${r.job_dir}`;
  show("step-results");
  $("step-results").scrollIntoView({ behavior: "smooth", block: "start" });
}

function renderTiles(run) {
  const tile = (label, value, unit, err) => el("div", { class: "tile" },
    el("div", { class: "label" }, label),
    el("div", { class: "value" }, value, el("span", { class: "unit" }, unit)),
    el("div", { class: "err" }, err ?? ""));
  $("tiles").replaceChildren(
    tile(`Absolute uptake at ${fmtP(run.requested_pressure_pa)} bar`, fmt(run.loading_absolute_mol_kg, 4), "mol/kg", run.loading_absolute_mol_kg_err != null ? `± ${fmt(run.loading_absolute_mol_kg_err, 4)}` : ""),
    tile("Excess uptake", fmt(run.loading_excess_mol_kg, 4), "mol/kg"),
    tile("Volumetric", fmt(run.loading_absolute_cm3stp_g), "cm³(STP)/g"),
    tile("Heat of adsorption", fmt(run.enthalpy_kj_mol), "kJ/mol", run.enthalpy_kj_mol_err != null ? `± ${fmt(run.enthalpy_kj_mol_err)}` : ""));
}

function setView(view) {
  document.querySelectorAll(".tabs button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.view === view)));
  show("chart-view", view === "chart");
  show("table-view", view === "table");
}

// ---------- isotherm chart (SVG, no dependencies) ----------
function niceTicks(max, count = 5) {
  if (!(max > 0)) return [0, 1];
  const raw = max / count, mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw);
  const ticks = [];
  for (let v = 0; v <= max + step * 1e-9; v += step) ticks.push(+v.toPrecision(10));
  if (ticks[ticks.length - 1] < max) ticks.push(+(ticks[ticks.length - 1] + step).toPrecision(10));
  return ticks;
}

function drawChart(points, result) {
  const NS = "http://www.w3.org/2000/svg";
  const svgEl = (tag, attrs = {}) => { const n = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v); return n; };
  const W = 760, H = 380, m = { top: 34, right: 24, bottom: 48, left: 64 };
  const xs = points.map((p) => p.pressure_bar), ys = points.map((p) => p.uptake_mol_kg + (p.uptake_err || 0));
  const xTicks = niceTicks(Math.max(...xs)), yTicks = niceTicks(Math.max(...ys));
  const xMax = xTicks.at(-1), yMax = yTicks.at(-1);
  const X = (v) => m.left + (v / xMax) * (W - m.left - m.right);
  const Y = (v) => H - m.bottom - (v / yMax) * (H - m.top - m.bottom);

  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, role: "img",
    "aria-label": `${result.config.molecule} adsorption isotherm in ${result.framework}: absolute loading versus pressure` });
  const title = svgEl("text", { x: m.left, y: 18, class: "title" });
  title.textContent = `${result.config.molecule} in ${result.framework} at ${result.config.temperature_k} K`;
  svg.append(title);

  for (const t of yTicks) {
    svg.append(svgEl("line", { x1: m.left, x2: W - m.right, y1: Y(t), y2: Y(t), stroke: t === 0 ? "var(--axis)" : "var(--grid)", "stroke-width": 1 }));
    const label = svgEl("text", { x: m.left - 8, y: Y(t) + 4, "text-anchor": "end" });
    label.textContent = +t.toPrecision(4);
    svg.append(label);
  }
  for (const t of xTicks) {
    const label = svgEl("text", { x: X(t), y: H - m.bottom + 18, "text-anchor": "middle" });
    label.textContent = +t.toPrecision(4);
    svg.append(label);
  }
  svg.append(svgEl("line", { x1: m.left, x2: m.left, y1: m.top, y2: H - m.bottom, stroke: "var(--axis)" }));
  const xl = svgEl("text", { x: (m.left + W - m.right) / 2, y: H - 10, "text-anchor": "middle", class: "axis-label" });
  xl.textContent = "Pressure (bar)";
  const yl = svgEl("text", { x: -(m.top + H - m.bottom) / 2, y: 16, transform: "rotate(-90)", "text-anchor": "middle", class: "axis-label" });
  yl.textContent = "Absolute loading (mol/kg)";
  svg.append(xl, yl);

  // error bars, line, markers
  for (const p of points) {
    if (!p.uptake_err) continue;
    const x = X(p.pressure_bar);
    const lo = Y(Math.max(0, p.uptake_mol_kg - p.uptake_err)), hi = Y(p.uptake_mol_kg + p.uptake_err);
    svg.append(svgEl("path", { d: `M${x},${lo}V${hi}M${x - 4},${lo}H${x + 4}M${x - 4},${hi}H${x + 4}`, stroke: "var(--series-1)", "stroke-width": 1, opacity: 0.55, fill: "none" }));
  }
  svg.append(svgEl("polyline", { points: points.map((p) => `${X(p.pressure_bar)},${Y(p.uptake_mol_kg)}`).join(" "),
    fill: "none", stroke: "var(--series-1)", "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }));
  for (const p of points) svg.append(svgEl("circle", { cx: X(p.pressure_bar), cy: Y(p.uptake_mol_kg), r: 4.5, fill: "var(--series-1)", stroke: "var(--surface-1)", "stroke-width": 2 }));

  // crosshair + tooltip
  const cross = svgEl("line", { y1: m.top, y2: H - m.bottom, stroke: "var(--muted)", "stroke-width": 1, "stroke-dasharray": "3 3", visibility: "hidden" });
  const halo = svgEl("circle", { r: 7, fill: "none", stroke: "var(--series-1)", "stroke-width": 2, visibility: "hidden" });
  const hit = svgEl("rect", { x: m.left, y: m.top, width: W - m.left - m.right, height: H - m.top - m.bottom, fill: "transparent", tabindex: 0 });
  svg.append(cross, halo, hit);

  const tooltip = $("tooltip"), runsByP = new Map(result.runs.map((r) => [r.requested_pressure_pa, r]));
  let focusIndex = -1;
  const showPoint = (i) => {
    focusIndex = i;
    const p = points[i], run = runsByP.get(p.pressure_pa) || {};
    const x = X(p.pressure_bar), y = Y(p.uptake_mol_kg);
    cross.setAttribute("x1", x); cross.setAttribute("x2", x); cross.setAttribute("visibility", "visible");
    halo.setAttribute("cx", x); halo.setAttribute("cy", y); halo.setAttribute("visibility", "visible");
    const row = (label, value) => el("div", { class: "tt-row" }, el("span", {}, label), el("strong", {}, value));
    tooltip.replaceChildren(
      el("div", { class: "tt-head" }, `${fmtP(p.pressure_pa)} bar`),
      el("div", { class: "tt-row" }, el("span", {}, el("span", { class: "key" }), "Absolute"), el("strong", {}, `${fmt(p.uptake_mol_kg, 4)} ± ${fmt(p.uptake_err, 4)}`)),
      row("Excess", `${fmt(run.loading_excess_mol_kg, 4)} mol/kg`),
      row("ΔH ads", `${fmt(run.enthalpy_kj_mol)} kJ/mol`));
    tooltip.classList.remove("hidden");
    const box = svg.getBoundingClientRect(), scale = box.width / W;
    const left = x * scale + 14, tipW = tooltip.offsetWidth;
    tooltip.style.left = `${left + tipW > box.width ? x * scale - tipW - 14 : left}px`;
    tooltip.style.top = `${Math.max(0, y * scale - 20)}px`;
  };
  const hide = () => { cross.setAttribute("visibility", "hidden"); halo.setAttribute("visibility", "hidden"); tooltip.classList.add("hidden"); };
  hit.addEventListener("pointermove", (e) => {
    const box = svg.getBoundingClientRect(), xv = ((e.clientX - box.left) / box.width) * W;
    let best = 0;
    points.forEach((p, i) => { if (Math.abs(X(p.pressure_bar) - xv) < Math.abs(X(points[best].pressure_bar) - xv)) best = i; });
    showPoint(best);
  });
  hit.addEventListener("pointerleave", hide);
  hit.addEventListener("blur", hide);
  hit.addEventListener("keydown", (e) => {
    if (e.key === "ArrowRight") showPoint(Math.min(points.length - 1, focusIndex + 1));
    else if (e.key === "ArrowLeft") showPoint(Math.max(0, focusIndex < 0 ? 0 : focusIndex - 1));
    else return;
    e.preventDefault();
  });
  $("chart").replaceChildren(svg);
}

// ---------- wiring ----------
$("search-form").addEventListener("submit", onSearch);
$("query").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) onSearch(e); });
$("run-btn").addEventListener("click", onRun);
$("again-btn").addEventListener("click", () => {
  ["step-review", "step-progress", "step-results"].forEach((id) => show(id, false));
  showError(""); $("query").select(); window.scrollTo({ top: 0, behavior: "smooth" });
});
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => setView(b.dataset.view)));
renderExamples();
loadStatus();
