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
  arrow("solar-loads", solar);
  arrow("smartsolar-battery", data.smartsolar_w);
  arrow("battery-victron", data.victron_dc_w);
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
