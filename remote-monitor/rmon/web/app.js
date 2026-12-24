// Remote monitor page: view-only. Gets machine state pushed over /ws and draws one card per machine.
"use strict";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const cards = new Map();   // machine id -> {el, dyn, cam}
let last = null;           // last state message
let skew = 0;              // server clock - browser clock, seconds
// Which machine(s) to show: "all" or a machine id. ?view=cnc / ?view=printer / ?view=<n> in the
// URL picks one at start (for a dedicated screen); the choice is remembered in this browser.
let view = (() => {
  const q = new URLSearchParams(location.search).get("view");
  return q ?? localStorage.getItem("rmon.view") ?? "all";
})();

function fmtDur(s) {
  if (s == null || !isFinite(s) || s < 0) return "--";
  s = Math.round(s);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}` : `${m}:${String(sec).padStart(2, "0")}`;
}
function fmtClock(epoch) {
  const d = new Date(epoch * 1000);
  return d.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
}
const fmt = (v, n = 3) => (v == null ? "--" : Number(v).toFixed(n));
const pillClass = (s) => String(s || "unknown").toLowerCase().split(":")[0];

// ---------------------------------------------------------------------------- CNC
const CNC_STATE = {Idle: "Idle", Run: "Running", Hold: "Paused", Jog: "Jogging", Alarm: "Alarm",
  Door: "Door open", Check: "Check mode", Home: "Homing", Sleep: "Sleep", Unknown: "Unknown"};

function cncBody(m, now) {
  const out = [];
  if (m.link !== "online") {
    out.push(`<div class="banner ${m.link === "connecting" ? "info" : ""}">${m.link === "connecting" ? "Connecting&hellip;" : "Offline"}${m.error ? ": " + esc(m.error) : ""}</div>`);
  } else if (m.age != null && m.age > 3) {
    out.push(`<div class="banner warn">No status for ${Math.round(m.age)} s</div>`);
  }
  const silent = m.estop && /answering|restart/i.test(m.message || "");
  if (silent) out.push(`<div class="banner estop">CONTROLLER STOPPED<small>${esc(m.message)}. Check the DLC32's power and cable; home or zero again after a restart.</small></div>`);
  else if (m.estop === "active") out.push(`<div class="banner estop">EMERGENCY STOP<small>Button pressed. Motors and spindle signal are off. The spindle supply is still live.</small></div>`);
  else if (m.estop === "released") out.push(`<div class="banner estop released">EMERGENCY STOP<small>Button released. Still stopped until Reset on the Pi screen.</small></div>`);
  else if (m.alarm) out.push(`<div class="banner">ALARM${m.alarm.code != null ? " " + m.alarm.code : ""}: ${esc(m.alarm.text)}</div>`);
  else if (m.state === "Alarm" && !m.estop) out.push(`<div class="banner">Alarm: unlock or home on the machine</div>`);
  if (m.state === "Door") out.push(`<div class="banner warn">Safety door open</div>`);

  out.push(`<div class="dro">` + ["X", "Y", "Z"].map((a, i) => `
    <div class="panel axis"><div class="letter">${a}</div>
      <div class="vals"><div class="work">${fmt(m.wpos[i])}</div><div class="mach">Machine ${fmt(m.mpos[i])}</div></div>
    </div>`).join("") + `</div>`);

  const busy = ["Run", "Hold", "Home"].includes(m.state);
  if (m.note) out.push(`<div class="banner info">${esc(m.note)}</div>`);
  const j = m.job;
  if (j && !(j.state === "done" && !busy && j.source === "dlc32-sd" && m.source !== "pi")) {
    const elapsed = j.elapsed ?? (m.busy_since ? now - m.busy_since : null);
    const live = ["running", "paused", "stopping", "sending"].includes(j.state);
    const name = j.source === "pc" ? `PC sender${j.peer ? " " + esc(j.peer) : ""}` : esc((j.file || "").replace(/^.*\//, "") || "Job");
    const status = {done: "Finished", aborted: "Stopped", stopping: "Stopping", paused: "Paused", sending: "Copying to the SD card"}[j.state] || "";
    const from = {"dlc32-sd": "From the DLC32 SD card", pc: "Streamed by a PC through the Pi", pi: ""}[j.source] ?? "";
    out.push(`<div class="panel">
      <div class="job-title"><span class="file">${name}</span><span>${j.pct != null ? fmt(j.pct, 1) + "%" : ""}</span></div>
      ${j.pct != null ? `<div class="progress ${j.state === "paused" ? "paused" : ""}"><div style="width:${Math.min(100, j.pct)}%"></div></div>` : ""}
      <div class="job-meta">
        ${status ? `<span><b>${status}</b></span>` : ""}
        <span>Elapsed <b>${fmtDur(elapsed)}</b></span>
        ${live && j.remaining != null ? `<span>Left <b>~${fmtDur(j.remaining)}</b></span><span>Done <b>${fmtClock(now + j.remaining)}</b></span>` : ""}
        ${from ? `<span>${from}</span>` : ""}
      </div>
      ${j.line != null && live ? `<div class="gline">Line ${j.line}${j.lines ? "/" + j.lines : ""}: ${esc(j.text)}</div>` : ""}
    </div>`);
  } else if (busy) {
    out.push(`<div class="panel">
      <div class="job-title"><span class="file">${m.state === "Home" ? "Homing" : "Job running"}</span><span>${fmtDur(m.busy_since ? now - m.busy_since : null)}</span></div>
      ${m.source === "dlc32" ? `<div class="note">File name and progress come from the Pi controller, which isn't answering.</div>` : ""}
    </div>`);
  }

  const ov = m.ov || [100, 100, 100];
  out.push(`<div class="row">
    <div class="panel stat"><div class="k">Feed</div><div class="v">${Math.round(m.feed)} <small>mm/min</small></div></div>
    <div class="panel stat"><div class="k">Spindle</div><div class="v ${m.spindle_on ? "on" : ""}">${m.spindle_on ? Math.round(m.spindle) : "Off"} ${m.spindle_on ? "<small>rpm</small>" : ""}</div></div>
    <div class="panel stat wide"><div class="k">Overrides F/R/S</div><div class="v">${ov[0]}<small>%</small> ${ov[1]}<small>%</small> ${ov[2]}<small>%</small></div></div>
  </div>`);
  const extras = [];
  if (m.flood) extras.push("Coolant flood");
  if (m.mist) extras.push("Coolant mist");
  if (m.pins) extras.push("Inputs " + esc(m.pins));
  if (m.message) extras.push("Message: " + esc(m.message));
  if (extras.length) out.push(`<div class="panel note">${extras.join(" &middot; ")}</div>`);
  return out.join("");
}

// ---------------------------------------------------------------------------- printer
const PRINT_STATE = {standby: "Standby", printing: "Printing", paused: "Paused", complete: "Complete",
  cancelled: "Cancelled", error: "Error"};

function heater(label, h) {
  if (!h) return "";
  const hot = h.temp > 45;
  return `<div class="panel stat heater ${hot ? "hot" : ""}"><div class="k">${label}</div>
    <div class="temp">${fmt(h.temp, 1)}&deg;<small> / ${h.target > 0 ? fmt(h.target, 0) + "&deg;" : "off"}</small></div>
    <div class="pbar"><div style="width:${Math.round(h.power * 100)}%"></div></div></div>`;
}

function printerBody(m, now) {
  const out = [];
  if (m.link !== "online") {
    out.push(`<div class="banner ${m.link === "connecting" ? "info" : ""}">${m.link === "connecting" ? "Connecting to Moonraker&hellip;" : "Offline"}${m.error ? ": " + esc(m.error) : ""}</div>`);
  } else if (m.klippy !== "ready") {
    out.push(`<div class="banner ${m.klippy === "startup" ? "info" : ""}">Klipper ${esc(m.klippy)}${m.klippy_message ? ": " + esc(m.klippy_message) : ""}</div>`);
  }
  if (m.link !== "online" || m.klippy !== "ready") return out.join("");
  if (m.state === "error" && m.message) out.push(`<div class="banner">${esc(m.message)}</div>`);

  const active = ["printing", "paused"].includes(m.state);
  if (m.file) {
    const pct = (m.progress * 100);
    const left = m.left_slicer ?? m.left_file;
    out.push(`<div class="panel printjob ${m.thumbnail ? "" : "nothumb"}">
      ${m.thumbnail ? `<div class="thumb" style="background-image:url('/thumb/${m.id}?f=${encodeURIComponent(m.file)}')"></div>` : ""}
      <div>
        <div class="job-title"><span class="file">${esc(m.file.replace(/^.*\//, ""))}</span><span>${fmt(pct, 1)}%</span></div>
        <div class="progress ${m.state === "paused" ? "paused" : ""}"><div style="width:${Math.min(100, pct)}%"></div></div>
        <div class="job-meta">
          <span>Elapsed <b>${fmtDur(m.print_duration)}</b></span>
          ${active ? `<span>Left <b>~${fmtDur(left)}</b></span>` : ""}
          ${active && left != null ? `<span>Done <b>${fmtClock(now + left)}</b></span>` : ""}
          ${m.layers ? `<span>Layer <b>${m.layer ?? "-"}/${m.layers}</b></span>` : ""}
          <span>Filament <b>${(m.filament_used / 1000).toFixed(2)}${m.filament_total ? " / " + (m.filament_total / 1000).toFixed(2) : ""} m</b></span>
        </div>
        ${m.message && m.state !== "error" ? `<div class="gline">${esc(m.message)}</div>` : ""}
      </div>
    </div>`);
  }
  out.push(`<div class="row">${heater("Nozzle", m.extruder)}${heater("Bed", m.bed)}</div>`);
  const p = m.position || [];
  out.push(`<div class="row">
    <div class="panel stat wide"><div class="k">Position X Y Z</div><div class="v">${fmt(p[0], 1)} ${fmt(p[1], 1)} ${fmt(p[2], 2)}</div></div>
    <div class="panel stat"><div class="k">Speed / Flow</div><div class="v">${m.speed_factor != null ? Math.round(m.speed_factor * 100) : "--"} / ${m.extrude_factor != null ? Math.round(m.extrude_factor * 100) : "--"} <small>%</small></div></div>
    <div class="panel stat"><div class="k">Fan</div><div class="v">${m.fan != null ? Math.round(m.fan * 100) + "<small> %</small>" : "--"}</div></div>
  </div>`);
  return out.join("");
}

// ---------------------------------------------------------------------------- cards
function ensureCard(m) {
  let c = cards.get(m.id);
  if (c && c.kind === m.kind) return c;
  const el = document.createElement("section");
  el.className = "card";
  el.innerHTML = `<div class="card-head"><div class="name"></div><span class="host"></span><span class="pill"></span><span class="dot"></span></div>
    <div class="body"><div class="dyn"></div></div>`;
  $("machines").appendChild(el);
  c = {kind: m.kind, el, dyn: el.querySelector(".dyn"), cam: null};
  cards.set(m.id, c);
  return c;
}

function updateCam(c, m) {
  if (!m.webcam || m.link !== "online") {
    if (c.cam) { c.cam.wrap.remove(); c.cam = null; }
    return;
  }
  if (!c.cam) {
    const wrap = document.createElement("div");
    wrap.className = "panel cam";
    wrap.innerHTML = `<img alt="Camera"><span class="cam-label"></span>`;
    c.el.querySelector(".body").appendChild(wrap);
    const img = wrap.querySelector("img");
    c.cam = {wrap, img, busy: false, ok: 0};
    img.onload = () => { c.cam && (c.cam.busy = false, c.cam.ok = Date.now(), wrap.classList.remove("stale")); };
    img.onerror = () => { c.cam && (c.cam.busy = false); };
  }
  const w = m.webcam;
  const t = [];
  if (w.rotation) t.push(`rotate(${w.rotation}deg)`);
  if (w.flip_h) t.push("scaleX(-1)");
  if (w.flip_v) t.push("scaleY(-1)");
  c.cam.img.style.transform = t.join(" ");
  c.cam.wrap.querySelector(".cam-label").textContent = w.name;
  c.cam.id = m.id;
}

function render() {
  if (!last) return;
  const now = Date.now() / 1000 + skew;
  document.title = last.title;
  $("title").textContent = last.title;
  const seen = new Set();
  for (const m of last.machines) {
    seen.add(m.id);
    const c = ensureCard(m);
    const online = m.link === "online" && (m.kind !== "printer" || m.klippy === "ready");
    c.el.classList.toggle("offline", m.link !== "online");
    c.el.querySelector(".name").textContent = m.name;
    c.el.querySelector(".host").textContent = m.kind === "cnc" && m.source
      ? (m.source === "pi" ? "via Pi " : "via DLC32 WiFi ") + m.host : m.host;
    const pill = c.el.querySelector(".pill");
    let label, cls;
    if (m.link !== "online") { label = m.link === "connecting" ? "Connecting" : "Offline"; cls = m.link; }
    else if (m.kind === "cnc" && m.estop) { label = "E-STOP"; cls = "alarm"; }
    else if (m.kind === "cnc") { label = CNC_STATE[m.state] || m.state; cls = pillClass(m.state); }
    else if (m.klippy !== "ready") { label = "Klipper " + m.klippy; cls = m.klippy === "startup" ? "connecting" : "error"; }
    else { label = PRINT_STATE[m.state] || m.state; cls = pillClass(m.state); }
    pill.textContent = label;
    pill.className = "pill " + cls;
    const dot = c.el.querySelector(".card-head .dot");
    dot.className = "dot " + (m.estop ? "bad" : online ? (m.kind === "cnc" && m.age > 3 ? "warn" : "ok") : m.link === "connecting" ? "warn" : "bad");
    c.dyn.innerHTML = m.kind === "cnc" ? cncBody(m, now) : printerBody(m, now);
    updateCam(c, m);
  }
  for (const [id, c] of cards) if (!seen.has(id)) { c.el.remove(); cards.delete(id); }
  applyView();
}

function viewMatches(m) {
  return view === "all" || String(m.id) === String(view) || m.kind === view;
}

function applyView() {
  const ms = last.machines;
  if (!ms.some(viewMatches)) view = "all";
  const nav = $("views");
  const opts = [{key: "all", label: "Both"}].concat(ms.map((m) => ({key: String(m.id), label: m.name, m})));
  if (ms.length < 2) opts.length = 0;
  if (ms.length > 2) opts[0].label = "All";
  if (nav.childElementCount !== opts.length) {
    nav.innerHTML = "";
    for (const o of opts) {
      const b = document.createElement("button");
      b.dataset.key = o.key;
      b.onclick = () => { view = o.key; localStorage.setItem("rmon.view", view); render(); };
      nav.appendChild(b);
    }
  }
  [...nav.children].forEach((b, i) => {
    const o = opts[i];
    const sel = o.key === "all" ? view === "all" : view !== "all" && ms.filter(viewMatches)[0]?.id === o.m.id;
    b.classList.toggle("active", sel);
    const dot = o.m ? cards.get(o.m.id)?.el.querySelector(".card-head .dot")?.className : "";
    b.innerHTML = esc(o.label) + (dot ? `<span class="${dot}"></span>` : "");
  });
  let shown = 0;
  for (const m of ms) {
    const c = cards.get(m.id);
    const on = view === "all" || ms.filter(viewMatches)[0]?.id === m.id;
    c.el.hidden = !on;
    if (on) shown++;
  }
  $("machines").classList.toggle("single", shown === 1);
}

// camera snapshots: one request in flight per camera, about every 1.5 s
setInterval(() => {
  for (const c of cards.values()) {
    const cam = c.cam;
    if (!cam || cam.busy || document.hidden || c.el.hidden) continue;
    cam.busy = true;
    cam.img.src = `/cam/${cam.id}?t=${Date.now()}`;
    if (cam.ok && Date.now() - cam.ok > 6000) cam.wrap.classList.add("stale");
  }
}, 1500);

// clock + elapsed timers tick between pushes
setInterval(() => {
  $("clock").textContent = new Date().toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
  render();
}, 1000);

// ---------------------------------------------------------------------------- websocket
let ws = null, retry = 1000;
function connect() {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  ws = new WebSocket(`${proto}//${location.host}/ws`);
  ws.onopen = () => { retry = 1000; $("lost").hidden = true; $("link-dot").className = "dot ok"; };
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.type !== "state") return;
    skew = msg.time - Date.now() / 1000;
    last = msg;
    render();
  };
  ws.onclose = () => {
    $("lost").hidden = false;
    $("link-dot").className = "dot bad";
    setTimeout(connect, retry);
    retry = Math.min(retry * 2, 15000);
  };
}
connect();
