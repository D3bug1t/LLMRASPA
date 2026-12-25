"use strict";

const $ = (id) => document.getElementById(id);
const EXAMPLES = [
  "CO2 adsorption isotherm at 298 K on a high surface area MOF, 5 points up to 1 bar, 2000 cycles after 500 initialization cycles",
  "GCMC of CO2 at 298 K and 1 bar on a high surface area microporous MOF, 3000 cycles after 1000 initialization cycles",
  "Methane uptake in hMOF-0 at 25 C at 1, 5 and 10 bar, 2000 cycles after 500 initialization cycles",
];
const DEFAULTS = { molecule: "CO2", temperature_k: 298, cycles: 25000, init_cycles: 5000 };

let state = { query: "", intent: null, candidates: [], selected: null, jobId: null, structure: null, preflightErrors: 0 };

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

// ---------- step 1: upload (optional) ----------
async function onUpload() {
  const file = $("cif-file").files[0];
  if (!file) return;
  showError("");
  $("upload-status").textContent = `Uploading ${file.name} and computing its helium void fraction with RASPA… (about a minute)`;
  try {
    const cif = await file.text();
    state.structure = await api("/api/structures", { method: "POST", body: JSON.stringify({ filename: file.name, cif }) });
    renderUpload();
  } catch (err) {
    state.structure = null;
    $("upload-status").textContent = "";
    showError(`Upload failed: ${err.message}`);
  } finally {
    $("cif-file").value = "";
  }
}
function renderUpload() {
  const s = state.structure;
  if (!s) { $("upload-status").replaceChildren("Optional. Otherwise MOFs are found in MOFdb."); return; }
  const remove = el("button", { type: "button", class: "x", "aria-label": "Stop using this structure",
    onclick: () => { state.structure = null; renderUpload(); } }, "×");
  $("upload-status").replaceChildren(el("span", { class: "chip" },
    `Using ${s.name}: ${s.atoms} atoms (${s.elements.join(", ")}), void fraction ${fmt(s.void_fraction, 3)}`, remove));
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
    const data = await api("/api/search", { method: "POST", body: JSON.stringify({ query, structure_id: state.structure?.id ?? null }) });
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
  $("f-charges").value = sim.charge_method ?? "auto";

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
  show("preflight", false);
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
  runPreflight();
}

let preflightTimer = null;
function schedulePreflight() { clearTimeout(preflightTimer); preflightTimer = setTimeout(runPreflight, 400); }

const ICON = { ok: "✓", info: "i", warn: "!", error: "✕" };
async function runPreflight() {
  if (!state.selected) return;
  $("run-btn").disabled = true;
  let intent;
  try { intent = editedIntent(); } catch (err) { $("run-hint").textContent = err.message; return; }
  $("run-hint").textContent = "Checking the setup…";
  try {
    const res = await api("/api/preflight", { method: "POST",
      body: JSON.stringify({ intent, mof: state.selected, structure_id: state.structure?.id ?? null }) });
    const pf = res.preflight;
    state.preflightErrors = pf.errors;
    $("checks").replaceChildren(...pf.checks.map((c) => el("li", { class: c.level },
      el("span", { class: "icon", "aria-label": c.level }, ICON[c.level] ?? "·"),
      el("div", {}, el("div", { class: "title" }, c.title), c.detail ? el("div", { class: "detail" }, c.detail) : ""))));
    $("preflight-summary").textContent = pf.errors ? `(${pf.errors} error${pf.errors > 1 ? "s" : ""}, ${pf.warnings} warning${pf.warnings === 1 ? "" : "s"})`
      : pf.warnings ? `(passed with ${pf.warnings} warning${pf.warnings === 1 ? "" : "s"})` : "(all passed)";
    $("input-preview").textContent = res.input_preview;
    show("preflight");
    show("override-row", pf.errors > 0);
    $("override").checked = false;
    updateRunButton();
  } catch (err) {
    state.preflightErrors = 1;
    $("checks").replaceChildren(el("li", { class: "error" }, el("span", { class: "icon" }, "✕"), el("div", { class: "title" }, err.message)));
    $("preflight-summary").textContent = "";
    show("preflight");
    show("override-row", false);
    $("run-hint").textContent = "Fix the problem above to continue.";
  }
}
function updateRunButton() {
  const blocked = state.preflightErrors > 0 && !$("override").checked;
  $("run-btn").disabled = !state.selected || blocked;
  $("run-hint").textContent = blocked ? "The pre-flight check found errors. Fix them, or tick “Run anyway”."
    : `Ready to simulate ${state.selected}.`;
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
  sim.charge_method = $("f-charges").value === "auto" ? null : $("f-charges").value;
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
    const { id } = await api("/api/jobs", { method: "POST", body: JSON.stringify({ query: state.query, intent, mof: state.selected, structure_id: state.structure?.id ?? null, force: $("override").checked }) });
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
  const frac = job.fraction || 0;
  bar.setAttribute("aria-valuemax", 100);
  bar.setAttribute("aria-valuenow", Math.round(100 * frac));
  bar.classList.toggle("indeterminate", job.status === "queued" || (job.status === "running" && frac === 0));
  $("progress-fill").style.width = frac ? `${100 * frac}%` : "";
  $("progress-title").textContent = job.status === "queued" ? "Queued" : `Running RASPA on ${job.framework}`;
  const eta = job.eta_s == null ? "" : job.eta_s < 60 ? ` · about ${Math.max(5, Math.round(job.eta_s / 5) * 5)} s left` : ` · about ${Math.round(job.eta_s / 60)} min left`;
  $("progress-text").textContent = job.status === "queued"
    ? "Waiting for the previous simulation to finish…"
    : frac === 0 ? `Starting RASPA (setup and charge equilibration)… ${job.elapsed_s ? `${job.elapsed_s} s` : ""}${job.elapsed_s > 90 ? " · setup is taking unusually long; cancel if the structure may be faulty" : ""}`
    : `${Math.round(100 * frac)}% of the Monte Carlo cycles done${eta} · ${job.done} of ${job.total} pressure point${job.total > 1 ? "s" : ""} finished`;

  if (job.status === "running" || job.status === "queued") { setTimeout(() => poll(id), 1500); return; }
  show("step-progress", false);
  $("run-btn").disabled = false;
  if (job.status === "failed") { showError(`Simulation failed: ${job.error}`); return; }
  if (job.status === "cancelled") { showError(`Simulation cancelled. ${job.error ?? ""}`); return; }
  renderResults(job);
}

// ---------- step 4: results ----------
function renderResults(job) {
  const r = job.result, cfg = r.config;
  $("summary").textContent = `${r.framework} · ${cfg.molecule} at ${cfg.temperature_k} K · ${cfg.cycles.toLocaleString()} cycles after ${cfg.init_cycles.toLocaleString()} · ${cfg.unit_cells.join("×")} unit cells · ${cfg.forcefield} · finished in ${r.elapsed_s} s`;

  const conv = r.convergence || {};
  const convLabel = { converged: "Converged", noisy: "Noisy averages", unconverged: "Not converged", unknown: "Convergence unknown" };
  const badges = [el("span", { class: `badge ${conv.status}` }, convLabel[conv.status] ?? conv.status)];
  const pf = r.preflight || {};
  if (pf.warnings) badges.push(el("span", { class: "badge noisy" }, `${pf.warnings} pre-flight warning${pf.warnings > 1 ? "s" : ""}`));
  if (r.benchmark?.mean_abs_percent_diff != null) badges.push(el("span", { class: "badge" }, `Δ vs published: ${fmt(r.benchmark.mean_abs_percent_diff, 0)}%`));
  $("badges").replaceChildren(...badges);

  const notes = [];
  if (conv.suggested_cycles) notes.push(`To bring every point's 95% confidence interval within ±10%, rerun with about ${conv.suggested_cycles.toLocaleString()} production cycles.`);
  if (cfg.charge_method === "eqeq") notes.push(`Framework charges from EQeq (the hMOF database's scheme). For publication-grade CO2 numbers, DFT-derived charges (DDEC, REPEAT) in the CIF are more accurate.`);
  if (cfg.charge_method === "qeq") notes.push("Framework charges from RASPA's Qeq, which tends to underestimate them; CO2 uptake may be low. Choose EQeq or CIF charges if available.");
  if (cfg.charge_method === "none" && ["CO2", "N2", "O2"].includes(cfg.molecule)) notes.push("Framework electrostatics are off, so uptake of this quadrupolar gas is underestimated.");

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
    el("td", { title: x.convergence?.message ?? "" }, el("span", { class: `badge ${x.convergence?.status ?? "unknown"}` },
      x.convergence?.relative_error != null ? `±${(100 * x.convergence.relative_error).toFixed(1)}%` : (x.convergence?.status ?? "?"))),
    el("td", {}, sparkline(x.running_avg_mol_kg || [])),
    el("td", { class: x.status === "success" ? "status-ok" : "status-bad" }, x.status === "success" ? "✓ success" : "✕ failed"))));

  const points = r.isotherm;
  const multi = points.length > 1;
  show("chart-block", multi);
  show("tiles", !multi && r.runs.length === 1);
  const ref = r.benchmark?.reference ?? (r.references || [])[0] ?? null;
  if (multi) { drawChart(points, r, ref); setView("chart"); }
  else { show("table-view"); renderTiles(r.runs[0]); }

  renderBenchmark(r);
  $("methods-text").textContent = r.methods || "";
  $("methods-refs").replaceChildren(...(r.references_cited || []).map((t) => el("li", {}, t)));
  $("dl-bundle").href = `/api/jobs/${job.id}/bundle.zip`;
  $("dl-json").href = `/api/jobs/${job.id}/files/job.json`;
  $("dl-png").href = `/api/jobs/${job.id}/files/isotherm.png`;
  show("dl-png", Boolean(r.isotherm_file));
  $("jobdir").textContent = `Files: ${r.job_dir}`;
  show("step-results");
  $("step-results").scrollIntoView({ behavior: "smooth", block: "start" });
}

function sparkline(series) {
  const NS = "http://www.w3.org/2000/svg", W = 90, H = 22;
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("width", W); svg.setAttribute("height", H); svg.setAttribute("class", "spark");
  if (series.length < 2) return svg;
  const xs = series.map((p) => p[0]), ys = series.map((p) => p[1]);
  const x0 = Math.min(...xs), x1 = Math.max(...xs), lo = Math.min(...ys), hi = Math.max(...ys);
  const pad = (hi - lo) * 0.1 || Math.abs(hi) * 0.05 || 1;
  const X = (v) => 2 + ((v - x0) / (x1 - x0 || 1)) * (W - 4);
  const Y = (v) => H - 2 - ((v - (lo - pad)) / (hi - lo + 2 * pad)) * (H - 4);
  const line = document.createElementNS(NS, "polyline");
  line.setAttribute("points", series.map((p) => `${X(p[0])},${Y(p[1])}`).join(" "));
  line.setAttribute("fill", "none"); line.setAttribute("stroke", "var(--series-1)"); line.setAttribute("stroke-width", "1.5");
  svg.append(line);
  const title = document.createElementNS(NS, "title");
  title.textContent = `Running average: ${fmt(ys[0], 4)} → ${fmt(ys.at(-1), 4)} mol/kg over cycles ${x0}–${x1}`;
  svg.append(title);
  return svg;
}

function renderBenchmark(r) {
  const box = $("benchmark");
  const b = r.benchmark, refs = r.references || [];
  if (!refs.length) {
    box.replaceChildren(el("h3", {}, "Published data"), el("div", { class: "why" },
      r.candidate?.source === "upload" ? "No published isotherm is available for an uploaded structure."
        : `MOFdb has no published ${r.config.molecule} isotherm for ${r.framework} at ${r.config.temperature_k} K to compare against.`));
    show("benchmark"); return;
  }
  const ref = b.reference;
  const link = ref.doi ? el("a", { href: `https://doi.org/${ref.doi}`, target: "_blank", rel: "noopener" }, ref.doi) : "unknown source";
  const parts = [el("h3", {}, "Comparison with published simulation")];
  if (b.mean_abs_percent_diff != null) {
    parts.push(el("div", {}, el("span", { class: "big" }, `${fmt(b.mean_abs_percent_diff, 0)}%`),
      ` mean absolute difference over ${b.comparisons.length} pressure${b.comparisons.length > 1 ? "s" : ""} (reference: `, link, ")"));
  } else {
    parts.push(el("div", {}, "Reference isotherm shown on the chart; its pressure range doesn't overlap these points (", link, ")."));
  }
  const why = [];
  if (ref.method) why.push(`The reference used ${ref.method}; this run used ${r.config.forcefield} with ${({ eqeq: "EQeq charges", qeq: "Qeq charges", cif: "CIF charges", none: "no charges" })[r.config.charge_method]}.`);
  why.push("Differences of tens of percent are typical between force fields and charge schemes. Large gaps are a cue to check the model, not proof of an error.");
  if (b.other_references) why.push(`${b.other_references} more matching reference isotherm(s) in job.json.`);
  parts.push(el("div", { class: "why" }, why.join(" ")));
  box.replaceChildren(...parts);
  show("benchmark");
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

function drawChart(points, result, ref) {
  const NS = "http://www.w3.org/2000/svg";
  const svgEl = (tag, attrs = {}) => { const n = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v); return n; };
  const W = 760, H = 380, m = { top: 34, right: 24, bottom: 48, left: 64 };
  const xMaxOurs = Math.max(...points.map((p) => p.pressure_bar));
  const refPts = ref ? ref.points.filter((p) => p.pressure_bar <= xMaxOurs * 1.05) : [];
  const xs = points.map((p) => p.pressure_bar).concat(refPts.map((p) => p.pressure_bar));
  const ys = points.map((p) => p.uptake_mol_kg + (p.uptake_err || 0)).concat(refPts.map((p) => p.uptake_mol_kg));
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

  // reference series (published), drawn first so our data sits on top; squares = secondary encoding
  if (refPts.length) {
    if (refPts.length > 1) svg.append(svgEl("polyline", { points: refPts.map((p) => `${X(p.pressure_bar)},${Y(p.uptake_mol_kg)}`).join(" "),
      fill: "none", stroke: "var(--series-2)", "stroke-width": 2, "stroke-dasharray": "6 4", "stroke-linejoin": "round" }));
    for (const p of refPts) svg.append(svgEl("rect", { x: X(p.pressure_bar) - 4.5, y: Y(p.uptake_mol_kg) - 4.5, width: 9, height: 9, rx: 1.5,
      fill: "var(--series-2)", stroke: "var(--surface-1)", "stroke-width": 2 }));
  }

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

  const refAt = (pb) => {
    if (!ref) return null;
    const pts = ref.points;
    for (let i = 0; i + 1 < pts.length; i++) if (pts[i].pressure_bar <= pb && pb <= pts[i + 1].pressure_bar)
      return pts[i].uptake_mol_kg + (pb - pts[i].pressure_bar) / ((pts[i + 1].pressure_bar - pts[i].pressure_bar) || 1) * (pts[i + 1].uptake_mol_kg - pts[i].uptake_mol_kg);
    const hit = pts.find((q) => Math.abs(q.pressure_bar - pb) < 1e-9);
    return hit ? hit.uptake_mol_kg : null;
  };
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
      ...(refAt(p.pressure_bar) != null ? [el("div", { class: "tt-row" }, el("span", {}, el("span", { class: "key ref" }), "Published"), el("strong", {}, fmt(refAt(p.pressure_bar), 4)))] : []),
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
  const legend = el("div", { class: "legend" });
  const sw = (color, dashed) => { const s = el("span", { class: "swatch" }); s.style.background = dashed ? `repeating-linear-gradient(90deg, ${color} 0 6px, transparent 6px 10px)` : color; return s; };
  legend.append(el("span", {}, sw("var(--series-1)"), `This run (${result.config.forcefield})`));
  if (refPts.length) legend.append(el("span", {}, sw("var(--series-2)", true), `Published${ref.doi ? ` (${ref.doi})` : ""}`));
  $("chart").replaceChildren(...(refPts.length ? [legend] : []), svg);
}

// ---------- wiring ----------
$("search-form").addEventListener("submit", onSearch);
$("query").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) onSearch(e); });
$("run-btn").addEventListener("click", onRun);
$("cif-file").addEventListener("change", onUpload);
$("cancel-btn").addEventListener("click", async () => {
  if (!state.jobId) return;
  $("cancel-btn").disabled = true;
  try { await api(`/api/jobs/${state.jobId}/cancel`, { method: "POST" }); $("progress-text").textContent = "Cancelling…"; }
  catch (err) { showError(err.message); } finally { setTimeout(() => { $("cancel-btn").disabled = false; }, 3000); }
});
$("override").addEventListener("change", updateRunButton);
["f-molecule", "f-temp", "f-pressures", "f-cycles", "f-init"].forEach((id) => $(id).addEventListener("input", schedulePreflight));
$("f-charges").addEventListener("change", runPreflight);
$("copy-methods").addEventListener("click", async () => {
  const refs = [...$("methods-refs").children].map((li, i) => `${i + 1}. ${li.textContent}`).join("\n");
  await navigator.clipboard.writeText(`${$("methods-text").textContent}\n\nReferences\n${refs}`);
  $("copy-methods").textContent = "Copied"; setTimeout(() => { $("copy-methods").textContent = "Copy"; }, 1500);
});
$("again-btn").addEventListener("click", () => {
  ["step-review", "step-progress", "step-results"].forEach((id) => show(id, false));
  showError(""); $("query").select(); window.scrollTo({ top: 0, behavior: "smooth" });
});
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => setView(b.dataset.view)));
renderExamples();
loadStatus();
