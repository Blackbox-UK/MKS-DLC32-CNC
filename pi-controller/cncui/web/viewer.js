"use strict";
// The G-code viewer page: the program with the line being run, and the toolpath with the tool on
// it. Everything is worked out and drawn here in the browser, so it costs the Pi next to nothing.

// ---- G-code to line segments. The same rules as cncui/gcode.py (tests/test_cncui.py compares them).
// text has one line per line of the file, empty where there is nothing to run.
function parseGcode(text) {
  const p = {lines: [], num: [], end: [], seg: [], kind: []};   // seg: x0 y0 z0 x1 y1 z1 ..., kind: 0 rapid, 1 feed
  let pos = [0, 0, 0], absolute = true, scale = 1, motion = 0, plane = 17;

  function arc(end, ijk, r, cw) {
    const [x0, y0, z0] = pos, [x1, y1, z1] = end;
    let cx, cy;
    if (r !== null && !ijk.some(v => v !== undefined)) {
      const dx = x1 - x0, dy = y1 - y0, d = Math.hypot(dx, dy);
      if (d === 0 || Math.abs(r) < d / 2 - 1e-6) return [end];
      const h = Math.sqrt(Math.max(0, r * r - d * d / 4));
      let sign = cw ? -1 : 1;
      if (r < 0) sign = -sign;
      cx = x0 + dx / 2 - sign * h * dy / d;
      cy = y0 + dy / 2 + sign * h * dx / d;
    } else {
      cx = x0 + (ijk[0] || 0);
      cy = y0 + (ijk[1] || 0);
    }
    const a0 = Math.atan2(y0 - cy, x0 - cx), a1 = Math.atan2(y1 - cy, x1 - cx), rad = Math.hypot(x0 - cx, y0 - cy);
    let sweep = cw ? a0 - a1 : a1 - a0;
    if (sweep <= 1e-9) sweep += 2 * Math.PI;
    if (cw) sweep = -sweep;
    const n = Math.max(2, Math.min(128, Math.floor(Math.abs(sweep) * rad / 0.5) + 1)), pts = [];
    for (let k = 1; k <= n; k++) {
      const a = a0 + sweep * k / n;
      pts.push([cx + rad * Math.cos(a), cy + rad * Math.sin(a), z0 + (z1 - z0) * k / n]);
    }
    pts[n - 1] = end;
    return pts;
  }

  function run(line) {
    if (line[0] === "$" || line[0] === "[") return;
    const target = [], ijk = [];
    let r = null, other = false, moves = false;
    for (const m of line.toUpperCase().matchAll(/([A-Z])\s*([-+]?(?:\d+\.?\d*|\.\d+))/g)) {
      const v = parseFloat(m[2]), axis = "XYZ".indexOf(m[1]), centre = "IJK".indexOf(m[1]);
      if (m[1] === "G") {
        const g = Math.round(v * 10) / 10;
        if (g === 0 || g === 1 || g === 2 || g === 3) motion = g;
        else if (g === 17 || g === 18 || g === 19) plane = g;
        else if (g === 20) scale = 25.4;
        else if (g === 21) scale = 1;
        else if (g === 90) absolute = true;
        else if (g === 91) absolute = false;
        else if (g === 80) motion = -1;
        else if ([10, 28, 30, 53, 92, 38.2, 38.3, 38.4, 38.5, 28.1, 30.1, 92.1].includes(g)) other = true;
      } else if (axis >= 0) { target[axis] = v * scale; moves = true; }
      else if (centre >= 0) ijk[centre] = v * scale;
      else if (m[1] === "R") r = v * scale;
    }
    // G53, G28, probing and the like depend on the machine, so they can't be drawn
    if (other || !moves || motion < 0) return;
    const end = pos.map((c, i) => target[i] === undefined ? c : absolute ? target[i] : c + target[i]);
    const pts = motion > 1 && plane === 17 && (r !== null || ijk.length) ? arc(end, ijk, r, motion === 2) : [end];
    let a = pos;
    for (const b of pts) {
      p.seg.push(a[0], a[1], a[2], b[0], b[1], b[2]);
      p.kind.push(motion === 0 ? 0 : 1);
      a = b;
    }
    pos = end;
  }

  text.split("\n").forEach((line, i) => {
    if (!line) return;
    run(line);
    p.lines.push(line);
    p.num.push(i + 1);
    p.end.push(p.kind.length);
  });
  return p;
}

if (typeof module !== "undefined") module.exports = {parseGcode};

// ---- the page
const viewer = typeof document === "undefined" ? null : (() => {
  const $ = id => document.getElementById(id);
  const canvas = $("path"), ctx = canvas.getContext("2d");
  const base = document.createElement("canvas"), bctx = base.getContext("2d");
  const COLOR = {todo: "#4aa3f0", done: "#4cd07d", rapid: "#6b6b6b", tool: "#ffc53d", grid: "#262626", x: "#e57373", y: "#81c784", z: "#64b5f6"};
  const EMPTY = () => ({lines: [], num: [], end: [], seg: [], kind: []});

  let prog = EMPTY(), id = null, wanted = null, live = false;   // live: no program here, only what we see happen
  let isCut = () => false;
  let at = -1, doneSeg = 0;       // index of the line being run (-1: not started); segments of the lines before it
  let tool = null, from = null, to = null, t0 = 0;
  let mode = "top", yaw = 0, pitch = Math.PI / 2, zoom = 1, panX = 0, panY = 0;
  let k = 1, ox = 0, oy = 0, sy = 0, cy = 1, sp = 1, cp = 0;    // the projection, set by setup()
  let baseOld = true, frame = 0, box = null;
  const PERIOD = 400;             // how often the page asks for the position in this view

  const px = (x, y) => ox + k * (x * cy - y * sy);
  const py = (x, y, z) => oy - k * ((x * sy + y * cy) * sp + z * cp);

  function bounds() {
    const b = [0, 0, 0, 0, 0, 0], s = prog.seg;
    for (let i = 0; i < s.length; i += 3) for (let a = 0; a < 3; a++) {
      const v = s[i + a];
      if (v < b[a]) b[a] = v;
      if (v > b[a + 3]) b[a + 3] = v;
    }
    return b;
  }

  function setup() {
    sy = Math.sin(yaw); cy = Math.cos(yaw); sp = Math.sin(pitch); cp = Math.cos(pitch);
    k = 1; ox = oy = 0;
    let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
    for (const x of [box[0], box[3]]) for (const y of [box[1], box[4]]) for (const z of [box[2], box[5]]) {
      const u = px(x, y), v = py(x, y, z);
      x0 = Math.min(x0, u); x1 = Math.max(x1, u); y0 = Math.min(y0, v); y1 = Math.max(y1, v);
    }
    const w = canvas.width, h = canvas.height, pad = 0.08 * Math.min(w, h);
    k = zoom * Math.min((w - 2 * pad) / Math.max(1, x1 - x0), (h - 2 * pad) / Math.max(1, y1 - y0));
    ox = w / 2 - k * (x0 + x1) / 2 + panX;
    oy = h / 2 - k * (y0 + y1) / 2 + panY;
  }

  function strokes(c, first, last, pick, color, width) {
    const s = prog.seg;
    c.strokeStyle = color; c.lineWidth = width; c.lineCap = c.lineJoin = "round";
    let n = 0, open = -2;
    c.beginPath();
    for (let i = first; i < last; i++) {
      if (!pick(i)) continue;
      const j = 6 * i;
      if (open !== i - 1) c.moveTo(px(s[j], s[j + 1]), py(s[j], s[j + 1], s[j + 2]));
      c.lineTo(px(s[j + 3], s[j + 4]), py(s[j + 3], s[j + 4], s[j + 5]));
      open = i;
      if (++n % 2000 === 0) { c.stroke(); c.beginPath(); open = -2; }
    }
    c.stroke();
  }

  function line(c, a, b, color, width) {
    c.strokeStyle = color; c.lineWidth = width;
    c.beginPath(); c.moveTo(px(a[0], a[1]), py(...a)); c.lineTo(px(b[0], b[1]), py(...b)); c.stroke();
  }

  const dpr = () => window.devicePixelRatio || 1;

  function drawBase() {
    base.width = canvas.width; base.height = canvas.height;
    box = bounds();
    setup();
    const d = dpr();
    let step = 1;
    for (const s of [1, 2, 5, 10, 20, 50, 100, 200, 500]) { step = s; if (s * k >= 34 * d) break; }
    $("grid").textContent = "Grid " + step + " mm";
    const g = [Math.floor(box[0] / step) - 1, Math.floor(box[1] / step) - 1, Math.ceil(box[3] / step) + 1, Math.ceil(box[4] / step) + 1];
    for (let i = g[0]; i <= g[2]; i++) line(bctx, [i * step, g[1] * step, 0], [i * step, g[3] * step, 0], COLOR.grid, d);
    for (let i = g[1]; i <= g[3]; i++) line(bctx, [g[0] * step, i * step, 0], [g[2] * step, i * step, 0], COLOR.grid, d);
    line(bctx, [0, 0, 0], [step, 0, 0], COLOR.x, 2.5 * d);
    line(bctx, [0, 0, 0], [0, step, 0], COLOR.y, 2.5 * d);
    if (mode === "3d") line(bctx, [0, 0, 0], [0, 0, step], COLOR.z, 2.5 * d);
    const n = prog.kind.length;
    strokes(bctx, 0, n, i => !isCut(i), COLOR.rapid, 0.8 * d);
    strokes(bctx, doneSeg, n, isCut, COLOR.todo, 1.4 * d);
    strokes(bctx, 0, doneSeg, isCut, COLOR.done, 2.2 * d);
    baseOld = false;
  }

  // The part of the current line that is behind the tool: up to its segment nearest to the tool
  function partial() {
    const last = at >= 0 && at < prog.end.length ? prog.end[at] : doneSeg;
    let best = -1, bd = Infinity;
    for (let i = doneSeg; i < last; i++) {
      const s = prog.seg, j = 6 * i, dx = s[j + 3] - s[j], dy = s[j + 4] - s[j + 1], dz = s[j + 5] - s[j + 2];
      const l = dx * dx + dy * dy + dz * dz;
      const f = l ? Math.max(0, Math.min(1, ((tool[0] - s[j]) * dx + (tool[1] - s[j + 1]) * dy + (tool[2] - s[j + 2]) * dz) / l)) : 0;
      const e = Math.hypot(s[j] + f * dx - tool[0], s[j + 1] + f * dy - tool[1], s[j + 2] + f * dz - tool[2]);
      if (e < bd - 1e-6) { bd = e; best = i; }
    }
    if (best < 0 || bd > 1) return;     // the tool isn't on this line (yet)
    strokes(ctx, doneSeg, best, isCut, COLOR.done, 2.2 * dpr());
    if (isCut(best)) line(ctx, prog.seg.slice(6 * best, 6 * best + 3), tool, COLOR.done, 2.2 * dpr());
  }

  function drawTool() {
    const d = dpr(), x = px(tool[0], tool[1]), y = py(...tool);
    ctx.strokeStyle = ctx.fillStyle = COLOR.tool; ctx.lineWidth = 2 * d;
    ctx.beginPath();
    if (mode === "top") {
      ctx.arc(x, y, 7 * d, 0, 7);
      for (const [a, b] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) { ctx.moveTo(x + 5 * a * d, y + 5 * b * d); ctx.lineTo(x + 14 * a * d, y + 14 * b * d); }
      ctx.stroke();
    } else {      // a cutter standing on its tip
      ctx.moveTo(x, y); ctx.lineTo(x - 5 * d, y - 14 * d); ctx.lineTo(x - 5 * d, y - 46 * d);
      ctx.lineTo(x + 5 * d, y - 46 * d); ctx.lineTo(x + 5 * d, y - 14 * d); ctx.closePath();
      ctx.globalAlpha = 0.35; ctx.fill(); ctx.globalAlpha = 1; ctx.stroke();
    }
  }

  function draw(now) {
    frame = 0;
    if (!canvas.width) return;
    if (to) {
      const f = from ? Math.min(1, (now - t0) / PERIOD) : 1;
      tool = to.map((v, i) => f === 1 ? v : from[i] + (v - from[i]) * f);
      if (f < 1) again();
    }
    if (baseOld) drawBase();
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(base, 0, 0);
    if (tool) { partial(); drawTool(); }
  }
  function again() { if (!frame) frame = requestAnimationFrame(draw); }
  function redraw() { baseOld = true; again(); }

  // ---- the program next to it. Only the rows in view exist, so a long program is no problem.
  const list = $("code-list"), rows = $("code-rows"), ROW = 22;
  let follow = true;
  function drawRows() {
    const n = prog.lines.length, first = Math.max(0, Math.floor(list.scrollTop / ROW) - 5);
    const last = Math.min(n, first + Math.ceil(list.clientHeight / ROW) + 10), out = [];
    for (let i = first; i < last; i++) {
      const r = document.createElement("div"), b = document.createElement("b");
      b.textContent = prog.num[i] || "";
      r.append(b, prog.lines[i]);
      r.style.top = i * ROW + "px";
      r.className = i === at ? "at" : i < at ? "past" : "";
      out.push(r);
    }
    rows.style.height = n * ROW + "px";
    rows.replaceChildren(...out);
  }
  function showLine() {
    if (follow && list.clientHeight) list.scrollTop = Math.max(0, (at + 0.5) * ROW - list.clientHeight / 2);
    $("follow").hidden = follow;
    drawRows();
  }
  list.addEventListener("scroll", drawRows);
  for (const e of ["wheel", "touchmove", "pointerdown", "keydown"])
    list.addEventListener(e, () => { if (at >= 0) { follow = false; $("follow").hidden = false; } }, {passive: true});
  $("follow").onclick = () => { follow = true; showLine(); };

  // ---- data
  function use(p) {
    prog = p;
    at = -1; doneSeg = 0; follow = true;
    // Cuts are feed moves that reach below Z 0, unless the program has Z 0 at the bottom of the work
    const low = i => p.seg[6 * i + 2] <= 0.001 || p.seg[6 * i + 5] <= 0.001;
    const any = p.kind.some((v, i) => v && low(i));
    isCut = live ? low : any ? i => p.kind[i] === 1 && low(i) : i => p.kind[i] === 1;
    zoom = 1; panX = panY = 0;
    redraw();
    showLine();
  }

  async function load(want) {
    wanted = want;
    $("path-note").textContent = "Loading the program";
    try {
      const r = await fetch("/api/program/" + want, {cache: "no-store"});
      if (!r.ok) throw 0;
      const text = await r.text();
      if (wanted !== want) return;
      id = want; live = false;
      use(parseGcode(text));
    } catch (e) { /* the next status asks again */ }
    if (wanted === want) wanted = null;
  }

  let liveKey = "";
  function watch(j, pos) {       // a job whose program the Pi doesn't have: keep what goes by
    const key = j.source + j.file;
    if (!live || key !== liveKey || j.elapsed < watch.elapsed - 5) { live = true; id = null; liveKey = key; watch.last = null; use(EMPTY()); }
    watch.elapsed = j.elapsed;
    const n = prog.lines.length, a = watch.last;
    if (j.text && (j.text !== prog.lines[n - 1] || j.line !== prog.num[n - 1])) {
      prog.lines.push(j.text); prog.num.push(j.line);
      at = n;
      showLine();
    }
    if (a && Math.hypot(pos[0] - a[0], pos[1] - a[1], pos[2] - a[2]) > 0.005) {
      prog.seg.push(...a, ...pos); prog.kind.push(1);
      doneSeg = prog.kind.length;
      redraw();
    }
    watch.last = pos;
  }

  function update(d) {
    const j = d.job, p = d.program, online = d.link === "online";
    const running = j && !["done", "aborted"].includes(j.state);
    $("path-file").textContent = p ? p.name : j ? j.file || "Job from a PC" : "";
    if (online) {
      from = tool; to = d.wpos; t0 = performance.now();
      ["x", "y", "z"].forEach((a, i) => { $("p" + a).textContent = d.wpos[i].toFixed(3); });
      again();
    }
    if (p) {
      if (p.id !== id) { if (wanted !== p.id) load(p.id); return; }
      let i = -1;
      if (p.done) i = prog.lines.length;
      else if (p.line !== null) {     // the index of that line number
        let lo = 0, hi = prog.num.length;
        while (lo < hi) { const m = (lo + hi) >> 1; if (prog.num[m] < p.line) lo = m + 1; else hi = m; }
        i = lo;
      }
      if (i !== at) {
        const seg = i > 0 ? prog.end[i - 1] : 0;
        if (seg < doneSeg || i < at) { doneSeg = seg; baseOld = true; follow = true; }
        else { if (!baseOld) strokes(bctx, doneSeg, seg, isCut, COLOR.done, 2.2 * dpr()); doneSeg = seg; }
        at = i;
        again();
        showLine();
      }
    } else if (running && online) watch(j, d.wpos);
    else if (!live && id !== null) { id = null; use(EMPTY()); }
    $("path-note").textContent = p || live ? "" : "Nothing to show yet. Tap a file on the touchscreen (Files, Pi) and it appears here.";
  }

  // ---- looking around
  function setMode(m) {
    mode = m;
    [yaw, pitch] = m === "top" ? [0, Math.PI / 2] : [0.5, 0.65];
    zoom = 1; panX = panY = 0;
    $("m-top").setAttribute("aria-pressed", m === "top");
    $("m-3d").setAttribute("aria-pressed", m === "3d");
    $("hint").textContent = m === "top" ? "Drag to move, scroll to zoom" : "Drag to turn, Shift and drag to move, scroll to zoom";
    try { localStorage.setItem("view", m); } catch (e) { /* private window */ }
    redraw();
  }
  $("m-top").onclick = () => setMode("top");
  $("m-3d").onclick = () => setMode("3d");
  $("m-fit").onclick = () => setMode(mode);
  function zoomAt(f, x, y) {
    f = Math.max(0.3, Math.min(200, zoom * f)) / zoom;
    // keep what is under the pointer where it is
    panX = (panX + canvas.width / 2 - x) * f + x - canvas.width / 2;
    panY = (panY + canvas.height / 2 - y) * f + y - canvas.height / 2;
    zoom *= f;
    redraw();
  }
  const where = e => { const r = canvas.getBoundingClientRect(); return [(e.clientX - r.left) * dpr(), (e.clientY - r.top) * dpr()]; };
  canvas.addEventListener("wheel", e => { e.preventDefault(); zoomAt(Math.exp(-e.deltaY * (e.deltaMode ? 0.05 : 0.0015)), ...where(e)); }, {passive: false});
  const down = new Map();
  canvas.addEventListener("pointerdown", e => { canvas.setPointerCapture(e.pointerId); down.set(e.pointerId, where(e)); });
  for (const n of ["pointerup", "pointercancel"]) canvas.addEventListener(n, e => down.delete(e.pointerId));
  canvas.addEventListener("pointermove", e => {
    const a = down.get(e.pointerId);
    if (!a) return;
    const b = where(e), dx = b[0] - a[0], dy = b[1] - a[1];
    down.set(e.pointerId, b);
    if (down.size === 2) {
      const o = [...down].find(([i]) => i !== e.pointerId)[1], gap = p => Math.hypot(p[0] - o[0], p[1] - o[1]);
      panX += dx / 2; panY += dy / 2;
      zoomAt(gap(b) / Math.max(1, gap(a)), (b[0] + o[0]) / 2, (b[1] + o[1]) / 2);
    } else if (mode === "top" || e.shiftKey) { panX += dx; panY += dy; redraw(); }
    else {
      yaw += dx / dpr() * 0.008;
      pitch = Math.max(0.05, Math.min(Math.PI / 2, pitch + dy / dpr() * 0.008));
      redraw();
    }
  });
  new ResizeObserver(() => {
    canvas.width = Math.round(canvas.clientWidth * dpr());
    canvas.height = Math.round(canvas.clientHeight * dpr());
    redraw();
    showLine();
  }).observe(canvas);
  let saved = "top";
  try { saved = localStorage.getItem("view") || "top"; } catch (e) { /* private window */ }
  setMode(saved === "3d" ? "3d" : "top");
  return {update, PERIOD};
})();
