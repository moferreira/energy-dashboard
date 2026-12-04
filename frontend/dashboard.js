"use strict";

const byId = id => document.getElementById(id);
const isNumber = value => typeof value === "number" && Number.isFinite(value);

// Use a narrow non-breaking space for groups of thousands.
function formatReading(value, decimals = 0) {
  const text = decimals ? value.toFixed(decimals) : String(Math.round(value));
  const [whole, fraction] = text.split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, "\u202f");
  return fraction === undefined ? grouped : grouped + "." + fraction;
}

function displayNumber(id, value, absolute = false, decimals = 0) {
  const box = byId(id).querySelector(".value, .victron-value, .info-value");
  const valid = isNumber(value);
  box.querySelector(".reading").textContent = valid
    ? formatReading(absolute ? Math.abs(value) : value, decimals)
    : "—";
  box.classList.toggle("unavailable", !valid);
}

// The API reports energy in kWh; display unprefixed watt-hours.
function displayWattHours(id, value) {
  displayNumber(id, isNumber(value) ? value * 1000 : null);
}

function displayBattery(id, value) {
  displayNumber(id, value);
  byId(id).querySelector(".battery-fill").style.width =
    isNumber(value) ? Math.min(100, Math.max(0, value)) + "%" : "0%";
}

// A positive charge reading means energy is entering the battery.
function displayBatteryStatus(id, charge, unconfirmed = false) {
  const flow = direction(charge);
  byId(id + "-status").textContent = unconfirmed ? "Direction unconfirmed" :
    flow === "unknown" ? "Unavailable" : flow === "idle" ? "Idle" :
    flow === "forward" ? "Charging" : "Discharging";
}

function displayReserve(target, actual) {
  displayBattery("minimum-reserve", target);
  const card = byId("minimum-reserve");
  const valid = isNumber(target) && isNumber(actual);
  const status = !valid ? "unknown" : actual >= target ? "met" : "below";
  card.dataset.reserveStatus = status;
  const description = status === "unknown" ? "Reserve status unavailable" :
    status === "met" ? "Reserve sufficient" : "Reserve insufficient";
  byId("reserve-status").textContent = description;
  const track = card.querySelector(".battery-track");
  track.setAttribute("aria-label", description);
  track.title = description;
}

function displayForecastLevel(day, value) {
  const label = byId("forecast-" + day + "-level");
  const valid = ["Low", "Moderate", "High"].includes(value);
  label.textContent = valid ? value : "";
  label.hidden = !valid;
}

function direction(value) {
  if (!isNumber(value)) return "unknown";
  if (Math.round(Math.abs(value)) === 0) return "idle";
  return value > 0 ? "forward" : "reverse";
}

function arrow(name, value) {
  document.querySelector(".connection." + name).dataset.direction = direction(value);
}

// Route only the AC and DC bus connections; card layout remains CSS-driven.
const dashboard = document.querySelector(".dashboard");
const busOverlay = document.querySelector(".bus-overlay");

function point(x, y) { return {x, y}; }
function middle(a, b) { return point((a.x + b.x) / 2, (a.y + b.y) / 2); }

// Round each bend without changing the route or its electrical endpoints.
// Limit the radius on narrow screens so adjacent bends cannot overlap.
function roundedRoute(points, radius = 16) {
  const distance = (a, b) => Math.hypot(b.x - a.x, b.y - a.y);
  const towards = (a, b, d) => {
    const length = distance(a, b);
    return length ? point(a.x + (b.x - a.x) * d / length,
      a.y + (b.y - a.y) * d / length) : a;
  };
  const corners = points.map((p, i) => {
    if (i === 0 || i === points.length - 1) return {entry: p, exit: p};
    const before = points[i - 1], after = points[i + 1];
    const r = Math.min(radius, distance(before, p) * .4, distance(p, after) * .4);
    return {entry: towards(p, before, r), exit: towards(p, after, r)};
  });
  const xy = p => p.x + " " + p.y;
  let d = "M" + xy(points[0]);
  for (let i = 1; i < points.length - 1; i++) {
    d += " L" + xy(corners[i].entry) + " Q" + xy(points[i]) + " " + xy(corners[i].exit);
  }
  d += " L" + xy(points[points.length - 1]);
  const segments = corners.slice(0, -1).map((corner, i) => {
    const a = corner.exit, b = corners[i + 1].entry;
    return {a, b, length: distance(a, b)};
  });
  return {d, segments};
}

function routeBuses() {
  const origin = busOverlay.getBoundingClientRect();
  if (!origin.width || !origin.height) return;
  const bounds = id => {
    const rect = byId(id).getBoundingClientRect();
    const left = rect.left - origin.left, right = rect.right - origin.left;
    const top = rect.top - origin.top, bottom = rect.bottom - origin.top;
    return {left, right, top, bottom, x: (left + right) / 2, y: (top + bottom) / 2};
  };
  const wire = (name, points, arrowSegment = 0) => {
    const group = busOverlay.querySelector("." + name);
    const route = roundedRoute(points);
    group.querySelector(".bus-line").setAttribute("d", route.d);
    // Keep arrows on straight portions, away from rounded corners.
    // On short mobile links, reduce only the arrow that cannot fit.
    const preferred = route.segments[arrowSegment];
    const longest = route.segments.reduce((best, segment) =>
      segment.length > best.length ? segment : best);
    const segment = preferred.length >= 24 ? preferred : longest;
    const {a, b, length} = segment;
    const center = middle(a, b);
    const angle = Math.atan2(b.y - a.y, b.x - a.x) * 180 / Math.PI;
    const scale = Math.min(1, Math.max(0, (length - 4) / 20));
    group.querySelector(".bus-arrow").setAttribute("transform",
      "translate(" + center.x + " " + center.y + ") rotate(" + angle + ") scale(" + scale + ")");
  };
  const junction = (id, p) => {
    byId(id).setAttribute("cx", p.x);
    byId(id).setAttribute("cy", p.y);
  };

  const victron = bounds("victron"), loads = bounds("ac-loads");
  const solar = bounds("solaredge"), battery = bounds("victron-battery");
  const smart = bounds("smartsolar");
  const acStart = point(victron.right, victron.y);
  const acEnd = point(loads.left, loads.y);
  const ac = middle(acStart, acEnd);
  const dcTop = point(victron.x, victron.bottom);
  const dcBottom = point(battery.x, battery.top);
  const dc = middle(dcTop, dcBottom);
  junction("ac-junction", ac);
  junction("dc-junction", dc);

  // Positive directions follow each individual wire, not the whole bus.
  wire("victron-loads", [acStart, ac]);
  wire("bus-loads", [ac, acEnd]);
  wire("battery-victron", [dc, dcTop]);
  wire("bus-battery", [dc, dcBottom]);

  const mobile = solar.top > loads.top;
  if (mobile) {
    // AC rises from SolarEdge into the center gap. DC uses the outer left
    // gutter so the two independent circuits never meet or cross.
    const acY = (solar.top + loads.bottom) / 2;
    wire("solar-loads", [point(solar.x, solar.top), point(solar.x, acY),
      point(ac.x, acY), ac], 1);
    const gutter = Math.max(2, Math.min(battery.left, smart.left) / 2);
    wire("smartsolar-battery", [point(smart.left, smart.y), point(gutter, smart.y),
      point(gutter, dc.y), dc], 1);
  } else {
    const acY = (solar.bottom + loads.top) / 2;
    wire("solar-loads", [point(solar.x, solar.bottom), point(solar.x, acY),
      point(ac.x, acY), ac], 1);
    wire("smartsolar-battery", [point(smart.x, smart.top), point(smart.x, dc.y), dc], 1);
  }
}

const busResizeObserver = new ResizeObserver(routeBuses);
busResizeObserver.observe(dashboard);
for (const card of dashboard.querySelectorAll(".card")) busResizeObserver.observe(card);
routeBuses();

function render(data, disconnected = false) {
  const gridDown = data.grid_lost === 1;
  const gridState = gridDown ? "down" : data.grid_lost === 0 ? "up" : "unknown";
  const grid = gridDown ? null : data.grid_w;
  const solar = data.solaredge_ac_w;
  const gridCard = byId("grid");
  displayNumber("grid", grid, true);
  gridCard.dataset.flow = direction(grid);
  gridCard.dataset.gridState = gridState;
  byId("grid-alarm").hidden = !gridDown;
  displayNumber("load-ground", data.loads_ground_w);
  displayNumber("load-first-floor", data.loads_first_floor_w);
  displayNumber("load-gym", data.loads_gym_w);
  displayNumber("load-total", data.loads_w);
  displayNumber("solaredge", solar);
  byId("solaredge").dataset.flow = direction(solar);
  displayNumber("smartsolar", data.smartsolar_w);
  displayBattery("victron-battery", data.victron_soc);
  displayBattery("solaredge-battery", data.solaredge_soc);
  displayBatteryStatus("victron-battery", data.victron_battery_charge_w);
  displayBatteryStatus("solaredge-battery",
    isNumber(data.solaredge_battery_discharge_w) ? -data.solaredge_battery_discharge_w : null,
    data.solaredge_battery_direction_unconfirmed === true);

  gridCard.querySelector(".caption").textContent =
    gridDown ? "" : gridState === "unknown" ? "Grid status unavailable" :
    !isNumber(grid) ? "Unavailable" : direction(grid) === "idle" ? "Idle" :
    grid > 0 ? "Importing" : "Exporting";
  byId("solaredge").querySelector(".caption").textContent =
    !isNumber(solar) ? "Unavailable" : direction(solar) === "idle" ? "Idle" :
    solar > 0 ? "Supplying" : "Consuming";

  displayNumber("victron-grid", grid, true);
  byId("victron-grid").dataset.flow = direction(grid);
  const gridDescription = gridDown ? "Grid Down!" : !isNumber(grid) ? "Grid power unavailable" :
    direction(grid) === "idle" ? "Grid idle" :
    grid > 0 ? "Grid importing" : "Grid exporting";
  byId("victron-grid").title = gridDescription;
  byId("victron-grid").setAttribute("aria-label", gridDescription);
  displayNumber("victron-ac-out", data.victron_ac_w);
  displayNumber("victron-total", data.victron_total_w);
  byId("victron-total").dataset.flow = direction(data.victron_total_w);
  displayWattHours("solaredge-energy", data.solaredge_energy_kwh);
  displayWattHours("victron-energy", data.victron_energy_kwh);
  displayWattHours("total-energy", data.total_energy_kwh);
  displayReserve(data.victron_min_soc, data.victron_soc);
  displayWattHours("forecast-today", data.forecast_today_kwh_m2);
  displayWattHours("forecast-tomorrow", data.forecast_tomorrow_kwh_m2);
  displayForecastLevel("today", data.forecast_today_level);
  displayForecastLevel("tomorrow", data.forecast_tomorrow_level);
  displayNumber("production-forecast-today", data.production_forecast_today_kwh, false, 2);
  displayNumber("production-forecast-tomorrow", data.production_forecast_tomorrow_kwh, false, 2);

  arrow("grid-victron", grid);
  arrow("victron-loads", data.victron_ac_w);
  arrow("bus-loads", data.loads_w);
  arrow("solar-loads", solar);
  arrow("smartsolar-battery", data.smartsolar_w);
  arrow("battery-victron", data.victron_dc_w);
  // Positive battery power is charging (DC junction towards battery).
  arrow("bus-battery", data.victron_battery_charge_w);
  arrow("se-battery-solar", data.solaredge_battery_discharge_w);

  const status = byId("data-status");
  const fields = [data.grid_w, data.loads_w, solar, data.smartsolar_w,
    data.victron_soc, data.solaredge_soc, data.victron_ac_w, data.victron_total_w];
  const any = fields.some(isNumber);
  const complete = fields.every(isNumber);
  status.textContent = disconnected ? "CONNECTION LOST" :
    !data.mqtt_connected ? "MQTT OFFLINE" :
    !any ? "WAITING FOR DATA" : complete ? "LIVE DATA" : "PARTIAL DATA";
  status.dataset.status = !disconnected && data.mqtt_connected && complete
    ? "live" : "offline";
}

let lastMessage = performance.now();
const events = new EventSource("/api/events");
events.onmessage = event => {
  try {
    const data = JSON.parse(event.data);
    if (!data || typeof data !== "object" || Array.isArray(data)) throw Error("Invalid data");
    lastMessage = performance.now();
    render(data);
  } catch {
    render({}, true);
  }
};
events.onerror = () => render({}, true);
setInterval(() => {
  if (performance.now() - lastMessage > 15000) render({}, true);
}, 5000);
