"use strict";

const COLORS = ["#f1c21b", "#ff832b", "#fa4d56", "#520408", "#697077"];
const NO_DATA = 4;
const LOOP_MS = 2500;
const DOT_ZOOM = 15;
const ESRI = {
  url: "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}",
  options: { maxNativeZoom: 16, maxZoom: 18, attribution: "Tiles &copy; Esri" },
};

const $ = (id) => document.getElementById(id);
const state = {
  params: { w_ramp: 70, w_bus: 20, w_subway: 10, target_ramps: 8, bus_radius_m: 175, subway_radius_m: 150, agg_mode: "mean" },
  config: null,
  result: null,
  layers: [],
  selected: null,
  opacity: 0.7,
  loopTimer: null,
  loopIndex: 0,
  scoreSeq: 0,
  dotSeq: 0,
};

const map = L.map("map", { preferCanvas: true, zoomControl: false }).setView([40.7128, -73.94], 11);
L.control.zoom({ position: "topleft" }).addTo(map);
const dotLayer = L.layerGroup();

function setStatus(text, isError = false) {
  $("status").textContent = text;
  $("status").classList.toggle("error", isError);
}

async function api(path, body, method = body ? "POST" : "GET") {
  const response = await fetch(path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) {
    const detail = (await response.json().catch(() => ({}))).detail;
    throw new Error(typeof detail === "string" ? detail : `${path} returned ${response.status}`);
  }
  return response.json();
}

/* ---------- Basemap ---------- */
function addBasemap(key) {
  if (!key) {
    L.tileLayer(ESRI.url, ESRI.options).addTo(map);
    return;
  }
  const carto = L.tileLayer(`https://basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}.png?key=${encodeURIComponent(key)}`, {
    maxZoom: 18, attribution: "&copy; OpenStreetMap contributors, &copy; CARTO",
  }).addTo(map);
  let failures = 0;
  carto.on("tileerror", () => {
    if (++failures === 4) {
      map.removeLayer(carto);
      L.tileLayer(ESRI.url, ESRI.options).addTo(map);
    }
  });
}

/* ---------- Controls ---------- */
function buildSliders() {
  document.querySelectorAll(".slider[data-key]").forEach((box) => {
    const { key, label, min, max, step } = box.dataset;
    box.innerHTML = `<label for="s-${key}"><span>${label}</span><output id="o-${key}"></output></label>
      <input type="range" id="s-${key}" min="${min}" max="${max}" step="${step}">`;
    $(`s-${key}`).addEventListener("input", (event) => {
      stopLoop();
      state.params[key] = Number(event.target.value);
      syncControls();
      scheduleScore();
    });
  });
}

function syncControls() {
  const p = state.params;
  document.querySelectorAll(".slider[data-key]").forEach((box) => {
    const key = box.dataset.key;
    const input = $(`s-${key}`);
    input.value = p[key];
    input.style.setProperty("--fill", `${((p[key] - input.min) / (input.max - input.min)) * 100}%`);
    $(`o-${key}`).textContent = p[key];
  });
  const total = p.w_ramp + p.w_bus + p.w_subway;
  $("weight-note").textContent = total
    ? `Scaled to 100: ${[p.w_ramp, p.w_bus, p.w_subway].map((w) => Math.round((w / total) * 100)).join(" / ")}`
    : "All weights are zero, so every scored cell is 0.";
  document.querySelectorAll("[data-agg]").forEach((b) => b.setAttribute("aria-pressed", b.dataset.agg === p.agg_mode));
  const active = state.config?.presets.find((preset) =>
    Object.entries(preset.params).every(([k, v]) => k === "agg_mode" || p[k] === v));
  document.querySelectorAll("#presets .preset").forEach((b) => b.setAttribute("aria-pressed", b.textContent === active?.name));
}

function applyPreset(preset) {
  state.params = { ...preset.params, agg_mode: state.params.agg_mode };
  syncControls();
  return score();
}

function stopLoop() {
  clearInterval(state.loopTimer);
  state.loopTimer = null;
  $("loop").textContent = "Play loop";
  $("loop").setAttribute("aria-pressed", "false");
}

function toggleLoop() {
  if (state.loopTimer) return stopLoop();
  const step = () => {
    const presets = state.config.presets;
    const preset = presets[state.loopIndex++ % presets.length];
    applyPreset(preset);
    setStatus(`Looping: ${preset.name}`);
  };
  state.loopTimer = setInterval(step, LOOP_MS);
  $("loop").textContent = "Pause loop";
  $("loop").setAttribute("aria-pressed", "true");
  step();
}

/* ---------- Scoring ---------- */
let debounce;
function scheduleScore() {
  clearTimeout(debounce);
  debounce = setTimeout(score, 150);
}

async function score() {
  const seq = ++state.scoreSeq;
  const started = performance.now();
  try {
    const result = await api("/api/score", state.params);
    if (seq !== state.scoreSeq) return; // a newer request has superseded this one
    state.result = result;
    paint();
    const s = result.summary;
    $("sum-mean").textContent = s.citywide_mean.toFixed(1);
    $("sum-severe").textContent = s.severe_cell_count.toLocaleString();
    $("sum-intersections").textContent = s.intersection_count.toLocaleString();
    $("sum-ms").textContent = `${result.compute_ms.toFixed(1)} ms`;
    if (!state.loopTimer) {
      setStatus(`${s.scored_cell_count.toLocaleString()} scored cells of ${s.total_cell_count.toLocaleString()} · round trip ${Math.round(performance.now() - started)} ms`);
    }
    renderInspector();
    refreshDots();
  } catch (error) {
    setStatus(`Scoring failed: ${error.message}`, true);
  }
}

function cellStyle(index) {
  const category = state.result ? state.result.cells.category[index] : NO_DATA;
  const selected = index === state.selected;
  const dotsShown = map.hasLayer(dotLayer);
  return {
    fillColor: COLORS[category],
    // Empty cells stay fainter than scored ones; dots need a quieter background.
    fillOpacity: category === NO_DATA ? state.opacity * 0.5 : dotsShown ? Math.min(state.opacity, 0.25) : state.opacity,
    color: selected ? "#0f62fe" : "#ffffff",
    // Borders would wash out the fill while hexes are only a few pixels wide.
    weight: selected ? 3 : map.getZoom() >= 13 ? 0.5 : 0,
    opacity: selected ? 1 : Math.min(state.opacity, 0.6),
  };
}

function paint() {
  state.layers.forEach((layer, index) => layer.setStyle(cellStyle(index)));
}

/* ---------- Find a cell ---------- */
function cellIndex(query) {
  const wanted = query.trim().toLowerCase().replace(/[\s.]+/g, "-");
  const byName = state.config.names.indexOf(wanted);
  return byName >= 0 ? byName : state.layers.findIndex((l) => l.feature.properties.h3_index === wanted);
}

function goTo(index) {
  map.setView(state.layers[index].getBounds().getCenter(), 15);
  select(index);
}

function findCell(event) {
  event.preventDefault();
  const index = cellIndex($("find").value);
  if (index < 0) return setStatus("No cell on this map matches that name or ID.", true);
  setStatus(`Showing ${state.config.names[index]}`);
  goTo(index);
}

/* ---------- Saved settings and profiles ---------- */
function renderPresets() {
  $("presets").replaceChildren(...state.config.presets.map((preset, index) => {
    const line = document.createElement("div");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "preset";
    button.textContent = preset.name;
    button.addEventListener("click", () => {
      stopLoop();
      state.loopIndex = index + 1;
      applyPreset(preset);
    });
    line.append(button);
    if (preset.custom) {
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "close";
      remove.textContent = "×";
      remove.setAttribute("aria-label", `Delete profile ${preset.name}`);
      remove.addEventListener("click", () => {
        if (!window.confirm(`Delete the profile "${preset.name}"?`)) return;
        changeProfiles(api(`/api/profiles?name=${encodeURIComponent(preset.name)}`, null, "DELETE"), "Profile deleted");
      });
      line.append(remove);
    }
    return line;
  }));
  syncControls();
}

async function changeProfiles(request, message) {
  try {
    state.config.presets = (await request).presets;
    renderPresets();
    setStatus(message);
    return true;
  } catch (error) {
    setStatus(error.message, true);
    return false;
  }
}

async function saveProfile(event) {
  event.preventDefault();
  stopLoop();
  const name = $("profile-name").value.trim();
  if (!name) return setStatus("Type a name for the profile first.", true);
  const exists = state.config.presets.some((p) => p.custom && p.name === name);
  if (exists && !window.confirm(`Replace the saved profile "${name}"?`)) return;
  if (await changeProfiles(api("/api/profiles", { name, params: state.params }, "PUT"), `Saved profile ${name}`)) {
    $("profile-name").value = "";
  }
}

async function saveDefault(keep) {
  try {
    await api("/api/settings/default", keep ? state.params : null, keep ? "PUT" : "DELETE");
    setStatus(keep ? "These settings will load at startup." : "Factory settings will load at startup.");
  } catch (error) {
    setStatus(error.message, true);
  }
}

/* ---------- Inspector ---------- */
function select(index) {
  const previous = state.selected;
  state.selected = index;
  if (previous !== null) state.layers[previous].setStyle(cellStyle(previous));
  if (index !== null) {
    state.layers[index].setStyle(cellStyle(index));
    state.layers[index].bringToFront();
  }
  $("inspector").classList.toggle("open", index !== null);
  $("inspector").inert = index === null;
  renderInspector();
}

function renderInspector() {
  const i = state.selected;
  if (i === null || !state.result) return;
  const cells = state.result.cells;
  const props = state.layers[i].feature.properties;
  const empty = cells.count[i] === 0;
  const category = cells.category[i];

  $("i-name").textContent = state.config.names[i];
  $("i-h3").textContent = props.h3_index;
  $("i-borough").textContent = props.borough;
  $("i-score").textContent = empty ? "–" : cells.score[i].toFixed(1);
  $("i-tag").textContent = state.config.categories[category];
  $("i-tag").style.background = COLORS[category];
  $("i-tag").style.color = category < 3 ? "#161616" : "#ffffff";
  $("i-count").textContent = cells.count[i];
  $("i-ramps").textContent = empty ? "–" : cells.avg_ramps[i].toFixed(1);
  $("i-midblock").textContent = cells.midblock_count[i];
  $("i-max").textContent = empty ? "–" : cells.max_score[i].toFixed(1);

  const p = state.params;
  const total = p.w_ramp + p.w_bus + p.w_subway || 1;
  const of = (n) => `${n} of ${cells.count[i]} intersection${cells.count[i] === 1 ? "" : "s"}`;
  const parts = [
    ["Curb ramp scarcity", cells.ramp_pts[i], (p.w_ramp / total) * 100, ""],
    ["No step-free transit in reach", cells.transit_pts[i], (p.w_bus / total) * 100,
      `${of(cells.no_transit_count[i])} more than ${p.bus_radius_m} m from any bus stop, accessible station or ferry landing`],
    ["Near non-ADA subway", cells.subway_pts[i], (p.w_subway / total) * 100,
      `${of(cells.subway_near_count[i])} within ${p.subway_radius_m} m of a non-ADA station`],
  ];
  $("i-bars").innerHTML = empty ? "" : parts.map(([label, points, weight, detail]) => `
    <div class="bar">
      <p><span>${label}</span><span>${points.toFixed(1)} of ${weight.toFixed(1)}</span></p>
      <div role="img" aria-label="${label}: ${points.toFixed(1)} of ${weight.toFixed(1)} points"><i style="width:${weight ? (points / weight) * 100 : 0}%"></i></div>
      ${detail ? `<p class="helper">${detail}</p>` : ""}
    </div>`).join("");

  const how = {
    mean: "Cell = mean of its intersection scores.",
    max: "Cell = its worst intersection.",
    p75: "Cell = 75th percentile of its intersection scores.",
  }[p.agg_mode];
  $("i-formula").textContent = empty
    ? "No curb ramp records in this cell, so it is not scored."
    : `${state.result.formula}\n\n${how}\n${parts.map((part) => part[1].toFixed(1)).join(" + ")} = ${cells.score[i].toFixed(1)}`;
}

/* ---------- Intersection dots ---------- */
async function refreshDots() {
  const wanted = $("dots").checked;
  const visible = wanted && map.getZoom() >= DOT_ZOOM;
  const seq = ++state.dotSeq;
  $("dots-note").textContent = wanted && !visible ? `Zoom in to ${DOT_ZOOM} or closer to see dots.` : "";
  if (!visible) {
    if (map.hasLayer(dotLayer)) {
      map.removeLayer(dotLayer);
      paint();
    }
    return;
  }
  const b = map.getBounds();
  try {
    const data = await api("/api/intersections", {
      ...state.params, south: b.getSouth(), west: b.getWest(), north: b.getNorth(), east: b.getEast(),
    });
    if (seq !== state.dotSeq) return;
    dotLayer.clearLayers();
    if (!map.hasLayer(dotLayer)) dotLayer.addTo(map);
    paint();
    data.points.forEach(([lat, lon, value, ramps, stepfree, subway, midblock]) => {
      const category = value < 25 ? 0 : value < 50 ? 1 : value < 75 ? 2 : 3;
      L.circleMarker([lat, lon], { radius: 5, fillColor: COLORS[category], fillOpacity: 1, color: "#fff", weight: 2 })
        .bindTooltip(`Score ${value} · ${ramps} ramps${midblock ? " (mid-block)" : ""} · step-free transit ${stepfree} m · non-ADA subway ${subway} m`)
        .addTo(dotLayer);
    });
    if (data.total > data.points.length) {
      $("dots-note").textContent = `Showing ${data.points.length.toLocaleString()} of ${data.total.toLocaleString()}; zoom in for the rest.`;
    }
  } catch (error) {
    setStatus(`Could not load dots: ${error.message}`, true);
  }
}

/* ---------- Transit layers (display only) ---------- */
// stopZoom: closest zoom-out level at which stops are drawn.
const TRANSIT = [
  { id: "subway", label: "Subway and SIR", stopZoom: 12 },
  { id: "bus", label: "Bus", stopZoom: 15 },
  { id: "lirr", label: "LIRR", stopZoom: 11 },
  { id: "metro_north", label: "Metro-North", stopZoom: 11 },
  { id: "nyc_ferry", label: "NYC Ferry", stopZoom: 10 },
  { id: "si_ferry", label: "Staten Island Ferry", stopZoom: 10 },
];
const ADA = {
  1: { label: "Accessible", fillColor: "#0f62fe", color: "#ffffff" },
  2: { label: "Partly accessible", fillColor: "#ffffff", color: "#0f62fe" },
  0: { label: "Not accessible", fillColor: "#ffffff", color: "#161616" },
};
const transit = {};

function text(content) {
  const span = document.createElement("span");
  span.textContent = content; // feed text is never treated as HTML
  return span;
}

function buildTransitLayer(geojson) {
  const casing = L.layerGroup();
  const lines = L.layerGroup();
  const stops = [];
  geojson.features.forEach((feature) => {
    const p = feature.properties;
    if (p.kind === "route") {
      const path = feature.geometry.coordinates.map((part) => part.map(([lon, lat]) => [lat, lon]));
      L.polyline(path, { color: "#ffffff", weight: 5, opacity: 0.9, interactive: false }).addTo(casing);
      L.polyline(path, { color: p.color, weight: 2.5, opacity: 1, interactive: false }).addTo(lines);
    } else {
      const [lon, lat] = feature.geometry.coordinates;
      const style = p.ada !== undefined ? ADA[p.ada] : { fillColor: p.color, color: "#ffffff" };
      const label = p.ada !== undefined ? `${p.name} (${p.routes}) · ${style.label}` : p.name;
      const marker = L.circleMarker([lat, lon], {
        radius: 5, weight: 2, fillOpacity: 1, fillColor: style.fillColor, color: style.color,
      }).bindTooltip(text(label));
      stops.push(marker);
    }
  });
  return { group: L.layerGroup([casing, lines]), stops, shownStops: L.layerGroup() };
}

// Only draw stops that are on screen: there are over 13,000 bus stops.
function refreshStops() {
  const bounds = map.getBounds().pad(0.1);
  TRANSIT.forEach(({ id, stopZoom }) => {
    const layer = transit[id];
    if (!layer?.on) return;
    layer.shownStops.clearLayers();
    if (map.getZoom() < stopZoom) return;
    layer.stops.forEach((marker) => bounds.contains(marker.getLatLng()) && layer.shownStops.addLayer(marker));
    layer.shownStops.eachLayer((marker) => marker.bringToFront());
  });
}

async function toggleTransit(id, on) {
  try {
    if (!transit[id]) transit[id] = buildTransitLayer(await api(`/api/transit/${id}`));
    const layer = transit[id];
    layer.on = $(`t-${id}`).checked; // the box may have changed while loading
    if (layer.on) {
      layer.group.addTo(map);
      layer.shownStops.addTo(map);
      refreshStops();
    } else {
      map.removeLayer(layer.group);
      map.removeLayer(layer.shownStops);
    }
  } catch (error) {
    $(`t-${id}`).checked = false;
    setStatus(`Could not load layer: ${error.message}`, true);
  }
}

async function buildTransitControls() {
  const { available } = await api("/api/transit");
  TRANSIT.forEach(({ id, label }) => {
    const row = document.createElement("label");
    row.className = "check";
    const box = document.createElement("input");
    box.type = "checkbox";
    box.id = `t-${id}`;
    box.disabled = !available.includes(id);
    box.addEventListener("change", () => toggleTransit(id, box.checked));
    row.append(box, text(box.disabled ? `${label} (no data)` : label));
    $("transit").append(row);
    if (id === "subway") {
      const key = document.createElement("div");
      key.className = "station-key";
      Object.values(ADA).forEach((style) => {
        const item = text(style.label);
        const dot = document.createElement("i");
        dot.style.background = style.fillColor;
        dot.style.borderColor = style.color === "#ffffff" ? style.fillColor : style.color;
        item.prepend(dot);
        key.append(item);
      });
      $("transit").append(key);
    }
  });
  map.on("moveend", refreshStops);
}

/* ---------- Sensitivity sweep ---------- */
function row(values) {
  const tr = document.createElement("tr");
  values.forEach((value) => {
    const td = document.createElement("td");
    td.append(value);
    tr.append(td);
  });
  return tr;
}

function showFlips(iteration) {
  $("flips-title").textContent = `Largest changes: ${iteration.name}`;
  const rows = iteration.top_flipped_cells.map((cell) => {
    const link = document.createElement("button");
    const index = cellIndex(cell.h3_index);
    link.textContent = state.config.names[index];
    link.title = cell.h3_index;
    link.addEventListener("click", () => {
      $("sweep-dialog").close();
      goTo(index);
    });
    return row([link, cell.borough, cell.from, cell.to, `${cell.delta > 0 ? "+" : ""}${cell.delta}`]);
  });
  if (!rows.length) rows.push(row(["No cells change category.", "", "", "", ""]));
  $("flip-rows").replaceChildren(...rows);
}

async function runSweep() {
  stopLoop();
  $("sweep").disabled = true;
  try {
    const report = await api("/api/sweep", { agg_mode: state.params.agg_mode });
    $("sweep-note").textContent = `${report.iterations.length} profiles in ${report.compute_ms} ms, compared with default weights (${state.params.agg_mode}). Saved to data/processed/sensitivity_sweep_results.json. Select a row for its changed cells.`;
    const rows = report.iterations.map((iteration) => {
      const pick = document.createElement("button");
      pick.textContent = iteration.name;
      const tr = row([pick, iteration.citywide_mean.toFixed(2), iteration.severe_cell_count, iteration.flipped_cell_count]);
      tr.dataset.name = iteration.name;
      tr.addEventListener("click", () => {
        rows.forEach((other) => other.setAttribute("aria-selected", other === tr));
        showFlips(iteration);
      });
      return tr;
    });
    $("sweep-rows").replaceChildren(...rows);
    const widest = report.iterations.reduce((a, b) => (b.flipped_cell_count > a.flipped_cell_count ? b : a));
    rows[report.iterations.indexOf(widest)].setAttribute("aria-selected", "true");
    showFlips(widest);
    $("sweep-dialog").showModal();
  } catch (error) {
    setStatus(`Sweep failed: ${error.message}`, true);
  } finally {
    $("sweep").disabled = false;
  }
}

/* ---------- Start ---------- */
async function init() {
  buildSliders();
  const [config, grid] = await Promise.all([api("/api/config"), api("/api/grid")]);
  state.config = config;
  addBasemap(config.carto_key);

  L.geoJSON(grid, {
    style: () => ({ weight: 0.5, color: "#fff", fillColor: COLORS[NO_DATA], fillOpacity: 0.25 }),
    onEachFeature: (feature, layer) => {
      const index = state.layers.push(layer) - 1;
      layer.on("click", () => select(index));
    },
  }).addTo(map);

  if (config.default) state.params = { ...config.default };
  renderPresets();
  $("find-form").addEventListener("submit", findCell);
  $("profile-form").addEventListener("submit", saveProfile);
  $("save-default").addEventListener("click", () => saveDefault(true));
  $("clear-default").addEventListener("click", () => saveDefault(false));

  $("legend").innerHTML = config.categories.map((name, i) => {
    const range = ["0–25", "25–50", "50–75", "75–100"][i];
    return `<div><i style="background:${COLORS[i]};opacity:${i === NO_DATA ? 0.4 : 1}"></i>${name}${range ? ` (${range})` : ""}</div>`;
  }).join("");

  document.querySelectorAll("[data-agg]").forEach((button) => button.addEventListener("click", () => {
    state.params.agg_mode = button.dataset.agg;
    syncControls();
    score();
  }));
  const opacity = $("opacity");
  const applyOpacity = () => {
    state.opacity = opacity.value / 100;
    opacity.style.setProperty("--fill", `${opacity.value}%`);
    $("opacity-value").textContent = `${opacity.value}%`;
    paint();
  };
  opacity.addEventListener("input", applyOpacity);
  applyOpacity();
  $("loop").addEventListener("click", toggleLoop);
  $("sweep").addEventListener("click", runSweep);
  $("sweep-close").addEventListener("click", () => $("sweep-dialog").close());
  $("inspector-close").addEventListener("click", () => select(null));
  $("dots").addEventListener("change", refreshDots);
  map.on("zoomend", paint);
  map.on("moveend", () => $("dots").checked && refreshDots());
  document.addEventListener("keydown", (event) => event.key === "Escape" && state.selected !== null && select(null));

  syncControls();
  await score();
  await buildTransitControls();
}

init().catch((error) => setStatus(`Could not start: ${error.message}`, true));
