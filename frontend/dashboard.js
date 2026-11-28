"use strict";

const byId = id => document.getElementById(id);
const isNumber = value => typeof value === "number" && Number.isFinite(value);

function displayNumber(id, value, absolute = false) {
  const box = byId(id).querySelector(".value");
  const valid = isNumber(value);
  box.querySelector(".reading").textContent = valid
    ? String(Math.round(absolute ? Math.abs(value) : value))
    : "—";
  box.classList.toggle("unavailable", !valid);
}

function displayBattery(id, value) {
  displayNumber(id, value);
  byId(id).querySelector(".battery-fill").style.width =
    isNumber(value) ? Math.min(100, Math.max(0, value)) + "%" : "0%";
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
    group.querySelector(".bus-line").setAttribute("d",
      points.map((p, i) => (i ? "L" : "M") + p.x + " " + p.y).join(" "));
    const a = points[arrowSegment], b = points[arrowSegment + 1];
    const center = middle(a, b);
    const angle = Math.atan2(b.y - a.y, b.x - a.x) * 180 / Math.PI;
    group.querySelector(".bus-arrow").setAttribute("transform",
      "translate(" + center.x + " " + center.y + ") rotate(" + angle + ")");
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
  const grid = data.grid_w;
  const solar = data.solaredge_ac_w;
  displayNumber("grid", grid, true);
  displayNumber("ac-loads", data.loads_w);
  displayNumber("solaredge", solar, true);
  displayNumber("smartsolar", data.smartsolar_w);
  displayBattery("victron-battery", data.victron_soc);
  displayBattery("solaredge-battery", data.solaredge_soc);

  byId("grid").querySelector(".caption").textContent =
    !isNumber(grid) ? "Unavailable" : direction(grid) === "idle" ? "Idle" :
    grid > 0 ? "Importing" : "Exporting";
  byId("solaredge").querySelector(".caption").textContent =
    !isNumber(solar) ? "AC power" : direction(solar) === "idle" ? "AC power" :
    solar > 0 ? "AC output" : "AC importing";

  const state = byId("victron").querySelector(".inverter-state");
  const stateValid = typeof data.victron_state === "string" && data.victron_state.length > 0;
  state.textContent = stateValid ? data.victron_state : "—";
  state.classList.toggle("unavailable", !stateValid);

  arrow("grid-victron", grid);
  arrow("victron-loads", data.victron_ac_w);
  arrow("bus-loads", data.loads_w);
  arrow("solar-loads", solar);
  arrow("smartsolar-battery", data.smartsolar_w);
  arrow("battery-victron", data.victron_dc_w);
  // No direct battery power is exposed by the current backend.
  arrow("bus-battery", null);
  arrow("se-battery-solar", data.solaredge_battery_discharge_w);

  const status = byId("data-status");
  const fields = [grid, data.loads_w, solar, data.smartsolar_w,
    data.victron_soc, data.solaredge_soc];
  const any = fields.some(isNumber) || stateValid;
  const complete = fields.every(isNumber) && stateValid;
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
