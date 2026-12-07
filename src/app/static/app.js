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

// The server works in meters; everything shown to people is in feet or miles.
const FEET_PER_METER = 3.28084;
const feet = (m) => Math.round(m * FEET_PER_METER);
const LAND_NAMES = {
  park: "park", cemetery: "cemetery", airport: "airport", jail: "jail", special: "other special use",
};
const UNSCORED = {
  airport: "Not scored: airport",
  jail: "Not scored: Rikers Island",
  park: "Park: paths not measured",
  cemetery: "Cemetery: paths not measured",
};
function unscoredLabel(props) {
  return UNSCORED[props.land_type] ?? "Not scored: no street crossing data";
}

function distance(m) {
  const ft = m * FEET_PER_METER;
  return ft < 5280 / 2 ? `${Math.round(ft).toLocaleString("en-US")} ft` : `${(ft / 5280).toFixed(1)} mi`;
}
const state = {
  params: {
    w_ramp: 70, w_bus: 30, w_subway: 0, target_ramps: 8, bus_radius_m: 175, subway_radius_m: 150, agg_mode: "mean",
    m_bus: 100, m_subway: 100, m_rail: 100, m_ferry: 25, freq_weight: 100,
    hide_share: 50, hide_park: false, hide_cemetery: false, hide_airport: false, hide_jail: false, hide_special: false,
  },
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
  document.querySelectorAll("[data-hide]").forEach((box) => {
    box.addEventListener("change", () => {
      state.params[box.dataset.hide] = box.checked;
      scheduleScore();
    });
  });
  document.querySelectorAll(".slider[data-key]").forEach((box) => {
    const { key, label, min, max, step, unit } = box.dataset;
    box.innerHTML = `<label for="s-${key}"><span>${label}</span><output id="o-${key}"></output></label>
      <input type="range" id="s-${key}" min="${min}" max="${max}" step="${step}">`;
    $(`s-${key}`).addEventListener("input", (event) => {
      stopLoop();
      const value = Number(event.target.value);
      state.params[key] = unit === "ft" ? value / FEET_PER_METER : value;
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
    const shown = box.dataset.unit === "ft" ? feet(p[key]) : p[key];
    input.value = shown;
    input.style.setProperty("--fill", `${((shown - input.min) / (input.max - input.min)) * 100}%`);
    $(`o-${key}`).textContent = shown;
  });
  const total = p.w_ramp + p.w_bus + p.w_subway;
  $("weight-note").textContent = total
    ? `Scaled to 100: ${[p.w_ramp, p.w_bus, p.w_subway].map((w) => Math.round((w / total) * 100)).join(" / ")}`
    : "All weights are zero, so every scored cell is 100.";
  document.querySelectorAll("[data-hide]").forEach((box) => { box.checked = Boolean(p[box.dataset.hide]); });
  document.querySelectorAll("[data-agg]").forEach((b) => b.setAttribute("aria-pressed", b.dataset.agg === p.agg_mode));
  const active = state.config?.presets.find((preset) =>
    // Distances set by a slider are whole feet, so allow a small difference in meters.
    Object.entries(preset.params).every(([k, v]) => k === "agg_mode" || k.startsWith("hide_") || Math.abs(p[k] - v) < 0.2));
  document.querySelectorAll("#presets .preset").forEach((b) => b.setAttribute("aria-pressed", b.textContent === active?.name));
}

function applyPreset(preset) {
  state.params = { ...preset.params, agg_mode: state.params.agg_mode, ...viewSettings() };
  syncControls();
  return score();
}

// Hidden places are a choice about the view, so profiles leave them as they are.
function viewSettings() {
  return Object.fromEntries(Object.entries(state.params).filter(([key]) => key.startsWith("hide_")));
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
// One request at a time, so the map keeps updating while a slider is still moving.
let scoring = false;
let moved = false;
async function scheduleScore() {
  if (scoring) {
    moved = true;
    return;
  }
  scoring = true;
  do {
    moved = false;
    await score();
  } while (moved);
  scoring = false;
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
    stopLoop();
    // fetch raises a TypeError when nothing answers at all.
    setStatus(error instanceof TypeError
      ? `The app server at ${location.host} is not running. Start it with start.command, then reload.`
      : `Scoring failed: ${error.message}`, true);
  }
}

function cellStyle(index) {
  const category = state.result ? state.result.cells.category[index] : NO_DATA;
  const selected = index === state.selected;
  const dotsShown = map.hasLayer(dotLayer);
  if (state.result?.cells.hidden[index]) {
    // A hidden cell that was searched for still gets its outline.
    return { fillOpacity: 0, opacity: selected ? 1 : 0, color: "#0f62fe", weight: selected ? 3 : 0 };
  }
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
  const shares = Object.entries(LAND_NAMES)
    .filter(([kind]) => props[`share_${kind}`] > 0)
    .map(([kind, name]) => `${props[`share_${kind}`]}% ${name}`);
  $("i-borough").textContent = [props.borough, props.place, ...shares, cells.hidden[i] ? "hidden on map" : ""]
    .filter(Boolean).join(" · ");
  $("i-score").textContent = empty ? "–" : cells.score[i].toFixed(1);
  $("i-tag").textContent = category === NO_DATA ? unscoredLabel(props) : state.config.categories[category];
  $("i-tag").style.background = COLORS[category];
  $("i-tag").style.color = category < 3 ? "#161616" : "#ffffff";
  $("i-count").textContent = cells.count[i];
  $("i-ramps").textContent = empty ? "–" : cells.avg_ramps[i].toFixed(1);
  $("i-midblock").textContent = cells.midblock_count[i];
  $("i-unrecorded").textContent = cells.unrecorded_count[i];
  $("i-max").textContent = empty ? "–" : cells.worst_score[i].toFixed(1);

  const p = state.params;
  const total = p.w_ramp + p.w_bus + p.w_subway || 1;
  const of = (n) => `${n} of ${cells.count[i]} intersection${cells.count[i] === 1 ? "" : "s"}`;
  const parts = [
    ["Curb ramps", cells.ramp_pts[i], (p.w_ramp / total) * 100, ""],
    ["Step-free transit in reach", cells.transit_pts[i], (p.w_bus / total) * 100,
      `${of(cells.short_transit_count[i])} short of full transit points; ${cells.no_transit_count[i]} with nothing that counts within ${distance(p.bus_radius_m * 2)}. Full points need a mode counted at 100%, within ${distance(p.bus_radius_m)}, every 10 minutes or better.`],
    ["Clear of non-ADA subway", cells.subway_pts[i], (p.w_subway / total) * 100,
      `${of(cells.subway_near_count[i])} within ${distance(p.subway_radius_m)} of a non-ADA station`],
  ];
  $("i-bars").innerHTML = empty ? "" : parts.map(([label, points, weight, detail]) => `
    <div class="bar">
      <p><span>${label}</span><span>${points.toFixed(1)} of ${weight.toFixed(1)}</span></p>
      <div role="img" aria-label="${label}: ${points.toFixed(1)} of ${weight.toFixed(1)} points"><i style="width:${weight ? (points / weight) * 100 : 0}%"></i></div>
      ${detail ? `<p class="helper">${detail}</p>` : ""}
    </div>`).join("");

  $("i-bars-title").hidden = empty;
  showDistances(props.h3_index);

  const how = {
    mean: "Cell = mean of its intersection scores.",
    max: "Cell = its worst (lowest-scoring) intersection.",
    p75: "Cell = lower quartile: 25th percentile of its intersection scores.",
  }[p.agg_mode];
  $("i-formula").textContent = empty
    ? "No scored street crossings in this cell."
    : `${state.result.formula}\n\n${how}\n${parts.map((part) => part[1].toFixed(1)).join(" + ")} = ${cells.score[i].toFixed(1)}`;
}

const DISTANCE_LABELS = {
  bus: "Bus stop",
  ada_subway: "Accessible subway",
  rail: "Accessible rail",
  ferry: "Ferry landing",
  frequent: "Stop served every 10 min or better",
  non_ada_subway: "Non-ADA subway",
};
const distanceCache = new Map(); // distances never change with the sliders

async function showDistances(cell) {
  const list = $("i-distances");
  if (list.dataset.cell === cell) return;
  list.dataset.cell = cell;
  list.replaceChildren();
  try {
    if (!distanceCache.has(cell)) distanceCache.set(cell, (await api(`/api/cells/${cell}`)).distances);
    if (list.dataset.cell !== cell) return; // another cell was picked while loading
    const distances = distanceCache.get(cell);
    list.replaceChildren(...Object.entries(DISTANCE_LABELS).filter(() => distances).map(([key, label]) => {
      const row = document.createElement("div");
      const [near, far] = distances[key];
      const range = distance(near) === distance(far) ? distance(near) : `${distance(near)} to ${distance(far)}`;
      const term = document.createElement("dt");
      const value = document.createElement("dd");
      term.textContent = label;
      value.textContent = range;
      row.append(term, value);
      return row;
    }));
  } catch (error) {
    delete list.dataset.cell;
    setStatus(`Could not load distances: ${error.message}`, true);
  }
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
      const category = value > 75 ? 0 : value > 50 ? 1 : value > 25 ? 2 : 3; // 100 is best
      L.circleMarker([lat, lon], { radius: 5, fillColor: COLORS[category], fillOpacity: 1, color: "#fff", weight: 2 })
        .bindTooltip(`Score ${value} · ${ramps ? `${ramps} ramps` : "no ramp record"}${midblock ? " (mid-block)" : ""} · step-free transit ${distance(stepfree)} · non-ADA subway ${distance(subway)}`)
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
// stopZoom: furthest-out zoom at which stops are drawn; plain dots until iconZoom.
const TRANSIT = [
  { id: "subway", label: "Subway and SIR", icon: "subway", stopZoom: 12 },
  { id: "bus", label: "Bus", icon: "bus", stopZoom: 15 },
  { id: "lirr", label: "LIRR", icon: "rail", stopZoom: 11 },
  { id: "metro_north", label: "Metro-North", icon: "rail", stopZoom: 11 },
  { id: "nyc_ferry", label: "NYC Ferry", icon: "ferry", stopZoom: 10 },
  { id: "si_ferry", label: "Staten Island Ferry", icon: "ferry", stopZoom: 10 },
];
const ICON_ZOOM = { subway: 14, rail: 14, ferry: 14, bus: 16 }; // bus stops are far denser

// One color rule for every mode: the icon says what it is, the fill says whether it is accessible.
const ACCESS = {
  1: { label: "Accessible", fill: "#0f62fe", ink: "#ffffff", ring: "#ffffff" },
  2: { label: "Partly accessible", fill: "#ffffff", ink: "#0f62fe", ring: "#0f62fe" },
  0: { label: "Not accessible", fill: "#ffffff", ink: "#161616", ring: "#161616", slash: true },
  bus: { label: "Bus stop (access not published)", fill: "#393939", ink: "#ffffff", ring: "#ffffff" },
};

// Original 16 x 16 glyphs, drawn in the current text color.
const GLYPHS = {
  subway: '<path d="M4 5a4 4 0 0 1 8 0v6H4z M5.5 5.5v2.5h5V5.5z" fill-rule="evenodd"/><path d="M5 12l-1.5 2.5h1.8L6.8 12z M11 12l1.5 2.5h-1.8L9.2 12z"/>',
  rail: '<path d="M3.5 3.5L5 2h6l1.5 1.5V11h-9z M5 4.5V7h2.5V4.5z M8.5 4.5V7H11V4.5z" fill-rule="evenodd"/><path d="M2 12.5h12V14H2z"/>',
  bus: '<path d="M3 3.5Q3 2 4.5 2h7Q13 2 13 3.5V12H3z M4.5 4v3.5h7V4z" fill-rule="evenodd"/><path d="M4 12h2v2H4z M10 12h2v2h-2z"/>',
  ferry: '<path d="M7 2h2v2h3v4l2 .8L12 12H4L2 8.8 4 8V4h3z M5.5 5.5v2L8 6.6l2.5.9v-2z" fill-rule="evenodd"/><path d="M2 13q1.5 1.5 3 0 1.5 1.5 3 0 1.5 1.5 3 0 1.5 1.5 3 0v1.3q-1.5 1.5-3 0-1.5 1.5-3 0-1.5 1.5-3 0-1.5 1.5-3 0z"/>',
};
const transit = {};

function badge(glyph, access) {
  const el = document.createElement("span");
  el.className = `badge badge--${glyph}`;
  el.style.cssText = `background:${access.fill};color:${access.ink};border-color:${access.ring}`;
  el.innerHTML = `<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">${GLYPHS[glyph]}</svg>`;
  if (access.slash) el.classList.add("badge--slash");
  return el;
}

function text(content) {
  const span = document.createElement("span");
  span.textContent = content; // feed text is never treated as HTML
  return span;
}

function buildTransitLayer(geojson, glyph) {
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
      const access = ACCESS[p.ada] || ACCESS.bus;
      const mode = glyph === "bus" ? "" : ` · ${p.ada === undefined ? "Accessibility not published" : access.label}`;
      const label = `${p.name}${p.routes ? ` (${p.routes})` : ""}${mode}`;
      stops.push({ latlng: L.latLng(lat, lon), glyph, access, label });
    }
  });
  return { group: L.layerGroup([casing, lines]), stops, shownStops: L.layerGroup() };
}

function stopMarker(stop, detailed) {
  const key = detailed ? "icon" : "dot";
  if (!stop[key]) {
    const marker = detailed
      ? L.marker(stop.latlng, {
          icon: L.divIcon({ className: "", html: badge(stop.glyph, stop.access), iconSize: stop.glyph === "bus" ? [18, 18] : [22, 22] }),
          keyboard: false,
          zIndexOffset: stop.glyph === "bus" ? 0 : 1000, // stations stay above bus stops
        })
      : L.circleMarker(stop.latlng, {
          radius: 4, weight: 1.5, fillOpacity: 1, fillColor: stop.access.fill,
          color: stop.access.ring,
        });
    stop[key] = marker.bindTooltip(text(stop.label));
  }
  return stop[key];
}

// Only draw stops that are on screen: there are over 13,000 bus stops.
function refreshStops() {
  const bounds = map.getBounds().pad(0.1);
  TRANSIT.forEach(({ id, stopZoom }) => {
    const layer = transit[id];
    if (!layer?.on) return;
    layer.shownStops.clearLayers();
    if (map.getZoom() < stopZoom) return;
    layer.stops.forEach((stop) => {
      const detailed = map.getZoom() >= ICON_ZOOM[stop.glyph];
      if (!bounds.contains(stop.latlng)) return;
      const marker = stopMarker(stop, detailed);
      layer.shownStops.addLayer(marker);
      marker.bringToFront?.();
    });
  });
}

async function toggleTransit(id, on) {
  try {
    if (!transit[id]) {
      transit[id] = buildTransitLayer(await api(`/api/transit/${id}`), TRANSIT.find((t) => t.id === id).icon);
    }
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
    $("stop-key").hidden = !TRANSIT.some((t) => $(`t-${t.id}`).checked);
  } catch (error) {
    $(`t-${id}`).checked = false;
    setStatus(`Could not load layer: ${error.message}`, true);
  }
}

async function buildTransitControls() {
  const { available } = await api("/api/transit");
  TRANSIT.forEach(({ id, label, icon }) => {
    const row = document.createElement("label");
    row.className = "check";
    const box = document.createElement("input");
    box.type = "checkbox";
    box.id = `t-${id}`;
    box.disabled = !available.includes(id);
    box.addEventListener("change", () => toggleTransit(id, box.checked));
    const mark = badge(icon, icon === "bus" ? ACCESS.bus : ACCESS[1]);
    row.append(box, mark, text(box.disabled ? `${label} (no data)` : label));
    $("transit").append(row);
  });

  const key = document.createElement("div");
  key.id = "stop-key";
  key.hidden = true;
  [ACCESS[1], ACCESS[2], ACCESS[0], ACCESS.bus].forEach((access) => {
    const item = document.createElement("div");
    item.append(badge(access === ACCESS.bus ? "bus" : "subway", access), text(access.label));
    key.append(item);
  });
  $("legend").append(key);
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
    const report = await api("/api/sweep", { agg_mode: state.params.agg_mode, view: state.params });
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
    const range = ["75–100", "50–75", "25–50", "0–25"][i];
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
