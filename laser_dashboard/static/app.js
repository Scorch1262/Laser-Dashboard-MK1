/* Laser-Dashboard-MK1 – Weboberfläche */
"use strict";

// ===================================================================== Hilfen
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const uid = () => Math.random().toString(36).slice(2, 10);
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const r2 = v => Math.round(v * 100) / 100;
const DEF = { operation: "gravur", power: 50, power_min: 0, speed: 2000, passes: 1, lines_per_mm: 10, dither: "schwellwert", air: false };

let calcBusy = false;
async function api(url, data, method, timeoutMs) {
  const o = { method: method || (data !== undefined ? "POST" : "GET"), headers: {} };
  if (data instanceof FormData) o.body = data;
  else if (data !== undefined) { o.headers["Content-Type"] = "application/json"; o.body = JSON.stringify(data); }
  // Zeitlimit, damit eine hängende Anfrage die Seite nie dauerhaft blockiert
  const ctl = new AbortController();
  const tm = setTimeout(() => ctl.abort(), timeoutMs || 30000);
  o.signal = ctl.signal;
  let r;
  try { r = await fetch(url, o); }
  catch (e) { throw new Error(e.name === "AbortError" ? "Zeitüberschreitung – Server antwortet nicht" : "Server nicht erreichbar"); }
  finally { clearTimeout(tm); }
  let j = null;
  try { j = await r.json(); } catch (e) { /* kein JSON */ }
  if (!r.ok || (j && j.ok === false)) throw new Error((j && j.error) || ("HTTP " + r.status));
  return j;
}
async function act(fn) { try { return await fn(); } catch (e) { toast(e.message, "err"); } }

function h(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "class") e.className = v;
    else if (k === "html") e.innerHTML = v;
    else if (k === "value" || k === "checked" || k === "selected") e[k] = v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat()) if (c !== null && c !== undefined && c !== false) e.append(c.nodeType ? c : document.createTextNode(c));
  return e;
}

function toast(msg, kind = "") {
  const t = h("div", { class: "toast " + kind }, msg);
  $("#toasts").append(t);
  setTimeout(() => t.remove(), kind === "err" ? 7000 : 3500);
}

function modal(title, body, buttons = []) {
  $("#modal-title").textContent = title;
  const b = $("#modal-body"); b.innerHTML = ""; b.append(...[].concat(body));
  const f = $("#modal-foot"); f.innerHTML = "";
  for (const btn of buttons) f.append(btn);
  f.append(h("button", { class: "btn", onclick: closeModal }, "Schließen"));
  $("#modal").classList.remove("hidden");
}
function closeModal() { $("#modal").classList.add("hidden"); }
$("#modal-x").onclick = closeModal;
$("#modal").addEventListener("pointerdown", e => { if (e.target.id === "modal") closeModal(); });

function fmtTime(s) {
  if (!s && s !== 0) return "–";
  s = Math.round(s);
  const hh = Math.floor(s / 3600), mm = Math.floor((s % 3600) / 60), ss = s % 60;
  return (hh ? hh + " h " : "") + (hh || mm ? mm + " min " : "") + ss + " s";
}
function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }

// ===================================================================== Zustand
const S = {
  cfg: null, profiles: [], fonts: [], defFont: null, devices: { serial: [], video: [] },
  ws: { elements: [], default_profile: "pappel-3-gravur" },
  sel: null, zoom: 4, grid: true, camMode: "live", gotoMode: false, state: null,
  jogStep: 1, profRev: 0, consoleSeq: 0, consoleLines: [], tab: "work",
};
const W = () => S.cfg.laser.work_w_mm;
const H = () => S.cfg.laser.work_h_mm;
const byId = id => S.ws.elements.find(e => e.id === id);
const selEl = () => byId(S.sel);

const saveWs = debounce(() => {
  const ws = { default_profile: S.ws.default_profile, elements: S.ws.elements.map(cleanEl) };
  api("/api/workspace", ws).catch(e => toast("Speichern fehlgeschlagen: " + e.message, "err"));
}, 700);

function cleanEl(el) {
  const o = {};
  for (const [k, v] of Object.entries(el)) if (!k.startsWith("_")) o[k] = v;
  return o;
}

function resolve(el) {
  const pid = el.profile || S.ws.default_profile;
  const p = { ...DEF };
  const prof = pid && pid !== "eigen" ? S.profiles.find(x => x.id === pid) : null;
  if (prof) for (const k of Object.keys(DEF)) if (k in prof) p[k] = prof[k];
  if (pid === "eigen" || el.override) Object.assign(p, el.override || {});
  if (el.operation) p.operation = el.operation;
  return { p, name: prof ? prof.name : "Eigene Werte" };
}

// ===================================================================== Tabs
$$(".tabs button").forEach(b => b.onclick = () => showTab(b.dataset.tab));
function showTab(t) {
  S.tab = t;
  $$(".tabs button").forEach(b => b.classList.toggle("active", b.dataset.tab === t));
  $$(".tab").forEach(s => s.classList.toggle("active", s.id === "tab-" + t));
  updateCam();
  if (t === "profiles") renderProfiles();
  if (t === "calib") calibMode(S.calibMode || "cam");
  if (t === "settings") { renderSettings(); loadUpdate(); }
  if (t === "console") renderConsole(true);
}

// ===================================================================== Arbeitsfläche
const stage = $("#stage"), layer = $("#layer"), camImg = $("#cam");
const domMap = new Map();

function layoutStage() {
  stage.style.width = W() * S.zoom + "px";
  stage.style.height = H() * S.zoom + "px";
  $("#zoom-val").textContent = Math.round(S.zoom * 25) + " %";
  drawGrid();
  renderLayer();
  updateHead();
}

function fitZoom() {
  const wrap = $("#stage-wrap");
  const aw = wrap.clientWidth - 50, ah = Math.max(300, window.innerHeight - 200);
  S.zoom = clamp(Math.min(aw / W(), ah / H()), 0.5, 40);
  layoutStage();
}

function drawGrid() {
  const svg = $("#grid"), z = S.zoom;
  let s = "";
  if (S.grid) {
    const step = z < 2 ? 50 : z < 6 ? 10 : 5;
    for (let x = 0; x <= W() + 0.001; x += step) {
      const major = Math.abs(x % 50) < 0.001;
      s += `<line x1="${x * z}" y1="0" x2="${x * z}" y2="${H() * z}" stroke="${major ? "rgba(45,212,191,.35)" : "rgba(45,212,191,.13)"}" stroke-width="1"/>`;
    }
    for (let y = 0; y <= H() + 0.001; y += step) {
      const major = Math.abs(y % 50) < 0.001;
      s += `<line x1="0" y1="${y * z}" x2="${W() * z}" y2="${y * z}" stroke="${major ? "rgba(45,212,191,.35)" : "rgba(45,212,191,.13)"}" stroke-width="1"/>`;
    }
  }
  const lab = z < 2 ? 50 : z < 5 ? 20 : 10;
  for (let x = 0; x <= W() + 0.001; x += lab) s += `<text class="ruler-t" x="${x * z}" y="-8" text-anchor="middle">${x}</text>`;
  for (let y = 0; y <= H() + 0.001; y += lab) s += `<text class="ruler-t" x="-6" y="${y * z + 3}" text-anchor="end">${y}</text>`;
  svg.innerHTML = s;
}

// Live-Bild als Folge von Einzelbildern (statt MJPEG-Dauerverbindung).
// Grund: Safari/iPad-Web-Apps geben MJPEG-Verbindungen nach Aussetzern oft nicht frei; da Browser nur
// ~6 Verbindungen je Server erlauben, kam dann keine Anfrage mehr durch (nur Neuladen half).
// Jedes Einzelbild hat ein Zeitlimit – eine Verbindung kann so nie dauerhaft belegt bleiben.
class CamFeed {
  constructor(img, maxFps = 8) { this.img = img; this.maxFps = maxFps; this.on = false; this.timer = null; this.ctl = null; this.fid = null; this.url = null; this.fails = 0; this.lastOk = 0; }
  start(force) {
    if (this.on && !force) return;
    if (this.on && force) { clearTimeout(this.timer); if (this.ctl) this.ctl.abort(); this.fid = null; }
    this.on = true; this.gen = (this.gen || 0) + 1;
    this.loop(this.gen);
  }
  stop() { this.on = false; clearTimeout(this.timer); if (this.ctl) this.ctl.abort(); this.ctl = null; }
  async loop(gen) {
    if (!this.on || gen !== this.gen) return;
    const t0 = performance.now();
    const ctl = this.ctl = new AbortController();
    const tm = setTimeout(() => ctl.abort(), 4000);
    try {
      const q = this.fid !== null ? `after=${this.fid}&` : "";
      const r = await fetch(`/camera/birdview.jpg?${q}t=${Date.now()}`, { signal: ctl.signal, cache: "no-store" });
      if (!r.ok) throw new Error("HTTP " + r.status);
      const blob = await r.blob();
      const fid = r.headers.get("X-Frame-Id");
      if (fid !== this.fid || fid === "0") {
        const url = URL.createObjectURL(blob), old = this.url;
        this.img.src = url; this.url = url;
        if (old) setTimeout(() => URL.revokeObjectURL(old), 2000);
      }
      this.fid = fid === "0" ? null : fid;
      this.fails = 0; this.lastOk = Date.now();
    } catch (e) {
      this.fails++; this.fid = null;
    } finally { clearTimeout(tm); }
    if (!this.on || gen !== this.gen) return;
    const minGap = 1000 / this.maxFps;
    const wait = this.fails ? Math.min(3000, 400 * this.fails) : Math.max(20, minGap - (performance.now() - t0));
    this.timer = setTimeout(() => this.loop(gen), wait);
  }
}
const feedWork = new CamFeed(camImg), feedMt = new CamFeed($("#mt-img"));
// Sicherheitsnetz: liefert ein laufender Bildabruf 10 s nichts, neu anstoßen
setInterval(() => {
  if (document.hidden) return;
  for (const f of [feedWork, feedMt]) if (f.on && Date.now() - f.lastOk > 10000) { f.lastOk = Date.now(); f.start(true); }
}, 5000);
function updateCam(force) {
  // Kein Bildabruf in versteckten Tabs/Apps im Hintergrund
  const show = S.tab === "work" && S.camMode !== "off" && !document.hidden;
  camImg.classList.toggle("hidden", !show);
  if (show && S.camMode === "live") feedWork.start(force); else feedWork.stop();
  if (show && S.camMode === "still") {
    if (!camImg.dataset.still || force) camImg.dataset.still = "/camera/birdview.jpg?t=" + Date.now();
    if (camImg.getAttribute("src") !== camImg.dataset.still) camImg.src = camImg.dataset.still;
  }
  // Materialtest: immer Live-Bild (auch während gelasert wird)
  const mtShow = S.tab === "calib" && S.calibMode === "test" && !document.hidden;
  if (mtShow) feedMt.start(force); else feedMt.stop();
}
document.addEventListener("visibilitychange", () => {
  updateCam(!document.hidden);
  if (!document.hidden) pollNow();   // zurück aus dem Hintergrund (iPad-App): sofort neu abfragen
});
window.addEventListener("pageshow", () => { updateCam(true); pollNow(); });
window.addEventListener("online", () => { updateCam(true); pollNow(); });
$("#cam-mode").onchange = e => { S.camMode = e.target.value; camImg.dataset.still = ""; localStorage.setItem("camMode", S.camMode); updateCam(); };
$("#cam-refresh").onclick = () => updateCam(true);
$("#cam-opacity").oninput = e => { camImg.style.opacity = e.target.value; };
$("#grid-toggle").onclick = e => { S.grid = !S.grid; e.target.classList.toggle("on", S.grid); drawGrid(); };
$("#goto-toggle").onclick = e => { S.gotoMode = !S.gotoMode; e.target.classList.toggle("on", S.gotoMode); $("#tab-work").classList.toggle("stage-goto", S.gotoMode); };
$("#zoom-in").onclick = () => { S.zoom = clamp(S.zoom * 1.25, 0.5, 40); layoutStage(); };
$("#zoom-out").onclick = () => { S.zoom = clamp(S.zoom / 1.25, 0.5, 40); layoutStage(); };
$("#zoom-fit").onclick = fitZoom;

const ICON = { text: "T", image: "B", shape: "▭", qr: "QR" };

function placeEl(el) {
  let d = domMap.get(el.id);
  if (!d) {
    d = h("div", { class: "el", "data-id": el.id }, h("img", { draggable: "false", alt: "" }));
    layer.append(d); domMap.set(el.id, d);
  }
  const z = S.zoom;
  d.style.left = (el.cx - el.w / 2) * z + "px";
  d.style.top = (el.cy - el.h / 2) * z + "px";
  d.style.width = el.w * z + "px";
  d.style.height = el.h * z + "px";
  d.style.transform = `rotate(${el.rot || 0}deg)`;
  const sel = el.id === S.sel;
  const s = selEl();
  d.classList.toggle("sel", sel);
  d.classList.toggle("group-sel", !sel && !!(s && s.group && s.group === el.group));
  d.classList.toggle("hiddenel", el.visible === false);
  const dim = d.querySelector(".dim");
  if (dim) dim.textContent = `${r2(el.w)} × ${r2(el.h)} mm · ${r2(el.rot || 0)}°`;
  return d;
}

function renderLayer() {
  const ids = new Set(S.ws.elements.map(e => e.id));
  for (const [id, d] of domMap) if (!ids.has(id)) { d.remove(); domMap.delete(id); }
  S.ws.elements.forEach((el, i) => {
    const d = placeEl(el);
    d.style.zIndex = i + 1;
    d.querySelectorAll(".h,.dim").forEach(x => x.remove());
    if (el.id === S.sel) {
      for (const c of ["nw", "ne", "sw", "se", "rot"]) d.append(h("div", { class: "h " + c, "data-h": c }));
      d.append(h("div", { class: "dim" }, `${r2(el.w)} × ${r2(el.h)} mm · ${r2(el.rot || 0)}°`));
    }
    if (!el._purl && !el._loading) requestPreview(el);
  });
}

// ----- Vorschaubilder (vom Server, exakt wie gelasert)
const previewTimers = {};
function previewKey(el) {
  const o = cleanEl(el);
  delete o.cx; delete o.cy; delete o.rot; delete o.name; delete o.visible; delete o.group; delete o.lock_aspect;
  o.w = r2(o.w); o.h = r2(o.h);
  return JSON.stringify([o, S.ws.default_profile, S.profRev]);
}
function requestPreview(el, delay = 250) {
  clearTimeout(previewTimers[el.id]);
  previewTimers[el.id] = setTimeout(async () => {
    const key = previewKey(el);
    if (el._pkey === key) return;
    el._loading = true;
    try {
      const r = await fetch("/api/preview", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ element: cleanEl(el), default_profile: S.ws.default_profile }) });
      if (!r.ok) { const j = await r.json().catch(() => ({})); throw new Error(j.error || "Vorschau fehlgeschlagen"); }
      const url = URL.createObjectURL(await r.blob());
      if (el._purl) URL.revokeObjectURL(el._purl);
      el._purl = url; el._pkey = key;
      const d = domMap.get(el.id);
      if (d) d.querySelector("img").src = url;
    } catch (e) {
      // QR-Codes zeigen Inhaltsfehler im Info-Feld – keine zusätzliche Meldung
      if (el.type !== "qr") toast(`${el.name}: ${e.message}`, "err");
      el._pkey = key;
    }
    el._loading = false;
  }, delay);
}
function refreshAllPreviews() { S.ws.elements.forEach(el => requestPreview(el, 50)); }

// ----- Maus/Touch
let drag = null;
function toMm(e) {
  const r = stage.getBoundingClientRect();
  return { x: (e.clientX - r.left) / S.zoom, y: (e.clientY - r.top) / S.zoom };
}
const groupOf = el => el.group ? S.ws.elements.filter(x => x.group === el.group) : [el];

stage.addEventListener("pointerdown", e => {
  const p = toMm(e);
  const d = e.target.closest(".el");
  if (S.gotoMode) {
    e.preventDefault();
    act(() => api("/api/laser/goto", { x: p.x, y: p.y }));
    return;
  }
  if (!d) { select(null); return; }
  e.preventDefault();
  const el = byId(d.dataset.id);
  if (!el) return;
  const hd = e.target.closest(".h");
  if (S.sel !== el.id) select(el.id);
  if (hd && hd.dataset.h === "rot") drag = { kind: "rot", el };
  else if (hd) drag = { kind: "resize", el, w0: el.w, h0: el.h };
  else drag = { kind: "move", p0: p, items: groupOf(el).map(x => ({ el: x, cx: x.cx, cy: x.cy })) };
  stage.setPointerCapture(e.pointerId);
});
stage.addEventListener("pointermove", e => {
  if (!drag) return;
  const p = toMm(e);
  if (drag.kind === "move") {
    const dx = p.x - drag.p0.x, dy = p.y - drag.p0.y;
    for (const it of drag.items) { it.el.cx = r2(it.cx + dx); it.el.cy = r2(it.cy + dy); placeEl(it.el); }
  } else if (drag.kind === "resize") {
    const el = drag.el, a = -(el.rot || 0) * Math.PI / 180;
    const vx = p.x - el.cx, vy = p.y - el.cy;
    const lx = Math.abs(vx * Math.cos(a) - vy * Math.sin(a)), ly = Math.abs(vx * Math.sin(a) + vy * Math.cos(a));
    if (el.lock_aspect !== false) {
      const s = Math.hypot(lx, ly) / Math.hypot(drag.w0 / 2, drag.h0 / 2);
      el.w = r2(Math.max(0.5, drag.w0 * s)); el.h = r2(Math.max(0.5, drag.h0 * s));
    } else { el.w = r2(Math.max(0.5, 2 * lx)); el.h = r2(Math.max(0.5, 2 * ly)); }
    placeEl(el);
  } else if (drag.kind === "rot") {
    const el = drag.el;
    let ang = Math.atan2(p.y - el.cy, p.x - el.cx) * 180 / Math.PI + 90;
    if (e.shiftKey) ang = Math.round(ang / 15) * 15;
    else { const n = Math.round(ang / 90) * 90; if (Math.abs(ang - n) < 4) ang = n; }
    el.rot = r2(((ang % 360) + 360) % 360);
    placeEl(el);
  }
  syncGeomInputs();
});
const endDrag = () => {
  if (!drag) return;
  if (drag.kind === "resize") requestPreview(drag.el);
  drag = null; saveWs(); renderList();
};
stage.addEventListener("pointerup", endDrag);
stage.addEventListener("pointercancel", endDrag);

document.addEventListener("keydown", e => {
  if (S.tab !== "work" || /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) return;
  const el = selEl();
  if (!el) return;
  const st = e.shiftKey ? 5 : 0.5;
  const mv = { ArrowLeft: [-st, 0], ArrowRight: [st, 0], ArrowUp: [0, -st], ArrowDown: [0, st] }[e.key];
  if (mv) { e.preventDefault(); for (const x of groupOf(el)) { x.cx = r2(x.cx + mv[0]); x.cy = r2(x.cy + mv[1]); placeEl(x); } syncGeomInputs(); saveWs(); }
  else if (e.key === "Delete" || e.key === "Backspace") { e.preventDefault(); removeEl(el); }
  else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "d") { e.preventDefault(); duplicateEl(el); }
});

function select(id) {
  S.sel = id;
  renderLayer(); renderList(); renderProps();
}

// ----- Elemente anlegen
function addEl(el) {
  el = { id: uid(), rot: 0, profile: "", operation: "", visible: true, lock_aspect: true, ...el };
  el.name = el.name || ({ text: "Text", image: "Bild", shape: "Form", qr: "QR-Code" }[el.type]) + " " + (S.ws.elements.length + 1);
  S.ws.elements.push(el);
  select(el.id); saveWs();
  return el;
}
function removeEl(el) {
  const items = el.group && confirm("Ganze Gruppe löschen? (Abbrechen = nur dieses Element)") ? groupOf(el) : [el];
  S.ws.elements = S.ws.elements.filter(x => !items.includes(x));
  select(null); saveWs();
}
function duplicateEl(el) {
  const c = JSON.parse(JSON.stringify(cleanEl(el)));
  c.id = uid(); c.cx += 5; c.cy += 5; c.name = el.name + " Kopie"; delete c.group;
  addEl(c);
}
async function fitText(el) {
  const j = await api("/api/measure", cleanEl(el));
  if (el.lock_aspect !== false) { el.w = r2(el.h * j.aspect); placeEl(el); syncGeomInputs(); }
  requestPreview(el); saveWs();
}

$("#add-text").onclick = () => {
  const el = addEl({ type: "text", text: "Text", font: S.defFont, align: "center", line_spacing: 1, cx: W() / 2, cy: H() / 2, w: 30, h: 10 });
  act(() => fitText(el));
};
$("#add-qr").onclick = () => {
  const size = Math.round(Math.min(30, W() * 0.4, H() * 0.4));
  const el = addEl({ type: "qr", qr_mode: "text", text: "https://example.com", qr_ecl: "M", qr_border: 2, invert: false,
    wifi_ssid: "", wifi_pw: "", wifi_enc: "WPA", wifi_hidden: false,
    cx: W() / 2, cy: H() / 2, w: size, h: size, lock_aspect: true });
  qrRefresh(el);
};
// QR-Inhalt prüfen und Kennzahlen holen (Version, Module, Modulgröße)
async function qrRefresh(el) {
  try {
    const j = await api("/api/measure", cleanEl(el));
    el._qr = j.qr; el._qrErr = "";
  } catch (e) { el._qr = null; el._qrErr = e.message; }
  qrInfoUpdate(el);
  requestPreview(el); saveWs();
}
function qrInfoUpdate(el) {
  const box = $("#qr-info");
  if (!box || S.sel !== el.id) return;
  if (el._qrErr) { box.className = "qr-info err"; box.textContent = "⚠ " + el._qrErr; return; }
  if (!el._qr) { box.className = "qr-info"; box.textContent = "…"; return; }
  const mm = el.w / el._qr.total;
  const tooSmall = mm < 0.5;
  box.className = "qr-info" + (tooSmall ? " warn" : "");
  box.innerHTML = `Version ${el._qr.version} · ${el._qr.modules}×${el._qr.modules} Module · Modul ${mm.toFixed(2).replace(".", ",")} mm` +
    (tooSmall ? `<br>⚠ Module sehr klein – zum sicheren Scannen mind. ${Math.ceil(el._qr.total * 0.5)} mm groß machen, kürzeren Text oder niedrigere Fehlerkorrektur wählen.` : "");
}
$("#add-rect").onclick = () => addEl({ type: "shape", shape: "rect", filled: false, stroke_mm: 0.5, cx: W() / 2, cy: H() / 2, w: 40, h: 30, lock_aspect: false });
$("#add-ellipse").onclick = () => addEl({ type: "shape", shape: "ellipse", filled: false, stroke_mm: 0.5, cx: W() / 2, cy: H() / 2, w: 30, h: 30, lock_aspect: true });
$("#image-file").onchange = async e => {
  const f = e.target.files[0]; e.target.value = "";
  if (!f) return;
  await act(async () => {
    const fd = new FormData(); fd.append("file", f);
    toast("Bild wird hochgeladen …");
    const j = await api("/api/upload", fd);
    const w = Math.min(60, W() * 0.6), hgt = w / j.aspect;
    const s = Math.min(1, (H() * 0.8) / hgt);
    addEl({ type: "image", file: j.file, original: j.original, name: j.original, brightness: 0, contrast: 0, threshold: 128,
      invert: false, cx: W() / 2, cy: H() / 2, w: r2(w * s), h: r2(hgt * s) });
  });
};

// ----- Ebenenliste
function renderList() {
  const box = $("#el-list"); box.innerHTML = "";
  $("#el-count").textContent = S.ws.elements.length ? `(${S.ws.elements.length})` : "";
  [...S.ws.elements].reverse().forEach(el => {
    const op = resolve(el).p.operation;
    box.append(h("div", { class: "el-item" + (el.id === S.sel ? " sel" : ""), onclick: () => select(el.id) },
      h("span", { class: "ic" }, el.type === "shape" && el.shape === "ellipse" ? "◯" : ICON[el.type]),
      h("span", { class: "nm" }, el.name),
      h("span", { class: "op", style: `color:${op === "schnitt" ? "var(--teal)" : "var(--amber)"}` }, op === "schnitt" ? "SCHNITT" : "GRAVUR"),
      h("button", { class: "eye", title: "Ein-/ausblenden (ausgeblendete werden nicht gelasert)",
        onclick: ev => { ev.stopPropagation(); el.visible = el.visible === false; placeEl(el); renderList(); saveWs(); } },
        el.visible === false ? "◌" : "●")));
  });
  if (!S.ws.elements.length) box.append(h("div", { class: "muted small", style: "padding:6px" }, "Noch keine Elemente."));
}

// ----- Eigenschaften
function lab(text, input, help) { return h("label", { class: "f" }, text, input, help ? h("span", { class: "help" }, help) : null); }
function numIn(get, set, o = {}) {
  return h("input", { type: "number", step: o.step || "0.1", min: o.min, max: o.max, value: get(), "data-geo": o.geo,
    oninput: e => { const v = parseFloat(e.target.value); if (!isNaN(v)) { set(v); o.after && o.after(); } } });
}
function selectIn(options, value, onchange) {
  return h("select", { onchange: e => onchange(e.target.value) },
    options.map(o => Array.isArray(o) ? h("option", { value: o[0], selected: String(o[0]) === String(value) }, o[1]) : o));
}
function profileOptions(value, withSpecial) {
  const cats = {};
  for (const p of S.profiles) (cats[p.builtin ? p.kategorie : "Eigene Profile"] ||= []).push(p);
  const opts = [];
  if (withSpecial) { opts.push(h("option", { value: "", selected: !value }, "Standard der Arbeitsfläche")); opts.push(h("option", { value: "eigen", selected: value === "eigen" }, "Eigene Werte (nur dieses Element)")); }
  for (const [c, list] of Object.entries(cats)) opts.push(h("optgroup", { label: c }, list.map(p => h("option", { value: p.id, selected: p.id === value }, p.name))));
  return opts;
}

function syncGeomInputs() {
  const el = selEl(); if (!el) return;
  for (const inp of $$("#props [data-geo]")) {
    if (document.activeElement === inp) continue;
    inp.value = r2(el[inp.dataset.geo] || 0);
  }
  if (el.type === "qr") qrInfoUpdate(el);   // Modulgröße bei Größenänderung aktualisieren
}

function renderProps() {
  const box = $("#props"); box.innerHTML = "";
  const el = selEl();
  if (!el) { box.append(h("div", { class: "muted small" }, "Element auf der Arbeitsfläche oder in der Liste auswählen. Pfeiltasten verschieben (Umschalt = 5 mm), Entf löscht.")); return; }
  const changed = (preview = true) => { placeEl(el); if (preview) requestPreview(el); saveWs(); };
  box.append(lab("Name", h("input", { type: "text", value: el.name, oninput: e => { el.name = e.target.value; saveWs(); renderListSoon(); } })));

  if (el.type === "text") {
    const refit = debounce(() => act(() => fitText(el)), 300);
    box.append(h("div", { class: "props-sec" }, "Text"));
    box.append(h("textarea", { rows: 3, value: el.text, oninput: e => { el.text = e.target.value; refit(); } }));
    box.append(lab("Schriftart", selectIn(S.fonts.map(f => [f, f]), el.font, v => { el.font = v; refit(); })));
    box.append(h("div", { class: "grid2" },
      lab("Ausrichtung", selectIn([["left", "Links"], ["center", "Mitte"], ["right", "Rechts"]], el.align, v => { el.align = v; refit(); })),
      lab("Zeilenabstand", numIn(() => el.line_spacing || 1, v => { el.line_spacing = clamp(v, 0.5, 3); }, { step: "0.1", after: refit }))));
  }
  if (el.type === "image") {
    box.append(h("div", { class: "props-sec" }, "Bild"));
    box.append(h("div", { class: "small muted" }, el.original || el.file));
    const rng = (label, key, min, max) => lab(`${label}: ${el[key] || 0}`, h("input", { type: "range", min, max, value: el[key] || 0,
      oninput: e => { el[key] = parseInt(e.target.value); e.target.parentElement.firstChild.textContent = `${label}: ${el[key]}`; requestPreview(el, 400); saveWs(); } }));
    box.append(rng("Helligkeit", "brightness", -100, 100), rng("Kontrast", "contrast", -100, 100));
    box.append(lab(`Schwellwert: ${el.threshold ?? 128}`, h("input", { type: "range", min: 1, max: 254, value: el.threshold ?? 128,
      oninput: e => { el.threshold = parseInt(e.target.value); e.target.parentElement.firstChild.textContent = `Schwellwert: ${el.threshold}`; requestPreview(el, 400); saveWs(); } }),
      "Wirkt bei Rastermodus „Schwellwert“ und beim Schneiden (Konturerkennung)."));
    box.append(h("div", { class: "row" },
      h("label", { class: "chk" }, h("input", { type: "checkbox", checked: !!el.invert, onchange: e => { el.invert = e.target.checked; changed(); } }), "Invertieren"),
      h("label", { class: "chk" }, h("input", { type: "checkbox", checked: !!el.mirror, onchange: e => { el.mirror = e.target.checked; changed(); } }), "Spiegeln")));
  }
  if (el.type === "shape") {
    box.append(h("div", { class: "props-sec" }, "Form"));
    box.append(h("div", { class: "grid2" },
      lab("Form", selectIn([["rect", "Rechteck"], ["ellipse", "Ellipse/Kreis"]], el.shape, v => { el.shape = v; changed(); renderList(); })),
      lab("Linie mm", numIn(() => el.stroke_mm, v => { el.stroke_mm = clamp(v, 0.1, 20); }, { step: "0.1", after: () => changed() }))));
    box.append(h("label", { class: "chk" }, h("input", { type: "checkbox", checked: !!el.filled, onchange: e => { el.filled = e.target.checked; changed(); } }), "Gefüllt (nur Gravur)"));
  }
  if (el.type === "qr") {
    const re = debounce(() => qrRefresh(el), 350);
    box.append(h("div", { class: "props-sec" }, "QR-Code"));
    box.append(lab("Inhalt", selectIn([["text", "Text / Link"], ["wifi", "WLAN-Zugang"]], el.qr_mode || "text",
      v => { el.qr_mode = v; renderProps(); qrRefresh(el); })));
    if ((el.qr_mode || "text") === "wifi") {
      box.append(lab("WLAN-Name (SSID)", h("input", { type: "text", value: el.wifi_ssid || "", oninput: e => { el.wifi_ssid = e.target.value; re(); } })));
      box.append(h("div", { class: "grid2" },
        lab("Verschlüsselung", selectIn([["WPA", "WPA/WPA2/WPA3"], ["WEP", "WEP"], ["nopass", "offen"]], el.wifi_enc || "WPA",
          v => { el.wifi_enc = v; re(); })),
        lab("Passwort", h("input", { type: "text", value: el.wifi_pw || "", autocomplete: "off", oninput: e => { el.wifi_pw = e.target.value; re(); } }))));
      box.append(h("label", { class: "chk" }, h("input", { type: "checkbox", checked: !!el.wifi_hidden, onchange: e => { el.wifi_hidden = e.target.checked; re(); } }), "Verstecktes Netzwerk"));
      box.append(h("div", { class: "help" }, "Handykamera auf den Code halten → „Mit WLAN verbinden“. Hinweis: Das Passwort steht lesbar im Projekt und im QR-Code."));
    } else {
      box.append(h("textarea", { rows: 3, placeholder: "Link (https://…) oder beliebiger Text", value: el.text || "",
        oninput: e => { el.text = e.target.value; re(); } }));
    }
    box.append(h("div", { class: "grid2" },
      lab("Fehlerkorrektur", selectIn([["L", "L – 7 %"], ["M", "M – 15 %"], ["Q", "Q – 25 %"], ["H", "H – 30 %"]], el.qr_ecl || "M",
        v => { el.qr_ecl = v; qrRefresh(el); })),
      lab("Ruhezone (Module)", numIn(() => el.qr_border ?? 2, v => { el.qr_border = clamp(Math.round(v), 0, 10); }, { step: "1", min: 0, max: 10, after: re }))));
    box.append(h("div", { class: "help" }, "Höhere Fehlerkorrektur bleibt trotz Brandflecken oder Kratzern lesbar, braucht aber mehr Module. Ruhezone: heller Rand um den Code (2–4 Module)."));
    box.append(h("label", { class: "chk" }, h("input", { type: "checkbox", checked: !!el.invert, onchange: e => { el.invert = e.target.checked; changed(); } }),
      "Invertieren (für Material, das hell graviert)"));
    box.append(h("div", { class: "help" }, "Für Schiefer, eloxiertes Alu, lackiertes Metall oder dunkles Acryl: dort wird die Gravur hell – dann invertieren."));
    box.append(h("div", { id: "qr-info", class: "qr-info" }, "…"));
    setTimeout(() => el._qr || el._qrErr ? qrInfoUpdate(el) : qrRefresh(el), 0);
  }
  if (el.type === "text") box.append(h("label", { class: "chk" }, h("input", { type: "checkbox", checked: !!el.mirror, onchange: e => { el.mirror = e.target.checked; changed(); } }), "Spiegeln (z. B. für Stempel)"));

  // Geometrie
  box.append(h("div", { class: "props-sec" }, "Position & Größe (mm)"));
  const geoAfter = () => { for (const x of [el]) placeEl(x); saveWs(); };
  const sizeSet = (key) => v => {
    v = Math.max(0.5, v);
    if (el.lock_aspect !== false) { const ratio = el.w / el.h; if (key === "w") { el.w = v; el.h = r2(v / ratio); } else { el.h = v; el.w = r2(v * ratio); } }
    else el[key] = v;
    syncGeomInputs();
  };
  const moveSet = (key) => v => { const d = v - el[key]; for (const x of groupOf(el)) { x[key] = r2(x[key] + d); placeEl(x); } };
  box.append(h("div", { class: "grid2" },
    lab("Mitte X", numIn(() => el.cx, moveSet("cx"), { geo: "cx", after: geoAfter })),
    lab("Mitte Y", numIn(() => el.cy, moveSet("cy"), { geo: "cy", after: geoAfter })),
    lab("Breite", numIn(() => el.w, sizeSet("w"), { geo: "w", min: 0.5, after: () => { placeEl(el); requestPreview(el, 500); saveWs(); } })),
    lab("Höhe", numIn(() => el.h, sizeSet("h"), { geo: "h", min: 0.5, after: () => { placeEl(el); requestPreview(el, 500); saveWs(); } })),
    lab("Drehung °", numIn(() => el.rot || 0, v => { el.rot = ((v % 360) + 360) % 360; }, { geo: "rot", step: "1", after: geoAfter })),
    el.type === "qr" ? h("div", { class: "help", style: "display:flex;align-items:flex-end" }, "QR-Codes bleiben quadratisch") :
    h("div", { style: "display:flex;align-items:flex-end" }, h("label", { class: "chk" },
      h("input", { type: "checkbox", checked: el.lock_aspect !== false, onchange: e => { el.lock_aspect = e.target.checked; saveWs(); } }), "Seitenverh. sperren"))));
  box.append(h("div", { class: "row" },
    h("button", { class: "btn sm", onclick: () => { const d = W() / 2 - el.cx; groupOf(el).forEach(x => { x.cx = r2(x.cx + d); placeEl(x); }); syncGeomInputs(); saveWs(); } }, "⇔ Mittig"),
    h("button", { class: "btn sm", onclick: () => { const d = H() / 2 - el.cy; groupOf(el).forEach(x => { x.cy = r2(x.cy + d); placeEl(x); }); syncGeomInputs(); saveWs(); } }, "⇕ Mittig"),
    S.state && S.state.laser.connected ? h("button", { class: "btn sm", title: "Element auf aktuelle Laserkopf-Position setzen",
      onclick: () => { const [x, y] = S.state.laser.head_design; const dx = x - el.cx, dy = y - el.cy; groupOf(el).forEach(g => { g.cx = r2(g.cx + dx); g.cy = r2(g.cy + dy); placeEl(g); }); syncGeomInputs(); saveWs(); } }, "⌖ Auf Kopf") : null));

  // Laser
  box.append(h("div", { class: "props-sec" }, "Laser"));
  box.append(lab("Profil / Material", h("select", {
    onchange: e => {
      const v = e.target.value;
      if (v === "eigen") el.override = { ...resolve(el).p };
      else delete el.override;
      el.profile = v; changed(); renderProps(); renderList();
    } }, profileOptions(el.profile || "", true))));
  box.append(lab("Vorgang", selectIn([["", "laut Profil"], ["gravur", "Gravur (Fläche/Raster)"], ["schnitt", "Schnitt (Kontur)"]], el.operation || "",
    v => { el.operation = v; changed(); renderProps(); renderList(); })));
  const r = resolve(el);
  if ((el.profile || "") === "eigen") {
    const o = el.override;
    const set = (k, v) => { o[k] = v; requestPreview(el, 400); saveWs(); };
    box.append(h("div", { class: "grid2" },
      lab("Leistung %", numIn(() => o.power, v => set("power", clamp(v, 0, 100)), { step: "1" })),
      lab("mm/min", numIn(() => o.speed, v => set("speed", clamp(v, 10, S.cfg.laser.max_speed)), { step: "50" })),
      lab("Durchgänge", numIn(() => o.passes, v => set("passes", clamp(Math.round(v), 1, 50)), { step: "1" })),
      lab("Linien/mm", numIn(() => o.lines_per_mm, v => set("lines_per_mm", clamp(v, 1, 25)), { step: "1" }))));
    box.append(h("div", { class: "grid2" },
      lab("Rastermodus", selectIn([["schwellwert", "Schwellwert"], ["dithering", "Dithering"], ["graustufen", "Graustufen"]], o.dither, v => set("dither", v))),
      lab("Min-Leistung %", numIn(() => o.power_min || 0, v => set("power_min", clamp(v, 0, 100)), { step: "1" }))));
    box.append(h("label", { class: "chk" }, h("input", { type: "checkbox", checked: !!o.air, onchange: e => set("air", e.target.checked) }), "Luftunterstützung"));
  } else {
    box.append(h("div", { class: "small mono muted" },
      `${r.p.operation === "schnitt" ? "Schnitt" : "Gravur"} · ${r.p.power} % · ${r.p.speed} mm/min · ${r.p.passes}× · ${r.p.lines_per_mm} L/mm · ${r.p.dither}`));
  }
  box.append(h("div", { class: "sep" }));
  box.append(h("div", { class: "row" },
    h("button", { class: "btn sm", onclick: () => duplicateEl(el) }, "Duplizieren"),
    h("button", { class: "btn sm", onclick: () => { const i = S.ws.elements.indexOf(el); S.ws.elements.splice(i, 1); S.ws.elements.push(el); renderLayer(); renderList(); saveWs(); } }, "Nach vorn"),
    el.group ? h("button", { class: "btn sm", onclick: () => { groupOf(el).forEach(x => delete x.group); renderLayer(); renderProps(); saveWs(); } }, "Gruppe auflösen") : null,
    h("span", { class: "grow" }),
    h("button", { class: "btn sm danger", onclick: () => removeEl(el) }, "Löschen")));
}
const renderListSoon = debounce(renderList, 300);

// ===================================================================== Maschine
function renderJogSteps() {
  const box = $("#jog-steps"); box.innerHTML = "";
  for (const s of [0.1, 1, 5, 10, 50]) box.append(h("button", { class: "chip" + (S.jogStep === s ? " on" : ""), onclick: () => { S.jogStep = s; renderJogSteps(); } }, s + " mm"));
}
$$("[data-jog]").forEach(b => b.onclick = () => {
  const [sx, sy] = b.dataset.jog.split(",").map(Number);
  const yDir = S.cfg.laser.origin === "oben_links" ? -1 : 1;
  act(() => api("/api/laser/jog", { dx: sx * S.jogStep, dy: sy * S.jogStep * yDir, feed: parseFloat($("#jog-feed").value) || S.cfg.laser.jog_speed }));
});
document.addEventListener("click", e => {
  const b = e.target.closest("[data-action]");
  if (!b) return;
  const a = b.dataset.action;
  if (a === "set_origin" && !confirm("Aktuelle Kopfposition als Nullpunkt setzen?\nHinweis: Die Kamera-Kalibrierung bezieht sich auf den bisherigen Nullpunkt.")) return;
  if (a === "laser_mode" && !confirm("Laser-Modus aktivieren ($32=1)? Empfohlen für alle Diodenlaser.")) return;
  act(async () => { await api("/api/laser/action", { action: a }); });
});
$("#btn-connect").onclick = () => act(async () => {
  if (S.state && S.state.laser.connected) { await api("/api/laser/disconnect", {}); toast("Getrennt"); }
  else { const j = await api("/api/laser/connect", {}); toast("Verbunden: " + j.port); }
});
$("#default-profile").onchange = e => { S.ws.default_profile = e.target.value; saveWs(); refreshAllPreviews(); renderList(); if (S.sel) renderProps(); };
function wsPayload(name) { return { workspace: { default_profile: S.ws.default_profile, elements: S.ws.elements.map(cleanEl) }, name }; }

function estimateText(st) {
  return `Geschätzt <b>${fmtTime(st.estimate_s)}</b> · ${st.lines.toLocaleString("de-DE")} Zeilen<br>` +
    (st.elements.length <= 6
      ? st.elements.map(e => `• ${e.name}: ${e.profile} (${e.operation}, ${e.info}) ~${fmtTime(e.time_s)}`)
      : Object.values(st.elements.reduce((a, e) => {
          const k = e.profile + "|" + e.operation;
          (a[k] ||= { n: 0, t: 0, profile: e.profile, operation: e.operation }).n++; a[k].t += e.time_s; return a;
        }, {})).map(g => `• ${g.n}× ${g.profile} (${g.operation}) ~${fmtTime(g.t)}`)).join("<br>");
}
$("#btn-estimate").onclick = e => act(() => withCalc(e.currentTarget, async () => {
  $("#estimate-out").textContent = "Berechne …";
  const j = await api("/api/job/estimate", wsPayload("Auftrag"), undefined, 900000);
  $("#estimate-out").innerHTML = estimateText(j.stats);
}));
$("#btn-frame").onclick = () => act(async () => { await api("/api/job/frame", wsPayload("Rahmen")); toast("Rahmen wird abgefahren"); });
$("#btn-gcode-dl").onclick = () => act(async () => {
  const r = await fetch("/api/job/gcode", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(wsPayload("Auftrag")) });
  if (!r.ok) { const j = await r.json().catch(() => ({})); throw new Error(j.error || "Fehler"); }
  const a = h("a", { href: URL.createObjectURL(await r.blob()), download: "auftrag.gcode" }); a.click();
});
$("#gcode-file").onchange = e => {
  const f = e.target.files[0]; e.target.value = "";
  if (!f) return;
  safetyDialog(`G-Code-Datei „${f.name}“ ausführen`, null, () => act(async () => {
    const fd = new FormData(); fd.append("file", f);
    const j = await api("/api/job/upload_gcode", fd); toast(`Gestartet (${j.lines} Zeilen)`);
  }));
};
async function withCalc(btn, fn) {
  if (calcBusy) { toast("Berechnung läuft bereits …", "warn"); return; }
  calcBusy = true;
  const old = btn.innerHTML;
  btn.disabled = true; btn.innerHTML = "⏳ Berechne G-Code …";
  try { return await fn(); }
  finally { calcBusy = false; btn.innerHTML = old; btn.disabled = false; }
}
$("#btn-start").onclick = e => act(() => withCalc(e.currentTarget, async () => {
  const j = await api("/api/job/estimate", wsPayload("Auftrag"), undefined, 900000);
  $("#estimate-out").innerHTML = estimateText(j.stats);
  safetyDialog("Lasern starten", j.stats, () => act(async () => {
    const name = $("#job-name").value || "Auftrag";
    await api("/api/job/start", wsPayload(name)); toast("Auftrag wird gestartet");
  }));
}));
function safetyDialog(title, stats, onStart) {
  const checks = ["Schutzhaube/Schutzbrille: niemand schaut ungeschützt in den Laser",
    "Material liegt flach, ist fixiert und der Fokus ist eingestellt",
    "Ich bleibe während des Laserns in der Nähe (Brandgefahr), Absaugung/Lüftung läuft"];
  const start = h("button", { class: "btn primary", disabled: true, onclick: () => { closeModal(); onStart(); } }, "▶ Jetzt starten");
  const boxes = checks.map(c => h("label", { class: "chk" }, h("input", { type: "checkbox", onchange: () => { start.disabled = !boxes.every(b => b.querySelector("input").checked); } }), c));
  modal(title, [
    h("div", { class: "safety" }, h("b", {}, "Sicherheit"), ...boxes),
    stats ? lab("Name des Auftrags", h("input", { type: "text", id: "job-name", value: "Auftrag " + new Date().toLocaleTimeString("de-DE") })) : null,
    stats ? h("div", { class: "small", html: estimateText(stats) }) : null,
  ].filter(Boolean), [start]);
}
$("#btn-pause").onclick = () => act(() => api("/api/laser/action", { action: "pause" }));
$("#btn-resume").onclick = () => act(() => api("/api/laser/action", { action: "resume" }));
$("#btn-stop").onclick = () => act(() => api("/api/laser/action", { action: "stop" }));

function updateHead() {
  const hd = $("#head"), st = S.state;
  if (!st || !st.laser.connected) { hd.classList.add("hidden"); return; }
  const [x, y] = st.laser.head_design;
  hd.classList.remove("hidden");
  hd.style.left = x * S.zoom + "px"; hd.style.top = y * S.zoom + "px";
}

function pill(id, text, cls) { const p = $(id); p.textContent = text; p.className = "pill " + (cls || ""); }

let pollTimer = null, polling = false;
function pollNow() { if (!polling) { clearTimeout(pollTimer); poll(); } }
async function poll() {
  polling = true;
  try {
    const st = await api("/api/state", undefined, undefined, 8000);
    const prevJob = S.state && S.state.laser.job;
    S.state = st;
    const L = st.laser, s = L.status, j = L.job;
    if (S.serverDown) { S.serverDown = false; updateCam(true); toast("Verbindung zum Dashboard wiederhergestellt"); }
    pill("#pill-conn", L.connected ? "Laser verbunden" : L.reconnecting ? "Laser: verbinde neu …" : "Laser getrennt",
      L.connected ? "ok" : L.reconnecting ? "warn" : "bad");
    const sy = st.system || {};
    $("#pill-power").classList.toggle("hidden", !sy.text);
    pill("#pill-power", "⚡ " + (sy.text || ""), sy.undervoltage_now || sy.throttled_now ? "bad" : "warn");
    $("#pill-power").classList.toggle("hidden", !sy.text);
    $("#m-pi").textContent = sy.pi ? `${sy.temp_c ?? "–"} °C · Last ${sy.load ?? "–"}` : (sy.load != null ? `Last ${sy.load}` : "–");
    const base = s.state.split(":")[0];
    pill("#pill-state", s.state_text, base === "Idle" ? "ok" : base === "Alarm" || base === "Keine Antwort" ? "bad" : L.connected ? "warn" : "");
    $("#pill-pos").textContent = `X ${s.wpos[0].toFixed(1)}  Y ${s.wpos[1].toFixed(1)}`;
    pill("#pill-cam", st.camera.live ? "Kamera" : "Kamera: verbinde neu …", st.camera.live ? (st.calibrated ? "ok" : "warn") : "bad");
    if (st.camera.live && S.camWasDown && S.camMode === "live") updateCam(true);
    S.camWasDown = !st.camera.live;
    $("#pill-update").classList.toggle("hidden", !st.update_available);
    $("#pill-update").textContent = "Update v" + (st.update_latest || "");
    $("#btn-connect").textContent = L.connected ? "Trennen" : "Verbinden";
    $("#m-state").textContent = s.state_text;
    $("#m-pos").textContent = `${s.wpos[0].toFixed(2)} / ${s.wpos[1].toFixed(2)}`;
    $("#m-feed").textContent = `${Math.round(s.feed)} mm/min · S ${Math.round(s.spindle)}`;
    $("#m-port").textContent = L.port || "–";
    $("#m-fw").textContent = L.version || "–";
    $("#lasermode-warn").classList.toggle("hidden", !(L.connected && L.laser_mode === "0"));
    const alarm = L.alarm || (base === "Alarm" ? "Steuerung im Alarm-Zustand" : "");
    $("#alarm-bar").classList.toggle("hidden", !alarm);
    $("#alarm-text").textContent = alarm;
    $("#calib-hint").classList.toggle("hidden", st.calibrated);
    // Auftrag
    const labels = { "keiner": "Kein Auftrag", "läuft": "Läuft", "pausiert": "Pausiert", "fertig": "Fertig", "gestoppt": "Gestoppt", "abgebrochen": "Abgebrochen" };
    const prep = st.prep || {};
    if (prep.active) {
      $("#job-state").textContent = "Wird vorbereitet · " + prep.name;
      $("#job-state").style.color = "var(--amber)";
    } else {
      $("#job-state").textContent = (labels[j.state] || j.state) + (j.name ? " · " + j.name : "");
      $("#job-state").style.color = j.state === "fertig" ? "var(--green)" : j.active ? "var(--amber)" : j.state === "keiner" ? "var(--muted)" : "var(--red)";
    }
    if (S.prepWas && !prep.active && prep.error) toast("Auftrag nicht gestartet: " + prep.error, "err");
    S.prepWas = prep.active;
    $("#job-bar").style.width = j.progress + "%";
    $("#job-pct").textContent = j.total ? j.progress.toFixed(1) + " %" : "";
    $("#job-elapsed").textContent = j.start ? fmtTime(j.elapsed_s) : "–";
    $("#job-remaining").textContent = j.active ? fmtTime(j.remaining_s) : "–";
    $("#job-errors").textContent = j.error_count ? `${j.error_count} Fehlermeldung(en): ${j.errors.slice(-2).join(" | ")}` : (j.state !== "fertig" && j.message && !j.active ? j.message : "");
    if (!calcBusy) $("#btn-start").disabled = !L.connected || j.active || prep.active;
    $("#btn-frame").disabled = !L.connected || j.active;
    $("#btn-pause").disabled = !j.active || j.paused;
    $("#btn-resume").disabled = !(j.active && j.paused) && base !== "Hold";
    $("#btn-stop").disabled = !L.connected && !prep.active;
    if (prevJob && prevJob.active && !j.active) toast(`Auftrag ${labels[j.state] || j.state}: ${j.message}`, j.state === "fertig" ? "" : "warn");
    updateHead();
  } catch (e) {
    pill("#pill-conn", "Dashboard: verbinde neu …", "bad");
    S.serverDown = true;
  }
  polling = false;
  clearTimeout(pollTimer);
  pollTimer = setTimeout(poll, S.serverDown ? 1500 : 600);
}

// ===================================================================== Konsole
async function pollConsole() {
  try {
    const lines = await api("/api/console?since=" + S.consoleSeq, undefined, undefined, 8000);
    if (lines.length) {
      S.consoleSeq = lines[lines.length - 1].n;
      S.consoleLines.push(...lines);
      if (S.consoleLines.length > 2000) S.consoleLines.splice(0, S.consoleLines.length - 2000);
      if (S.tab === "console") renderConsole(false, lines);
    }
  } catch (e) { /* still */ }
  setTimeout(pollConsole, 1000);
}
function conLine(c) {
  return h("div", { class: "c-" + c.k }, h("span", { class: "c-t" }, c.t), (c.k === "tx" ? "› " : "") + c.m);
}
function renderConsole(full, add) {
  const out = $("#console-out"), showOk = $("#con-ok").checked;
  const atBottom = out.scrollTop + out.clientHeight >= out.scrollHeight - 30;
  if (full) { out.innerHTML = ""; add = S.consoleLines; }
  for (const c of add) if (showOk || !(c.k === "rx" && c.m === "ok")) out.append(conLine(c));
  if (full || atBottom) out.scrollTop = out.scrollHeight;
}
const conSend = () => {
  const v = $("#con-in").value.trim(); if (!v) return;
  act(() => api("/api/laser/command", { cmd: v })); $("#con-in").value = "";
};
$("#con-send").onclick = conSend;
$("#con-in").onkeydown = e => { if (e.key === "Enter") conSend(); };
$$("[data-cmd]").forEach(b => b.onclick = () => act(() => api("/api/laser/command", { cmd: b.dataset.cmd })));
$("#con-clear").onclick = () => { S.consoleLines = []; renderConsole(true); };
$("#con-ok").onchange = () => renderConsole(true);

// ===================================================================== Profile
async function loadProfiles() {
  S.profiles = await api("/api/profiles");
  S.profRev++;
  const sel = $("#default-profile"); sel.innerHTML = "";
  sel.append(...profileOptions(S.ws.default_profile, false));
  const cats = [...new Set(S.profiles.map(p => p.builtin ? p.kategorie : "Eigene Profile"))];
  const pc = $("#prof-cat"), cur = pc.value; pc.innerHTML = "";
  pc.append(h("option", { value: "" }, "Alle Kategorien"), ...cats.map(c => h("option", { value: c, selected: c === cur }, c)));
}
function renderProfiles() {
  const box = $("#prof-list"); box.innerHTML = "";
  const q = $("#prof-search").value.toLowerCase(), cat = $("#prof-cat").value, op = $("#prof-op").value;
  const groups = {};
  for (const p of S.profiles) {
    const c = p.builtin ? p.kategorie : "Eigene Profile";
    if (cat && c !== cat) continue;
    if (op && p.operation !== op) continue;
    if (q && !(p.name + " " + p.material + " " + c).toLowerCase().includes(q)) continue;
    (groups[c] ||= []).push(p);
  }
  for (const [c, list] of Object.entries(groups)) {
    box.append(h("div", { class: "prof-cat" }, c));
    box.append(h("div", { class: "prof-grid" }, list.map(p => h("div", { class: "panel prof" },
      h("div", { class: "row" }, h("span", { class: "t grow" }, p.name),
        h("span", { class: "badge " + (p.operation === "schnitt" ? "teal" : "amber") }, p.operation),
        p.builtin ? h("span", { class: "badge" }, "Vorlage") : h("span", { class: "badge teal" }, "Eigen"),
        S.ws.default_profile === p.id ? h("span", { class: "badge amber" }, "Standard") : null),
      h("div", { class: "small muted" }, [p.material, p.dicke_mm ? p.dicke_mm + " mm" : null].filter(Boolean).join(" · ")),
      h("div", { class: "vals" },
        h("div", {}, h("b", {}, p.power + "%"), h("span", {}, "Leistung")),
        h("div", {}, h("b", {}, p.speed), h("span", {}, "mm/min")),
        h("div", {}, h("b", {}, p.passes + "×"), h("span", {}, "Durchg.")),
        h("div", {}, h("b", {}, p.operation === "schnitt" ? "–" : p.lines_per_mm), h("span", {}, "Linien/mm"))),
      p.hinweis ? h("div", { class: "hint" }, p.hinweis) : null,
      h("div", { class: "row" },
        h("button", { class: "btn sm", onclick: () => { S.ws.default_profile = p.id; $("#default-profile").value = p.id; saveWs(); refreshAllPreviews(); renderProfiles(); toast(`Standard-Profil: ${p.name}`); } }, "Als Standard"),
        h("button", { class: "btn sm", onclick: () => editProfile({ ...p, id: null, name: p.name + " (eigen)" }) }, "Kopieren & anpassen"),
        p.builtin ? null : h("button", { class: "btn sm", onclick: () => editProfile(p) }, "Bearbeiten"),
        p.builtin ? null : h("button", { class: "btn sm danger", onclick: () => act(async () => {
          if (!confirm(`Profil „${p.name}“ löschen?`)) return;
          await api("/api/profiles/" + encodeURIComponent(p.id), undefined, "DELETE"); await loadProfiles(); renderProfiles();
        }) }, "Löschen"))))));
  }
  if (!Object.keys(groups).length) box.append(h("div", { class: "muted" }, "Keine Profile gefunden."));
}
["#prof-search", "#prof-cat", "#prof-op"].forEach(s => $(s).addEventListener("input", renderProfiles));
$("#prof-new").onclick = () => editProfile({ ...DEF, name: "Neues Profil", material: "", kategorie: "Eigene Profile", hinweis: "" });
$("#prof-import").onchange = e => {
  const f = e.target.files[0]; e.target.value = ""; if (!f) return;
  act(async () => { const fd = new FormData(); fd.append("file", f); const j = await api("/api/profiles/import", fd); await loadProfiles(); renderProfiles(); toast(`${j.imported} Profil(e) importiert`); });
};
function editProfile(p) {
  const v = { ...DEF, ...p };
  const f = {};
  const txt = (k, label) => lab(label, f[k] = h("input", { type: "text", value: v[k] ?? "" }));
  const num = (k, label, step = "1") => lab(label, f[k] = h("input", { type: "number", step, value: v[k] ?? "" }));
  const sel = (k, label, opts) => lab(label, f[k] = h("select", {}, opts.map(o => h("option", { value: o[0], selected: o[0] === v[k] }, o[1]))));
  const body = [
    txt("name", "Name"),
    h("div", { class: "grid2" }, txt("material", "Material"), num("dicke_mm", "Dicke mm", "0.1")),
    txt("kategorie", "Kategorie"),
    h("div", { class: "grid2" },
      sel("operation", "Vorgang", [["gravur", "Gravur (Raster)"], ["schnitt", "Schnitt (Kontur)"]]),
      sel("dither", "Rastermodus (Bilder)", [["schwellwert", "Schwellwert (S/W)"], ["dithering", "Dithering (Fotos)"], ["graustufen", "Graustufen"]])),
    h("div", { class: "grid3" }, num("power", "Leistung %"), num("power_min", "Min-Leistung %"), num("speed", "mm/min", "50")),
    h("div", { class: "grid3" }, num("passes", "Durchgänge"), num("lines_per_mm", "Linien/mm", "0.5"),
      h("div", { style: "display:flex;align-items:flex-end" }, h("label", { class: "chk" }, f.air = h("input", { type: "checkbox", checked: !!v.air }), "Luft"))),
    lab("Hinweis", f.hinweis = h("textarea", { rows: 2, value: v.hinweis || "" })),
    h("div", { class: "help" }, "Min-Leistung gilt nur für Graustufen. Linien/mm bestimmt die Auflösung der Gravur (10 = 0,1 mm Zeilenabstand)."),
  ];
  const save = h("button", { class: "btn primary", onclick: () => act(async () => {
    const out = { id: p.builtin ? null : p.id };
    for (const [k, el] of Object.entries(f)) out[k] = el.type === "checkbox" ? el.checked : el.type === "number" ? (el.value === "" ? null : parseFloat(el.value)) : el.value;
    const j = await api("/api/profiles", out);
    await loadProfiles(); renderProfiles(); closeModal(); refreshAllPreviews();
    toast(`Profil „${j.profile.name}“ gespeichert`);
  }) }, "Speichern");
  modal(p.id && !p.builtin ? "Profil bearbeiten" : "Neues Profil", body, [save]);
}

// ===================================================================== Materialtest (Kalibrierung)
const MTP = {
  power: { label: "Leistung", unit: "%" }, speed: { label: "Geschwindigkeit", unit: "mm/min" },
  passes: { label: "Durchgänge", unit: "×" }, lines_per_mm: { label: "Linien/mm", unit: "L/mm" },
};
const MT = { plan: null, hist: [], cur: null, sel: null, inited: false, req: 0 };
const rnd = (v, step) => Math.round(v / step) * step;

$("#add-grid").onclick = () => { showTab("calib"); calibMode("test"); };
$$("[data-calview]").forEach(b => b.onclick = () => calibMode(b.dataset.calview));
function calibMode(m) {
  S.calibMode = m;
  $$("[data-calview]").forEach(b => b.classList.toggle("on", b.dataset.calview === m));
  $("#calib-cam").classList.toggle("hidden", m !== "cam");
  $("#calib-test").classList.toggle("hidden", m !== "test");
  if (m === "test") openMaterialTest(); else openCalib();
  updateCam();
}

function mtDefaults(p) {
  p = { ...DEF, ...(p || {}) };
  const cut = p.operation === "schnitt";
  const labelProf = S.profiles.find(x => x.material === p.material && x.operation === "gravur") || (cut ? null : p);
  const v = {
    op: p.operation, title: (p.name || p.material || "Material").split(" – ")[0].replace(/\s*\(eigen\)$/, ""),
    fixed: { power: p.power, speed: p.speed, passes: p.passes, lines_per_mm: p.lines_per_mm },
    cell: cut ? 8 : 6, gap: cut ? 3 : 2, lh: 2.2,
    lp: labelProf ? labelProf.power : 40, ls: labelProf ? labelProf.speed : 2000,
  };
  if (cut) {
    Object.assign(v, { xp: "passes", xmin: 1, xmax: Math.max(3, p.passes + 2), xn: Math.max(3, p.passes + 2),
      yp: "speed", ymin: rnd(p.speed * 0.6, 10), ymax: rnd(p.speed * 1.4, 10), yn: 4 });
  } else {
    Object.assign(v, { xp: "power", xmin: clamp(rnd(p.power * 0.4, 1), 1, 100), xmax: clamp(rnd(p.power * 1.6, 1), 1, 100), xn: 5,
      yp: "speed", ymin: Math.max(100, rnd(p.speed * 0.5, 50)), ymax: rnd(p.speed * 1.5, 50), yn: 5 });
  }
  return v;
}
function mtFill(v) {
  $("#mt-op").value = v.op; $("#mt-title").value = v.title;
  $("#mt-xp").value = v.xp; $("#mt-xmin").value = v.xmin; $("#mt-xmax").value = v.xmax; $("#mt-xn").value = v.xn;
  $("#mt-yp").value = v.yp; $("#mt-ymin").value = v.ymin; $("#mt-ymax").value = v.ymax; $("#mt-yn").value = v.yn;
  for (const inp of $$("[data-fixed]")) inp.value = v.fixed[inp.dataset.fixed];
  $("#mt-cell").value = v.cell; $("#mt-gap").value = v.gap;
  $("#mt-lh").value = v.lh; $("#mt-lp").value = v.lp; $("#mt-ls").value = v.ls;
  mtAxisState();
}
function mtAxisState() {
  const used = [$("#mt-xp").value, $("#mt-yp").value];
  for (const inp of $$("[data-fixed]")) {
    const on = used.includes(inp.dataset.fixed);
    inp.disabled = on; inp.title = on ? "wird im Testmuster variiert" : "";
  }
}
function mtRead() {
  const num = id => parseFloat($(id).value);
  const fixed = {};
  for (const inp of $$("[data-fixed]")) if (!inp.disabled && inp.value !== "") fixed[inp.dataset.fixed] = parseFloat(inp.value);
  return {
    base_profile: $("#mt-base").value, operation: $("#mt-op").value, title: $("#mt-title").value.trim(),
    x_param: $("#mt-xp").value, x_min: num("#mt-xmin"), x_max: num("#mt-xmax"), x_count: num("#mt-xn"),
    y_param: $("#mt-yp").value, y_min: num("#mt-ymin"), y_max: num("#mt-ymax"), y_count: num("#mt-yn"),
    fixed, cell_mm: num("#mt-cell"), gap_mm: num("#mt-gap"), labels: $("#mt-labels").checked,
    label_h: num("#mt-lh"), label_power: num("#mt-lp"), label_speed: num("#mt-ls"),
    x: num("#mt-x"), y: num("#mt-y"),
  };
}

async function openMaterialTest() {
  if (!MT.inited) {
    MT.inited = true;
    const short = { power: "Leistung %", speed: "Geschw. mm/min", passes: "Durchgänge", lines_per_mm: "Linien/mm" };
    const opts = Object.entries(MTP).map(([k]) => h("option", { value: k }, short[k]));
    $("#mt-xp").append(...opts.map(o => o.cloneNode(true)));
    $("#mt-yp").append(...opts);
    $("#mt-x").value = 10; $("#mt-y").value = 10;
    $("#mt-base").onchange = () => { mtFill(mtDefaults(S.profiles.find(p => p.id === $("#mt-base").value))); mtPlanSoon(); };
    $("#mt-op").onchange = () => {
      const base = { ...S.profiles.find(p => p.id === $("#mt-base").value), operation: $("#mt-op").value };
      const keep = { title: $("#mt-title").value };
      mtFill({ ...mtDefaults(base), ...keep }); mtPlanSoon();
    };
    for (const id of ["#mt-xp", "#mt-yp"]) $(id).addEventListener("change", e => {
      if ($("#mt-xp").value === $("#mt-yp").value) toast("Spalten und Zeilen brauchen zwei verschiedene Einstellungen", "warn");
      // sinnvolle Bereiche für die neue Einstellung vorschlagen
      const ax = id === "#mt-xp" ? "x" : "y", prm = e.target.value;
      const base = { ...DEF, ...(S.profiles.find(p => p.id === $("#mt-base").value) || {}) };
      const rng = { power: [rnd(base.power * 0.5, 1), Math.min(100, rnd(base.power * 1.5, 1)), 5],
        speed: [Math.max(100, rnd(base.speed * 0.5, 50)), rnd(base.speed * 1.5, 50), 5],
        passes: [1, Math.max(3, base.passes + 2), Math.max(3, base.passes + 2)], lines_per_mm: [5, 15, 5] }[prm];
      $(`#mt-${ax}min`).value = rng[0]; $(`#mt-${ax}max`).value = rng[1]; $(`#mt-${ax}n`).value = rng[2];
      mtAxisState();
    });
    const inSetup = e => !e.target.closest("#mt-result") && e.target.id !== "mt-hist";
    $("#calib-test").addEventListener("input", e => { if (inSetup(e)) mtPlanSoon(); });
    $("#calib-test").addEventListener("change", e => { if (inSetup(e) && !["mt-base", "mt-op"].includes(e.target.id)) mtPlanSoon(); });
    const def = S.profiles.find(p => p.id === S.ws.default_profile) || S.profiles[0];
    const sel = $("#mt-base"); sel.innerHTML = ""; sel.append(...profileOptions(def.id, false));
    mtFill(mtDefaults(def));
  }
  const W_ = W(), H_ = H();
  $("#mt-stage").style.aspectRatio = `${W_} / ${H_}`;
  $("#mt-stage").style.width = `min(100%, ${Math.round(62 * W_ / H_)}vh)`;
  $("#mt-svg").setAttribute("viewBox", `0 0 ${W_} ${H_}`);
  $("#mt-svg").setAttribute("preserveAspectRatio", "none");
  updateCam();
  mtPlan();
  mtLoadHistory();
}
$("#mt-refresh").onclick = () => updateCam(true);

async function mtPlan() {
  const id = ++MT.req;
  try {
    const j = await api("/api/materialtest/plan", mtRead(), undefined, 120000);
    if (id !== MT.req) return;
    MT.plan = j;
    const m = j.meta;
    $("#mt-info").innerHTML =
      `${m.x_values.length} × ${m.y_values.length} Felder · Größe <b>${m.size_mm[0]} × ${m.size_mm[1]} mm</b>` +
      (m.fits ? (j.estimate_s != null ? ` · Dauer ca. <b>${fmtTime(j.estimate_s)}</b>` : "") :
        ` · <span style="color:var(--red)">passt nicht auf die Arbeitsfläche (${W()} × ${H()} mm)</span>`) +
      `<br><span class="mono muted">→ ${m.x_values.join(" · ")} ${MTP[m.x_param].unit}<br>↓ ${m.y_values.join(" · ")} ${MTP[m.y_param].unit}</span>`;
    $("#mt-start").disabled = !m.fits;
    mtDraw();
  } catch (e) {
    if (id === MT.req) { $("#mt-info").innerHTML = `<span style="color:var(--red)">${e.message}</span>`; MT.plan = null; mtDraw(); }
  }
}
const mtPlanSoon = debounce(mtPlan, 450);

function mtDraw() {
  const svg = $("#mt-svg"), p = MT.plan;
  let s = `<rect x="0" y="0" width="${W()}" height="${H()}" fill="none" stroke="rgba(45,212,191,.4)" stroke-width="0.3"/>`;
  if (p) {
    const [x0, y0, x1, y1] = p.meta.bbox, cut = p.meta.operation === "schnitt";
    const col = p.meta.fits ? "#2dd4bf" : "#ff4d4f";
    const pxmm = Math.max(0.5, $("#mt-stage").clientWidth / W());
    const hs = 12 / pxmm, sw = 1.5 / pxmm;
    s += `<g id="mt-pat">`;
    s += `<rect class="mt-body" x="${x0 - 1}" y="${y0 - 1}" width="${x1 - x0 + 2}" height="${y1 - y0 + 2}" fill="rgba(0,0,0,.25)" stroke="${col}" stroke-width="${sw}" stroke-dasharray="${4 / pxmm} ${3 / pxmm}"/>`;
    for (const el of p.elements) {
      if (el.role === "cell") {
        s += cut
          ? `<rect class="mt-body" x="${el.cx - el.w / 2}" y="${el.cy - el.h / 2}" width="${el.w}" height="${el.h}" fill="rgba(45,212,191,.05)" stroke="#2dd4bf" stroke-width="${sw}"/>`
          : `<rect class="mt-body" x="${el.cx - el.w / 2}" y="${el.cy - el.h / 2}" width="${el.w}" height="${el.h}" fill="#ffb000" fill-opacity="${0.25 + 0.65 * (el.override.power / 100)}"/>`;
      } else if (el.type === "text") {
        const t = el.text.replace(/&/g, "&amp;").replace(/</g, "&lt;");
        s += `<text class="mt-body" x="${el.cx}" y="${el.cy + el.h * 0.36}" font-size="${el.h}" text-anchor="middle" fill="#ffb000" font-family="DejaVu Sans, sans-serif" font-weight="700" textLength="${el.w}" lengthAdjust="spacingAndGlyphs">${t}</text>`;
      }
    }
    s += `</g>`;
    // Anfasser an den Ecken (Größe ziehen)
    const corners = { nw: [x0 - 1, y0 - 1], ne: [x1 + 1, y0 - 1], sw: [x0 - 1, y1 + 1], se: [x1 + 1, y1 + 1] };
    for (const [c, [cx, cy]] of Object.entries(corners)) {
      s += `<rect class="mt-h mt-h-${c}" data-c="${c}" x="${cx - hs / 2}" y="${cy - hs / 2}" width="${hs}" height="${hs}" rx="${hs * 0.2}" fill="#ffb000" stroke="#000" stroke-width="${sw}"/>`;
    }
    s += `<text id="mt-dim" x="${x0 - 1}" y="${y1 + 1 + hs * 1.6}" font-size="${13 / pxmm}" font-weight="700" fill="${col}" font-family="monospace" pointer-events="none">${p.meta.size_mm[0]} × ${p.meta.size_mm[1]} mm</text>`;
  }
  const st = S.state;
  if (st && st.laser.connected) {
    const [hx, hy] = st.laser.head_design;
    s += `<path d="M${hx - 3} ${hy}H${hx + 3}M${hx} ${hy - 3}V${hy + 3}" stroke="#ff4d4f" stroke-width="0.5" pointer-events="none"/>`;
  }
  svg.innerHTML = s;
}

// ----- Maus/Touch im Materialtest: Klick = Position, Ziehen = verschieben, Ecken = Größe
let mtDrag = null;
function mtMm(e) {
  const r = $("#mt-stage").getBoundingClientRect();
  return { x: (e.clientX - r.left) / r.width * W(), y: (e.clientY - r.top) / r.height * H() };
}
const MT_FIXED = { nw: ["x1", "y1"], ne: ["x0", "y1"], sw: ["x1", "y0"], se: ["x0", "y0"] };
$("#mt-stage").addEventListener("pointerdown", e => {
  const p = mtMm(e), stage = e.currentTarget;
  const corner = e.target.dataset && e.target.dataset.c;
  if (MT.plan) {
    const [x0, y0, x1, y1] = MT.plan.meta.bbox, b = { x0, y0, x1, y1 };
    if (corner) {
      const [fxk, fyk] = MT_FIXED[corner];
      mtDrag = { kind: "resize", corner, fx: b[fxk], fy: b[fyk], w: x1 - x0, h: y1 - y0, s: 1, p0: p };
    } else if (e.target.classList.contains("mt-body") || (p.x >= x0 && p.x <= x1 && p.y >= y0 && p.y <= y1)) {
      mtDrag = { kind: "move", p0: p, x0, y0, dx: 0, dy: 0 };
    } else mtDrag = { kind: "click", p0: p };
  } else mtDrag = { kind: "click", p0: p };
  stage.setPointerCapture(e.pointerId);
  e.preventDefault();
});
$("#mt-stage").addEventListener("pointermove", e => {
  if (!mtDrag) return;
  const p = mtMm(e), g = $("#mt-pat"), dim = $("#mt-dim");
  if (mtDrag.kind === "move") {
    // innerhalb der Arbeitsfläche halten (sofern das Muster hineinpasst)
    const [bx0, by0, bx1, by1] = MT.plan.meta.bbox;
    mtDrag.dx = clamp(p.x - mtDrag.p0.x, Math.min(0, -bx0), Math.max(0, W() - bx1));
    mtDrag.dy = clamp(p.y - mtDrag.p0.y, Math.min(0, -by0), Math.max(0, H() - by1));
    if (g) g.setAttribute("transform", `translate(${mtDrag.dx} ${mtDrag.dy})`);
    $$("#mt-svg .mt-h, #mt-dim").forEach(x => x.setAttribute("visibility", "hidden"));
  } else if (mtDrag.kind === "resize") {
    const cell = parseFloat($("#mt-cell").value) || 6;
    let sc = Math.max(Math.abs(p.x - mtDrag.fx) / mtDrag.w, Math.abs(p.y - mtDrag.fy) / mtDrag.h);
    sc = clamp(sc, 2 / cell, 40 / cell);          // Feldgröße bleibt zwischen 2 und 40 mm
    mtDrag.s = sc;
    const { fx, fy } = mtDrag;
    if (g) g.setAttribute("transform", `translate(${fx} ${fy}) scale(${sc}) translate(${-fx} ${-fy})`);
    $$("#mt-svg .mt-h").forEach(x => x.setAttribute("visibility", "hidden"));
    if (dim) {
      const ny1 = mtDrag.corner.includes("n") ? fy : fy + mtDrag.h * sc;
      const nx0 = mtDrag.corner.includes("w") ? fx - mtDrag.w * sc : fx;
      dim.setAttribute("x", nx0); dim.setAttribute("y", ny1 + parseFloat(dim.getAttribute("font-size")) * 1.6);
      dim.textContent = `${r2(mtDrag.w * sc)} × ${r2(mtDrag.h * sc)} mm · Feld ${r2(cell * sc)} mm`;
    }
  }
});
function mtEndDrag(e) {
  if (!mtDrag) return;
  const d = mtDrag; mtDrag = null;
  if (d.kind === "click") {
    const p = mtMm(e);
    if (Math.hypot(p.x - d.p0.x, p.y - d.p0.y) > 2) { mtDraw(); return; }
    const [sw_, sh_] = MT.plan ? MT.plan.meta.size_mm : [0, 0];
    $("#mt-x").value = r2(clamp(p.x, 0, Math.max(0, W() - sw_))); $("#mt-y").value = r2(clamp(p.y, 0, Math.max(0, H() - sh_)));
  } else if (d.kind === "move") {
    if (Math.hypot(d.dx, d.dy) < 0.3) { mtDraw(); return; }
    $("#mt-x").value = r2(d.x0 + d.dx); $("#mt-y").value = r2(d.y0 + d.dy);
  } else if (d.kind === "resize") {
    if (Math.abs(d.s - 1) < 0.01) { mtDraw(); return; }
    const sc = d.s;
    const set = (id, lo, hi, step) => { const v = parseFloat($(id).value) || 0; $(id).value = r2(clamp(Math.round(v * sc / step) * step, lo, hi)); };
    set("#mt-cell", 2, 40, 0.5); set("#mt-gap", 0.5, 20, 0.5); set("#mt-lh", 1.2, 8, 0.1);
    const nx = d.corner.includes("w") ? d.fx - d.w * sc : d.fx;
    const ny = d.corner.includes("n") ? d.fy - d.h * sc : d.fy;
    $("#mt-x").value = r2(nx); $("#mt-y").value = r2(ny);
  }
  mtPlan();
}
$("#mt-stage").addEventListener("pointerup", mtEndDrag);
$("#mt-stage").addEventListener("pointercancel", () => { mtDrag = null; mtDraw(); });
window.addEventListener("resize", () => { if (S.tab === "calib" && S.calibMode === "test") mtDraw(); });
$("#mt-center").onclick = () => {
  if (!MT.plan) return;
  const [w, hh] = MT.plan.meta.size_mm;
  $("#mt-x").value = r2(Math.max(0, (W() - w) / 2)); $("#mt-y").value = r2(Math.max(0, (H() - hh) / 2)); mtPlan();
};
$("#mt-athead").onclick = () => {
  if (!S.state || !S.state.laser.connected) { toast("Laser ist nicht verbunden", "warn"); return; }
  const [x, y] = S.state.laser.head_design;
  $("#mt-x").value = r2(x); $("#mt-y").value = r2(y); mtPlan();
};
$("#mt-frame").onclick = () => act(async () => { await api("/api/materialtest/frame", mtRead()); toast("Rahmen wird abgefahren"); });
$("#mt-toworkspace").onclick = () => {
  if (!MT.plan) return;
  const gid = "materialtest-" + uid();
  for (const el of MT.plan.elements) S.ws.elements.push({ ...JSON.parse(JSON.stringify(el)), id: uid(), group: gid, visible: true, lock_aspect: true, operation: "" });
  saveWs(); showTab("work"); select(S.ws.elements[S.ws.elements.length - 1].id);
  toast("Testmuster liegt auf der Arbeitsfläche – als Gruppe verschiebbar");
};
$("#mt-start").onclick = () => {
  if (!MT.plan || !MT.plan.meta.fits) return;
  const m = MT.plan.meta;
  safetyDialog(`Testmuster lasern: ${$("#mt-title").value || "Material"}`, null, () => act(async () => {
    const j = await api("/api/materialtest/start", mtRead());
    toast("Testmuster wird gelasert – danach hier das beste Feld auswählen");
    await mtLoadHistory(j.test.id);
  }));
  $("#modal-body").prepend(h("div", { class: "small", html:
    `${m.x_values.length * m.y_values.length} Felder · ${m.size_mm[0]} × ${m.size_mm[1]} mm` +
    (MT.plan.estimate_s != null ? ` · Dauer ca. <b>${fmtTime(MT.plan.estimate_s)}</b>` : "") }));
};

// ----- Ergebnis auswerten
async function mtLoadHistory(selectId) {
  MT.hist = await api("/api/materialtest/history");
  const sel = $("#mt-hist"); sel.innerHTML = "";
  if (!MT.hist.length) { sel.append(h("option", {}, "– keine Tests –")); mtRenderResult(null); return; }
  for (const t of MT.hist) sel.append(h("option", { value: t.id }, `${t.date} · ${t.title} (${t.operation})${t.best ? " ★" : ""}`));
  const id = selectId || (MT.cur && MT.hist.some(t => t.id === MT.cur.id) ? MT.cur.id : MT.hist[0].id);
  sel.value = id;
  MT.cur = MT.hist.find(t => t.id === id);
  MT.sel = MT.cur && MT.cur.best ? [...MT.cur.best] : null;
  mtRenderResult(MT.cur);
}
$("#mt-hist").onchange = e => { MT.cur = MT.hist.find(t => t.id === e.target.value); MT.sel = MT.cur && MT.cur.best ? [...MT.cur.best] : null; mtRenderResult(MT.cur); };

function mtCellParams(t, ci, ri) {
  return { ...t.fixed, [t.x_param]: t.x_values[ci], [t.y_param]: t.y_values[ri], operation: t.operation };
}
function mtRenderResult(t) {
  const box = $("#mt-result"); box.innerHTML = "";
  if (!t) { box.append(h("div", { class: "muted small" }, "Noch kein Materialtest gelasert.")); return; }
  const pick = (ci, ri) => { MT.sel = [ci, ri]; mtRenderResult(t); };
  const isSel = (ci, ri) => MT.sel && MT.sel[0] === ci && MT.sel[1] === ri;
  const isBest = (ci, ri) => t.best && t.best[0] === ci && t.best[1] === ri;
  // Werte-Tabelle in derselben Anordnung wie auf dem Material
  const grid = h("div", { class: "mt-grid", style: `grid-template-columns: auto repeat(${t.x_values.length}, auto)` });
  grid.append(h("div", { class: "hd" }, `↓ ${MTP[t.y_param].unit} / → ${MTP[t.x_param].unit}`));
  t.x_values.forEach(v => grid.append(h("div", { class: "hd" }, String(v))));
  t.y_values.forEach((yv, ri) => {
    grid.append(h("div", { class: "hd" }, String(yv)));
    t.x_values.forEach((xv, ci) => grid.append(h("div", {
      class: "cell" + (isSel(ci, ri) ? " sel" : "") + (isBest(ci, ri) ? " best" : ""), onclick: () => pick(ci, ri),
      title: `${MTP[t.x_param].label} ${xv} ${MTP[t.x_param].unit}, ${MTP[t.y_param].label} ${yv} ${MTP[t.y_param].unit}`,
    }, `${xv}/${yv}`)));
  });
  // Kamerabild des Testbereichs – Felder direkt im Bild anklickbar
  let cam = null;
  if (S.state && S.state.calibrated && t.bbox && t.cells) {
    const [x0, y0, x1, y1] = t.bbox, pad = 2, bw = x1 - x0 + 2 * pad, bh = y1 - y0 + 2 * pad;
    const scale = Math.min(360 / bw, 300 / bh);
    cam = h("div", { style: `position:relative;width:${bw * scale}px;height:${bh * scale}px;border:1px solid var(--line2);border-radius:4px;overflow:hidden;flex:none;background:#000` });
    const cv = h("canvas", { width: Math.round(bw * scale), height: Math.round(bh * scale), style: "position:absolute;inset:0;width:100%;height:100%" });
    cam.append(cv, h("span", { class: "mono", style: "position:absolute;right:4px;top:2px;font-size:9px;color:#ff4d4f;text-shadow:0 0 3px #000" }, "● LIVE"));
    MT.crop = { cv, x: x0 - pad, y: y0 - pad, w: bw, h: bh };
    mtCropTick();
    for (const [ci, ri, cx, cy] of t.cells) {
      const c = t.cell_mm;
      cam.append(h("div", { title: `${t.x_values[ci]} / ${t.y_values[ri]}`, onclick: () => pick(ci, ri),
        style: `position:absolute;cursor:pointer;left:${(cx - c / 2 - x0 + pad) * scale}px;top:${(cy - c / 2 - y0 + pad) * scale}px;width:${c * scale}px;height:${c * scale}px;` +
          `border:2px solid ${isSel(ci, ri) ? "#ffb000" : isBest(ci, ri) ? "#2dd4bf" : "rgba(255,255,255,.18)"};border-radius:2px` }));
    }
  }
  box.append(h("div", { class: "small muted", style: "margin-bottom:8px" },
    `${t.date} · Basis: ${t.base_name || "–"} · ${t.operation === "schnitt" ? "Schnitt" : "Gravur"} · feste Werte: ` +
    Object.entries(t.fixed).filter(([k]) => MTP[k] && k !== t.x_param && k !== t.y_param).map(([k, v]) => `${MTP[k].label} ${v} ${MTP[k].unit}`).join(", ")));
  box.append(h("div", { class: "row", style: "align-items:flex-start;gap:14px" }, cam,
    h("div", { style: "overflow:auto;max-width:100%" }, grid)));
  if (cam) box.append(h("div", { class: "help", style: "margin-top:6px" }, "Kamerabild aktualisiert sich beim Öffnen – Felder sind im Bild und in der Tabelle anklickbar."));
  const note = h("textarea", { rows: 2, placeholder: "Notiz zum Ergebnis (z. B. „F3 sauber, F4 verbrannt“) …", value: t.note || "",
    onchange: e => act(async () => { await api(`/api/materialtest/${t.id}`, { note: e.target.value }); t.note = e.target.value; }) });
  box.append(h("div", { class: "sep" }));
  if (MT.sel) {
    const [ci, ri] = MT.sel, prm = mtCellParams(t, ci, ri);
    box.append(h("div", { class: "row" },
      h("span", { class: "mono", style: "color:var(--amber)" },
        `Gewählt: ${MTP[t.x_param].label} ${t.x_values[ci]} ${MTP[t.x_param].unit} · ${MTP[t.y_param].label} ${t.y_values[ri]} ${MTP[t.y_param].unit}`),
      h("span", { class: "grow" }),
      h("button", { class: "btn sm", onclick: () => act(async () => {
        await api(`/api/materialtest/${t.id}`, { best: [ci, ri] }); t.best = [ci, ri]; toast("Als bestes Feld gemerkt"); mtLoadHistory(t.id);
      }) }, "★ Als bestes merken"),
      h("button", { class: "btn sm primary", onclick: () => {
        const base = S.profiles.find(p => p.id === t.base_profile) || {};
        editProfile({ ...DEF, ...base, ...prm, id: null, builtin: false, dither: base.dither || "schwellwert",
          name: `${t.title} – getestet`, material: base.material || t.title, kategorie: base.kategorie || "Eigene Profile",
          hinweis: `Aus Materialtest vom ${t.date}${t.note ? ": " + t.note : ""}` });
      } }, "Als eigenes Profil speichern")));
  } else {
    box.append(h("div", { class: "small muted" }, "Feld mit dem besten Ergebnis anklicken."));
  }
  box.append(note);
  box.append(h("div", { class: "row", style: "margin-top:6px" },
    h("button", { class: "btn sm", onclick: () => { mtFill({ ...mtDefaults(S.profiles.find(p => p.id === t.base_profile)), ...mtFromRequest(t) }); mtPlan(); toast("Einstellungen des Tests übernommen"); } }, "Einstellungen wiederverwenden"),
    h("span", { class: "grow" }),
    h("button", { class: "btn sm danger", onclick: () => act(async () => {
      if (!confirm("Diesen Test aus dem Verlauf löschen?")) return;
      await api(`/api/materialtest/${t.id}`, undefined, "DELETE"); MT.cur = null; mtLoadHistory();
    }) }, "Test löschen")));
}
// Ausschnitt der Auswertung ~4× pro Sekunde aus dem Live-Bild kopieren (nur eine Stream-Verbindung)
function mtCropTick() {
  const c = MT.crop, img = $("#mt-img");
  if (!c || !c.cv.isConnected || !img.naturalWidth) return;
  const k = img.naturalWidth / W(), kh = img.naturalHeight / H();
  try { c.cv.getContext("2d").drawImage(img, c.x * k, c.y * kh, c.w * k, c.h * kh, 0, 0, c.cv.width, c.cv.height); } catch (e) { /* noch kein Bild */ }
}
setInterval(() => { if (S.tab === "calib" && S.calibMode === "test") mtCropTick(); }, 250);

function mtFromRequest(t) {
  const r = t.request || {};
  if (r.base_profile) $("#mt-base").value = r.base_profile;
  const o = { op: r.operation, title: r.title, xp: r.x_param, xmin: r.x_min, xmax: r.x_max, xn: r.x_count,
    yp: r.y_param, ymin: r.y_min, ymax: r.y_max, yn: r.y_count, fixed: { ...t.fixed, ...(r.fixed || {}) },
    cell: r.cell_mm, gap: r.gap_mm, lh: r.label_h, lp: r.label_power, ls: r.label_speed };
  for (const k of Object.keys(o)) if (o[k] === undefined || o[k] === null || Number.isNaN(o[k])) delete o[k];
  if (r.x != null) $("#mt-x").value = r.x;
  if (r.y != null) $("#mt-y").value = r.y;
  return o;
}

// ===================================================================== Projekte
$("#btn-projects").onclick = async () => {
  const list = await api("/api/projects");
  const name = h("input", { type: "text", placeholder: "Projektname" });
  const items = list.map(p => h("div", { class: "proj-item" }, h("span", { class: "grow" }, p.name), h("span", { class: "small muted" }, p.geaendert),
    h("button", { class: "btn sm", onclick: () => act(async () => {
      const ws = await api("/api/projects/" + encodeURIComponent(p.name));
      S.ws = { default_profile: ws.default_profile || S.ws.default_profile, elements: ws.elements || [] };
      $("#default-profile").value = S.ws.default_profile;
      domMap.forEach(d => d.remove()); domMap.clear();
      select(null); saveWs(); closeModal(); toast(`Projekt „${p.name}“ geladen`);
    }) }, "Laden"),
    h("button", { class: "btn sm danger", onclick: () => act(async () => { if (confirm("Löschen?")) { await api("/api/projects/" + encodeURIComponent(p.name), undefined, "DELETE"); closeModal(); $("#btn-projects").click(); } }) }, "×")));
  modal("Projekte", [
    h("div", { class: "row" }, name, h("button", { class: "btn primary", onclick: () => act(async () => {
      if (!name.value.trim()) throw new Error("Bitte Namen eingeben");
      await api("/api/projects/" + encodeURIComponent(name.value.trim()), { default_profile: S.ws.default_profile, elements: S.ws.elements.map(cleanEl) });
      toast("Projekt gespeichert"); closeModal();
    }) }, "Speichern")),
    h("div", {}, items.length ? items : h("div", { class: "muted small" }, "Noch keine Projekte gespeichert.")),
  ], [h("button", { class: "btn danger", onclick: () => { if (confirm("Alle Elemente von der Arbeitsfläche entfernen?")) { S.ws.elements = []; select(null); saveWs(); closeModal(); } } }, "Arbeitsfläche leeren")]);
};

// ===================================================================== Kalibrierung
const CAL = { pts: [null, null, null, null], mpts: [], view: "raw" };
async function openCalib() {
  const c = S.cfg.camera, m = S.cfg.calibration_marks;
  $("#cam-rotate").value = String(c.rotate); $("#cam-fliph").checked = !!c.flip_h; $("#cam-flipv").checked = !!c.flip_v;
  $("#mk-power").value = m.power; $("#mk-speed").value = m.speed; $("#mk-inset").value = m.inset_mm; $("#mk-size").value = m.size_mm;
  const j = await api("/api/calibration/marks", { dry: true });
  if (c.calibration.valid && c.calibration.img_points.length === 4) { CAL.pts = c.calibration.img_points.map(p => [...p]); CAL.mpts = c.calibration.machine_points.map(p => [...p]); }
  else { CAL.mpts = j.points; }
  calView("raw");
  renderCalTable();
  $("#cal-status").innerHTML = c.calibration.valid ? '<span style="color:var(--teal)">✔ Kalibrierung aktiv</span>' : '<span style="color:var(--amber)">Noch nicht kalibriert</span>';
}
function calView(v) {
  CAL.view = v;
  $("#cal-view-raw").classList.toggle("on", v === "raw"); $("#cal-view-bird").classList.toggle("on", v === "bird");
  $("#calib-view-title").textContent = v === "raw" ? "Kamerabild (Rohbild) – Marken hier anklicken" : "Entzerrte Draufsicht (Kontrolle)";
  $("#calib-img").src = (v === "raw" ? "/camera/raw.jpg?t=" : "/camera/birdview.jpg?t=") + Date.now();
}
$("#cal-view-raw").onclick = () => calView("raw");
$("#cal-view-bird").onclick = () => calView("bird");
$("#cal-refresh").onclick = () => calView(CAL.view);
$("#calib-img").onload = drawCalPts;
function posLabel(mx, my) {
  const dx = mx, dy = S.cfg.laser.origin === "oben_links" ? my : H() - my;
  return (dy < H() / 2 ? "oben " : "unten ") + (dx < W() / 2 ? "links" : "rechts");
}
function renderCalTable() {
  const tb = $("#pt-body"); tb.innerHTML = "";
  const next = CAL.pts.findIndex(p => !p);
  CAL.mpts.forEach((m, i) => tb.append(h("tr", { class: i === next ? "next" : "" },
    h("td", {}, "P" + (i + 1)), h("td", { class: "small" }, posLabel(m[0], m[1])),
    h("td", {}, h("input", { type: "number", step: "0.1", value: m[0], oninput: e => { m[0] = parseFloat(e.target.value); } })),
    h("td", {}, h("input", { type: "number", step: "0.1", value: m[1], oninput: e => { m[1] = parseFloat(e.target.value); } })),
    h("td", { class: "small" }, CAL.pts[i] ? `${Math.round(CAL.pts[i][0])}, ${Math.round(CAL.pts[i][1])}` : (i === next ? "← klicken" : "–")))));
  drawCalPts();
}
function drawCalPts() {
  const wrap = $("#calib-wrap"), img = $("#calib-img");
  $$(".cpt", wrap).forEach(x => x.remove());
  if (CAL.view !== "raw" || !img.naturalWidth) return;
  CAL.pts.forEach((p, i) => {
    if (!p) return;
    wrap.append(h("div", { class: "cpt", style: `left:${p[0] / img.naturalWidth * img.clientWidth}px;top:${p[1] / img.naturalHeight * img.clientHeight}px` }, h("span", {}, "P" + (i + 1))));
  });
}
window.addEventListener("resize", drawCalPts);
$("#calib-img").addEventListener("click", e => {
  if (CAL.view !== "raw") { toast("Zum Anklicken auf „Rohbild“ umschalten", "warn"); return; }
  const img = e.currentTarget, r = img.getBoundingClientRect();
  const x = (e.clientX - r.left) / r.width * img.naturalWidth, y = (e.clientY - r.top) / r.height * img.naturalHeight;
  let i = CAL.pts.findIndex(p => !p);
  if (i < 0) { toast("Alle 4 Punkte gesetzt – „Punkte zurücksetzen“ zum Neubeginn", "warn"); return; }
  CAL.pts[i] = [r2(x), r2(y)];
  renderCalTable();
});
$("#cal-reset").onclick = () => { CAL.pts = [null, null, null, null]; renderCalTable(); };
$("#cal-save").onclick = () => act(async () => {
  if (CAL.pts.some(p => !p)) throw new Error("Bitte zuerst alle 4 Marken im Rohbild anklicken");
  await api("/api/calibration", { img_points: CAL.pts, machine_points: CAL.mpts });
  S.cfg = await api("/api/config");
  toast("Kalibrierung gespeichert"); calView("bird");
  $("#cal-status").innerHTML = '<span style="color:var(--teal)">✔ Kalibrierung aktiv – Kontrolle: Die Kreuze müssen in der Draufsicht an den Tabellenpositionen liegen.</span>';
});
$("#cal-delete").onclick = () => act(async () => {
  if (!confirm("Kalibrierung löschen?")) return;
  await api("/api/calibration", undefined, "DELETE"); S.cfg = await api("/api/config"); CAL.pts = [null, null, null, null]; renderCalTable(); openCalib();
});
$("#mk-burn").onclick = () => act(async () => {
  const p = { power: parseFloat($("#mk-power").value), speed: parseFloat($("#mk-speed").value), inset_mm: parseFloat($("#mk-inset").value), size_mm: parseFloat($("#mk-size").value) };
  safetyDialog("Kalibriermarken lasern", null, () => act(async () => {
    const j = await api("/api/calibration/marks", p);
    CAL.mpts = j.points; CAL.pts = [null, null, null, null]; renderCalTable();
    S.cfg = await api("/api/config");
    toast("Marken werden gelasert – danach Bild aktualisieren und anklicken");
  }));
});
async function saveCamOrient() {
  await act(async () => {
    S.cfg = (await api("/api/config", { camera: { rotate: parseInt($("#cam-rotate").value), flip_h: $("#cam-fliph").checked, flip_v: $("#cam-flipv").checked } })).config;
    CAL.pts = [null, null, null, null]; renderCalTable();
    setTimeout(() => calView("raw"), 600);
    toast("Ausrichtung gespeichert – Kalibrierpunkte bitte neu setzen", "warn");
  });
}
["#cam-rotate", "#cam-fliph", "#cam-flipv"].forEach(s => $(s).onchange = saveCamOrient);

// ===================================================================== Einstellungen
const SETTINGS = [
  { t: "Webserver", f: [
    ["web.port", "Port", "number", "Diese Webseite ist unter http://<IP-des-Pi>:<Port> erreichbar. Änderung wird nach Neustart aktiv."],
    ["web.host", "Adresse", "text", "0.0.0.0 = im ganzen Netzwerk erreichbar, 127.0.0.1 = nur lokal"]] },
  { t: "Laser – Verbindung", f: [
    ["laser.serial_port", "Serieller Anschluss (Steuerung)", "serial", "Empfohlen: den Eintrag mit „usb-…“ (by-id) wählen – der bleibt gleich, auch wenn sich ttyUSB0/1 nach einem USB-Aussetzer ändert. Fehlt der Anschluss, wird automatisch gesucht."],
    ["laser.auto_connect", "Automatisch verbinden und bei Abbruch neu verbinden", "check"],
    ["laser.baudrate", "Baudrate", ["9600", "57600", "115200", "230400", "250000", "460800", "921600"]],
    ["laser.status_interval_ms", "Statusabfrage alle … ms", "number"]] },
  { t: "Laser – Arbeitsbereich", f: [
    ["laser.work_w_mm", "Breite X mm", "number"], ["laser.work_h_mm", "Höhe Y mm", "number"],
    ["laser.origin", "Lage des Nullpunkts", [["unten_links", "Vorne links (Y zeigt nach hinten)"], ["oben_links", "Hinten links (Y zeigt nach vorne)"]], "Wo steht der Kopf bei X0 Y0? Mit Verfahren-Pfeilen prüfen."],
    ["laser.max_speed", "Max. Geschwindigkeit mm/min", "number"], ["laser.travel_speed", "Leerfahrt mm/min", "number"],
    ["laser.jog_speed", "Verfahrgeschwindigkeit mm/min", "number"], ["laser.overscan_mm", "Überlauf beim Gravieren mm", "number", "Kopf fährt über den Rand hinaus, damit die Kanten gleichmäßig werden."],
    ["laser.return_to_origin", "Nach dem Auftrag zum Nullpunkt fahren", "check"]] },
  { t: "Laser – Leistung & Luft", f: [
    ["laser.s_max_auto", "Max. S-Wert automatisch aus der Steuerung ($30) lesen", "check"],
    ["laser.s_max", "Max. S-Wert (manuell)", "number", "Entspricht 100 % Leistung. Meist 1000."],
    ["laser.air_assist", "Luftunterstützung schalten (laut Profil)", "check"],
    ["laser.air_on", "Befehl Luft an", "text"], ["laser.air_off", "Befehl Luft aus", "text"]] },
  { t: "Rahmen", f: [
    ["laser.frame_speed", "Geschwindigkeit mm/min", "number"],
    ["laser.frame_with_laser", "Rahmen mit schwachem Laserpunkt anzeigen", "check", "Nur mit Schutzhaube/Schutzbrille!"],
    ["laser.frame_power", "Leistung für Rahmen % (max. 5)", "number"]] },
  { t: "Software-Update", f: [
    ["update.repo", "GitHub-Repo (Besitzer/Name)", "text"],
    ["update.branch", "Branch", "text"],
    ["update.auto_check", "Automatisch nach Updates suchen (alle 6 h)", "check"]] },
  { t: "BirdView-Kamera", f: [
    ["camera.device", "Kamera", "video", "Empfohlen: Eintrag mit „usb-…“ (by-id). Fehlt die Kamera, wird automatisch gesucht und neu verbunden."],
    ["camera.width", "Breite px", "number"], ["camera.height", "Höhe px", "number"], ["camera.fps", "Bilder pro Sekunde", "number"],
    ["camera.birdview_px_per_mm", "Auflösung Draufsicht px/mm", "number", "Höher = schärfer, aber mehr Rechenlast für den Pi (3–8)."],
    ["camera.jpeg_quality", "JPEG-Qualität", "number"]] },
];
const getPath = (o, p) => p.split(".").reduce((a, k) => a && a[k], o);
function setPath(o, p, v) { const ks = p.split("."); let a = o; ks.slice(0, -1).forEach(k => a = a[k] ||= {}); a[ks[ks.length - 1]] = v; }
function renderSettings() {
  const g = $("#settings-grid"); g.innerHTML = "";
  for (const sec of SETTINGS) {
    const body = h("div", { class: "set-body" });
    for (const [path, label, type, help] of sec.f) {
      const val = getPath(S.cfg, path);
      let inp;
      if (type === "check") { body.append(h("label", { class: "chk" }, inp = h("input", { type: "checkbox", checked: !!val, "data-path": path, "data-type": "check" }), label)); if (help) body.append(h("div", { class: "help" }, help)); continue; }
      if (type === "serial" || type === "video") {
        const list = type === "serial" ? S.devices.serial : S.devices.video;
        inp = h("select", { "data-path": path, "data-type": "text" }, h("option", { value: "auto", selected: val === "auto" }, "Automatisch"),
          list.map(d => h("option", { value: d.device, selected: d.device === val }, d.label)),
          val !== "auto" && !list.some(d => d.device === val) ? h("option", { value: val, selected: true }, val + " (nicht gefunden)") : null);
      } else if (Array.isArray(type)) {
        inp = h("select", { "data-path": path, "data-type": typeof val === "number" ? "number" : "text" },
          type.map(o => { const [v, l] = Array.isArray(o) ? o : [o, o]; return h("option", { value: v, selected: String(v) === String(val) }, l); }));
      } else inp = h("input", { type: type === "number" ? "number" : "text", step: "any", value: val ?? "", "data-path": path, "data-type": type });
      body.append(lab(label, inp, help));
    }
    g.append(h("div", { class: "panel" }, h("div", { class: "panel-h" }, h("span", { class: "acc" }), sec.t), body));
  }
  const gb = h("div", { class: "set-body" }, h("div", { class: "muted small" }, "Lade …"));
  g.append(h("div", { class: "panel" }, h("div", { class: "panel-h teal" }, h("span", { class: "acc" }), "GRBL-Einstellungen der Steuerung"), gb));
  api("/api/grbl_settings").then(j => {
    gb.innerHTML = "";
    const keys = Object.keys(j.settings).sort((a, b) => parseInt(a.slice(1)) - parseInt(b.slice(1)));
    if (!keys.length) { gb.append(h("div", { class: "muted small" }, "Nicht verbunden oder noch nicht gelesen.")); return; }
    const names = { "$22": "Referenzfahrt aktiv", "$30": "Max. S-Wert (100 %)", "$31": "Min. S-Wert", "$32": "Laser-Modus (1 = an)", "$110": "Max. Geschw. X", "$111": "Max. Geschw. Y", "$130": "Verfahrweg X", "$131": "Verfahrweg Y", "$100": "Schritte/mm X", "$101": "Schritte/mm Y" };
    gb.append(h("div", { class: "small muted" }, j.version || ""));
    gb.append(h("table", { class: "grbl-table" }, keys.map(k => h("tr", {}, h("td", { class: "mono" }, k), h("td", {}, j.settings[k]), h("td", { class: "muted small" }, names[k] || "")))));
    gb.append(h("div", { class: "help" }, "Änderungen über die Konsole, z. B. „$32=1“. Tipp: $130/$131 zeigen den Verfahrweg der Maschine – passend als Arbeitsbereich eintragen."));
  }).catch(() => {});
}
$("#set-save").onclick = () => act(async () => {
  const patch = {};
  for (const inp of $$("#settings-grid [data-path]")) {
    const t = inp.dataset.type;
    let v = t === "check" ? inp.checked : inp.value;
    if (t === "number") v = parseFloat(v);
    if (t === "number" && isNaN(v)) continue;
    setPath(patch, inp.dataset.path, v);
  }
  const j = await api("/api/config", patch);
  S.cfg = j.config;
  layoutStage(); refreshAllPreviews(); renderSettings();
  toast(j.restart_needed ? "Gespeichert – Port-Änderung wird nach Neustart aktiv" : "Einstellungen gespeichert", j.restart_needed ? "warn" : "");
});
$("#set-reload").onclick = async () => { S.cfg = await api("/api/config"); renderSettings(); };
$("#set-devices").onclick = async () => { S.devices = await api("/api/devices"); renderSettings(); toast("Geräteliste aktualisiert"); };
$("#set-restart").onclick = () => act(async () => {
  if (!confirm("Programm neu starten? Ein laufender Auftrag wird abgebrochen.")) return;
  await api("/api/restart", {});
  toast("Neustart … Seite lädt gleich neu (bei geändertem Port neue Adresse aufrufen)", "warn");
  setTimeout(() => location.reload(), 6000);
});

// ===================================================================== Software-Update
let updPoll = null;
function renderUpdate(u) {
  $("#upd-cur").textContent = "v" + u.current;
  $("#upd-latest").innerHTML = u.latest ? (u.available ? `<span style="color:var(--amber)">v${u.latest} – neu</span>` : `v${u.latest}`) : "–";
  $("#upd-checked").textContent = u.checked ? new Date(u.checked * 1000).toLocaleString("de-DE") : "noch nicht";
  $("#upd-src").textContent = `${u.repo} @ ${u.branch}`;
  $("#upd-mode").textContent = u.mode === "git" ? "git pull" : "ZIP-Download";
  const t = u.task;
  let status = "";
  if (u.error) status = `<span style="color:var(--red)">${u.error}</span>`;
  else if (u.available) status = `<span style="color:var(--amber)">Neue Version v${u.latest} verfügbar.</span>`;
  else if (u.latest) status = `<span style="color:var(--teal)">✔ Aktuell – keine neuere Version.</span>`;
  if (t.running) status = `<span style="color:var(--amber)">⏳ ${t.step}</span>`;
  else if (t.done && t.ok) status = `<span style="color:var(--teal)">✔ ${t.step}</span>`;
  else if (t.done && !t.ok) status = `<span style="color:var(--red)">Update fehlgeschlagen – siehe Ablauf.</span>`;
  $("#upd-status").innerHTML = status;
  $("#upd-install").disabled = !u.available || t.running;
  $("#upd-check").disabled = t.running;
  $("#upd-changes").textContent = u.changes || (u.available ? "(keine Beschreibung)" : "–");
  $("#upd-log").textContent = t.log.length ? t.log.join("\n") : "–";
  const bk = $("#upd-backups"); bk.innerHTML = "";
  if (u.backups.length) {
    bk.append(h("div", { class: "lbl-sm" }, "Gesicherte Versionen"));
    for (const b of u.backups) bk.append(h("div", { class: "bk-item" }, h("span", { class: "grow" }, b.file.replace(".zip", "")),
      h("button", { class: "btn sm", disabled: t.running, onclick: () => act(async () => {
        if (!confirm(`Version aus ${b.file} wiederherstellen?\nDas Programm startet danach neu.`)) return;
        await api("/api/update/rollback", { file: b.file }); watchUpdate();
      }) }, "Wiederherstellen")));
  }
}
async function loadUpdate() { try { renderUpdate(await api("/api/update")); } catch (e) { toast(e.message, "err"); } }
function watchUpdate() {
  clearInterval(updPoll);
  let restarting = false, seenDown = false, t0 = Date.now();
  updPoll = setInterval(async () => {
    try {
      const u = await api("/api/update");
      if (restarting) {
        if (seenDown || Date.now() - t0 > 8000) { clearInterval(updPoll); toast("Neu gestartet – Seite wird geladen"); setTimeout(() => location.reload(), 800); }
        return;
      }
      renderUpdate(u);
      if (u.task.done) {
        if (u.task.ok && u.task.restart) { restarting = true; t0 = Date.now(); $("#upd-status").innerHTML = '<span style="color:var(--amber)">⏳ Programm startet neu …</span>'; }
        else clearInterval(updPoll);
        if (u.task.install_sh_changed) toast("install.sh wurde geändert – bitte auf dem Pi „sudo bash install.sh“ ausführen", "warn");
      }
    } catch (e) { if (restarting) seenDown = true; }
  }, 1000);
}
$("#upd-check").onclick = () => act(async () => {
  $("#upd-status").innerHTML = "⏳ Prüfe GitHub …";
  const j = await api("/api/update/check", {}); renderUpdate(j.info);
}).then(() => loadUpdate());
$("#upd-install").onclick = () => act(async () => {
  if (!confirm("Update jetzt installieren?\nDas Programm startet danach automatisch neu.")) return;
  await api("/api/update/install", {}); watchUpdate();
});
$("#pill-update").onclick = () => showTab("settings");

// ===================================================================== Start
async function init() {
  S.cfg = await api("/api/config");
  const [ws, fonts, devices] = await Promise.all([api("/api/workspace"), api("/api/fonts"), api("/api/devices").catch(() => ({ serial: [], video: [] }))]);
  S.ws = { default_profile: ws.default_profile || "pappel-3-gravur", elements: ws.elements || [] };
  S.fonts = fonts.fonts; S.defFont = fonts.default; S.devices = devices;
  await loadProfiles();
  $("#jog-feed").value = S.cfg.laser.jog_speed;
  S.camMode = localStorage.getItem("camMode") || "live";
  $("#cam-mode").value = S.camMode;
  renderJogSteps();
  fitZoom(); renderList(); renderProps(); updateCam();
  poll(); pollConsole();
}
window.addEventListener("resize", debounce(() => { if (S.tab === "work") fitZoom(); }, 300));
init().catch(e => toast("Start fehlgeschlagen: " + e.message, "err"));
