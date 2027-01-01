// photo-kit in the browser: the page side. The worker runs photo_kit.py; this file only handles the form,
// the previews and the per-photo overrides.
const $ = (sel, root = document) => root.querySelector(sel);
const worker = new Worker(new URL("worker.js", import.meta.url), { type: "module" });

const state = {
  ready: false,
  busy: false,
  defaults: null,
  picked: new Map(),       // file name -> File, not yet sent to the worker
  sent: new Set(),         // file names already in the worker's input folder
  report: {},
  files: {},               // output path -> object URL
  overrides: {},
  headlines: {},
  brandFiles: {},          // "logo" | "font" -> file name in /work/brand
};

// ---------------------------------------------------------------- worker calls

let nextId = 1;
const pending = new Map();
worker.onmessage = (ev) => {
  const msg = ev.data;
  if (msg.type === "status") return setStatus(msg.text, true);
  if (msg.type === "log") return log(msg.line);
  const p = pending.get(msg.id);
  if (!p) return;
  pending.delete(msg.id);
  msg.ok ? p.resolve(msg.result) : p.reject(new Error(msg.error));
};
worker.onerror = (ev) => setStatus("The Python worker could not start: " + (ev.message || "unknown error"), false, true);

function call(cmd, args, transfer = []) {
  const id = nextId++;
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    worker.postMessage({ id, cmd, args }, transfer);
  });
}

// ---------------------------------------------------------------- small helpers

function setStatus(text, busy = false, error = false) {
  const el = $("#status");
  el.textContent = text;
  el.classList.toggle("busy", busy);
  el.classList.toggle("error", error);
}

function log(line) {
  const el = $("#log");
  el.hidden = false;
  el.textContent += line + "\n";
  el.scrollTop = el.scrollHeight;
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null && v !== false) node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) if (c !== null && c !== undefined) node.append(c);
  return node;
}

function blobUrl(bytes, name) {
  const type = name.endsWith(".webp") ? "image/webp" : name.endsWith(".png") ? "image/png" : "image/jpeg";
  return URL.createObjectURL(new Blob([bytes], { type }));
}

function storeFiles(files) {
  for (const [path, bytes] of Object.entries(files)) {
    if (state.files[path]) URL.revokeObjectURL(state.files[path]);
    state.files[path] = blobUrl(bytes, path);
  }
}

function deepMerge(a, b) {
  const out = { ...a };
  for (const [k, v] of Object.entries(b || {})) {
    out[k] = v && typeof v === "object" && !Array.isArray(v) && out[k] && typeof out[k] === "object"
      ? deepMerge(out[k], v) : v;
  }
  return out;
}

function setBusy(busy) {
  state.busy = busy;
  for (const b of document.querySelectorAll("button")) b.disabled = busy || !state.ready;
  if (!busy) $("#run").disabled = !state.ready || (!state.picked.size && !state.sent.size);
}

// ---------------------------------------------------------------- settings sent to the script

function config() {
  let extra = {};
  try {
    extra = JSON.parse($("#extra").value || "{}");
  } catch (e) {
    throw new Error("Settings (JSON) is not valid JSON: " + e.message);
  }
  const brand = {};
  for (const key of ["primary", "on_primary", "accent", "accent_light", "background"]) {
    brand[key] = $("#c-" + key).value.toUpperCase();
  }
  brand.url = $("#url").value.trim();
  if (state.brandFiles.logo) brand.logo = "brand/" + state.brandFiles.logo;
  if (state.brandFiles.font) brand.font = "brand/" + state.brandFiles.font;
  return deepMerge(extra, { brand });
}

function profiles() {
  const p = [];
  if ($("#p-platforms").checked) p.push("platforms");
  if ($("#p-web").checked) p.push("web");
  if (!p.length) throw new Error("Tick at least one export.");
  return p.join(",");
}

function cleanOverrides() {
  const out = {};
  for (const [stem, ov] of Object.entries(state.overrides)) {
    const o = structuredClone(ov);
    if (o.correction && !Object.keys(o.correction).length) delete o.correction;
    if (Object.keys(o).length) out[stem] = o;
  }
  return out;
}

function showOverrides() {
  $("#ov-json").textContent = JSON.stringify(cleanOverrides(), null, 1);
}

// ---------------------------------------------------------------- step 1: photos

function addPicked(fileList) {
  for (const f of fileList) {
    if (!/\.(jpe?g|png|webp|tiff?|hei[cf])$/i.test(f.name)) continue;
    state.picked.set(f.name, f);
  }
  renderPicked();
}

function renderPicked() {
  const ul = $("#picked");
  ul.replaceChildren();
  const names = [...new Set([...state.sent, ...state.picked.keys()])].sort();
  for (const name of names) {
    ul.append(el("li", {}, name, state.sent.has(name) && !state.picked.has(name) ? "" : el("button", {
      type: "button", class: "quiet", onclick: () => { state.picked.delete(name); renderPicked(); },
    }, "Remove")));
  }
  setBusy(state.busy);
}

async function sendPicked() {
  const files = [];
  for (const [name, f] of state.picked) files.push({ name, bytes: await f.arrayBuffer() });
  if (files.length) await call("addFiles", { files }, files.map((f) => f.bytes));
  for (const f of files) state.sent.add(f.name);
  state.picked.clear();
}

async function runProcess(only) {
  setBusy(true);
  try {
    const prof = profiles();
    const cfg = config();
    await sendPicked();
    renderPicked();
    $("#log").textContent = "";
    setStatus(only ? `Rerunning ${only}` : "Processing", true);
    const res = await call("process", { profiles: prof, only, overrides: cleanOverrides(), config: cfg });
    storeFiles(res.files);
    storeFiles(res.sheets);
    state.report = res.report;
    state.web = res.web.images || {};
    if (res.code) throw new Error("photo_kit.py stopped: the reason is in the log above.");
    const n = only ? 1 : Object.keys(res.report).length;
    const warned = $("#log").textContent.split(/\r?\n/).filter((l) => l.startsWith("warning:")).length;
    setStatus(`Done: ${n} photo${n === 1 ? "" : "s"} in ${res.seconds.toFixed(1)} s` +
      (warned ? `, ${warned} warning${warned === 1 ? "" : "s"} in the log.` : "."));
    renderReview(only);
    renderSheets(Object.keys(res.sheets));
    await runVerify();
  } catch (e) {
    setStatus(e.message, false, true);
  } finally {
    setBusy(false);
    // a rerun replaces the panel, and its button with it: give the keyboard focus back
    if (only) $(`[data-stem="${CSS.escape(only)}"] .rerun`)?.focus({ preventScroll: true });
  }
}

async function runVerify() {
  const res = await call("verify");
  const s = res.summary || {};
  $("#verify").textContent = s.clean
    ? `verify: ${s.files} files checked, no metadata left${s.web_problems ? ", web files match the manifest" : ""}.`
    : `verify found problems: ${JSON.stringify({ metadata: s.metadata, web: s.web_problems })}`;
  $("#step-download").hidden = false;
}

// ---------------------------------------------------------------- step 2: review

const CORR = () => state.defaults.correction;

function renderReview(only) {
  $("#step-review").hidden = false;
  $("#step-cards").hidden = false;
  const box = $("#photos");
  const stems = Object.keys(state.report).sort();
  if (!only) box.replaceChildren();
  for (const stem of stems) {
    const existing = box.querySelector(`[data-stem="${CSS.escape(stem)}"]`);
    if (only && stem !== only && existing) continue;
    const panel = photoPanel(stem);
    existing ? existing.replaceWith(panel) : box.append(panel);
  }
  showOverrides();
}

function photoPanel(stem) {
  const rep = state.report[stem];
  const ov = (state.overrides[stem] ||= {});
  const corr = (ov.correction ||= {});

  const after = el("img", { src: state.files[stem + "/_after.jpg"], alt: `${stem} corrected`, draggable: "false" });
  const pick = el("div", { class: "pick" }, after);
  const where = el("span", { "aria-live": "polite" });
  // the same crop point and box as numbers, in percent of the photo, for the keyboard and for exact values
  const spots = {};
  const spot = (key, label) => el("label", {}, label,
    spots[key] = el("input", { type: "number", min: 0, max: 100, step: 1, onchange: () => readSpots() }));
  const readSpots = () => {
    const v = (key, blank) => {
      const n = parseFloat(spots[key].value);
      return Number.isNaN(n) ? blank : Math.round(Math.min(100, Math.max(0, n)) * 10) / 1000;
    };
    const given = (...keys) => keys.some((k) => spots[k].value !== "");
    if (given("fx", "fy")) ov.focus = [v("fx", 0.5), v("fy", 0.5)]; else delete ov.focus;
    if (given("x0", "y0", "x1", "y1")) {
      const r = [v("x0", 0), v("y0", 0), v("x1", 1), v("y1", 1)];
      if (r[2] - r[0] <= 0.05 || r[3] - r[1] <= 0.05) {
        where.textContent = "the box needs right and bottom at least 6 above left and top; the last good box is kept";
        return;
      }
      ov.region = r;
    } else delete ov.region;
    marks();
    showOverrides();
  };
  const marks = () => {
    const pct = (n) => (n === undefined ? "" : String(Math.round(n * 1000) / 10));
    [["fx", ov.focus?.[0]], ["fy", ov.focus?.[1]], ["x0", ov.region?.[0]], ["y0", ov.region?.[1]],
      ["x1", ov.region?.[2]], ["y1", ov.region?.[3]]].forEach(([key, n]) => { spots[key].value = pct(n); });
    pick.querySelectorAll(".focus, .region").forEach((n) => n.remove());
    if (ov.region) {
      const [x0, y0, x1, y1] = ov.region;
      pick.append(el("div", { class: "region", style:
        `left:${x0 * 100}%;top:${y0 * 100}%;width:${(x1 - x0) * 100}%;height:${(y1 - y0) * 100}%` }));
    }
    if (ov.focus) pick.append(el("div", { class: "focus", style: `left:${ov.focus[0] * 100}%;top:${ov.focus[1] * 100}%` }));
    where.textContent = [ov.focus && `focus ${ov.focus.join(", ")}`, ov.region && `region ${ov.region.join(", ")}`]
      .filter(Boolean).join("; ") || "none set";
  };
  let start = null;
  const at = (ev) => {
    const r = after.getBoundingClientRect();
    const c = (v) => Math.round(Math.min(1, Math.max(0, v)) * 1000) / 1000;
    return [c((ev.clientX - r.left) / r.width), c((ev.clientY - r.top) / r.height), ev.clientX, ev.clientY];
  };
  pick.addEventListener("pointerdown", (ev) => { start = at(ev); pick.setPointerCapture(ev.pointerId); });
  pick.addEventListener("pointerup", (ev) => {
    if (!start) return;
    const end = at(ev);
    if (Math.hypot(end[2] - start[2], end[3] - start[3]) < 6) {
      ov.focus = [start[0], start[1]];
    } else {
      const [x0, x1] = [start[0], end[0]].sort((a, b) => a - b);
      const [y0, y1] = [start[1], end[1]].sort((a, b) => a - b);
      if (x1 - x0 > 0.05 && y1 - y0 > 0.05) ov.region = [x0, y0, x1, y1];
    }
    start = null;
    marks();
    showOverrides();
  });

  const num = (label, value, attrs, onchange) => el("label", {}, label,
    el("input", { type: "number", value, ...attrs, onchange: (ev) => { onchange(ev.target.value); showOverrides(); } }));
  const setCorr = (key, v) => {
    const n = parseFloat(v);
    if (Number.isNaN(n) || n === CORR()[key]) delete corr[key]; else corr[key] = n;
  };

  const controls = el("fieldset", { class: "controls" }, el("legend", {}, "Settings for this photo"),
    el("label", {}, "Straighten verticals",
      el("select", { onchange: (ev) => { ev.target.value === "off" ? ov.verticals = false : delete ov.verticals; showOverrides(); } },
        el("option", { value: "auto", selected: ov.verticals !== false }, "automatic"),
        el("option", { value: "off", selected: ov.verticals === false }, "off"))),
    num("Shortest edge counted (share of the short side)", corr.verticals_min_line ?? CORR().verticals_min_line,
      { min: 0.03, max: 0.4, step: 0.01 }, (v) => setCorr("verticals_min_line", v)),
    num("Largest correction (degrees)", corr.verticals_max_deg ?? CORR().verticals_max_deg,
      { min: 1, max: 30, step: 1 }, (v) => setCorr("verticals_max_deg", v)),
    num("Rotate (degrees, + is clockwise)", ov.rotate ?? 0, { min: -45, max: 45, step: 0.1 }, (v) => {
      const n = parseFloat(v);
      if (!n) delete ov.rotate; else ov.rotate = n;
    }),
    num("Vibrance", ov.vibrance ?? CORR().vibrance, { min: 0, max: 0.6, step: 0.05 }, (v) => {
      const n = parseFloat(v);
      if (Number.isNaN(n) || n === CORR().vibrance) delete ov.vibrance; else ov.vibrance = n;
    }),
    el("label", {}, el("input", { type: "checkbox", checked: ov.wb !== false,
      onchange: (ev) => { ev.target.checked ? delete ov.wb : ov.wb = false; showOverrides(); } }), " White balance"),
    el("fieldset", { class: "wide spots" }, el("legend", {}, "Crop point and box, in % of the photo"),
      spot("fx", "Point, from the left"), spot("fy", "Point, from the top"),
      spot("x0", "Box, left edge"), spot("y0", "Box, top edge"), spot("x1", "Box, right edge"), spot("y1", "Box, bottom edge")),
    el("p", { class: "wide" }, "Crop point and box: ", where, " ",
      el("button", { type: "button", class: "quiet", onclick: () => {
        delete ov.focus; delete ov.region; marks(); showOverrides();
      } }, "Clear")),
    el("label", { class: "wide" }, "Card headline (step 3)",
      el("input", { type: "text", value: state.headlines[stem] || "", oninput: (ev) => { state.headlines[stem] = ev.target.value; } })),
    el("p", { class: "wide" }, el("button", { type: "button", class: "rerun", onclick: () => runProcess(stem) }, "Rerun this photo")),
  );

  const lines = ["verticals", "wb", "levels", "denoise", "rotate", "web", "master"]
    .filter((k) => rep[k]).flatMap((k) => [el("dt", {}, k), el("dd", {}, rep[k])]);

  const exportsBox = el("div", { class: "thumbs" });
  for (const row of rep.exports || []) {
    const url = state.files[row.file];
    if (!url) continue;
    exportsBox.append(el("figure", {},
      el("a", { href: url, download: row.file.replace("/", "_") }, el("img", { src: url, alt: row.platform, loading: "lazy" })),
      el("figcaption", {}, `${row.platform}, ${row.size}`, row.flag ? el("div", { class: "flag" }, row.flag) : null)));
  }
  const webFiles = Object.keys(state.files).filter((p) => p.startsWith(stem + "/web/"));
  const webFlags = ((state.web || {})[stem]?.files || []).filter((f) => f.flag)
    .map((f) => el("div", { class: "flag" }, `${f.file.split("/").pop()}: ${f.flag}`));
  const webNote = webFiles.length ? el("div", { class: "note" },
    `${webFiles.length} website files, listed in web-manifest.json in the zip.`, webFlags) : null;

  const panel = el("section", { class: "photo", "data-stem": stem },
    el("h3", {}, stem),
    el("div", { class: "pair" },
      el("figure", {}, el("img", { src: state.files[stem + "/_before.jpg"], alt: `${stem} original` }), el("figcaption", {}, "Original")),
      el("figure", {}, pick, el("figcaption", {}, "Corrected master: click for a crop point, drag for a box, or use the number fields"))),
    el("dl", { class: "log-lines" }, lines),
    controls, exportsBox, webNote);
  after.addEventListener("load", marks, { once: true });
  marks();
  return panel;
}

function renderSheets(names) {
  const box = $("#sheets");
  box.replaceChildren(...names.sort().map((n) => el("figure", {},
    el("img", { src: state.files[n], alt: "Review sheet " + n }), el("figcaption", {}, n))));
}

// ---------------------------------------------------------------- step 3: cards

async function brandFile(input, kind) {
  const f = input.files[0];
  if (!f) { delete state.brandFiles[kind]; return; }
  const name = kind + f.name.slice(f.name.lastIndexOf(".")).toLowerCase();
  const bytes = await f.arrayBuffer();
  await call("brandFile", { name, bytes }, [bytes]);
  state.brandFiles[kind] = name;
}

async function makeCards() {
  const specs = Object.keys(state.report).sort()
    .filter((stem) => (state.headlines[stem] || "").trim())
    .map((stem) => {
      const ov = state.overrides[stem] || {};
      const spec = { id: "post", source: stem, headline: state.headlines[stem].trim() };
      if (ov.focus) spec.focus = ov.focus;
      if (ov.region) spec.region = ov.region;
      return spec;
    });
  if (!specs.length) return setStatus("Add a card headline to at least one photo in step 2.", false, true);
  setBusy(true);
  try {
    setStatus("Making cards", true);
    const res = await call("cards", { specs, config: config() });
    storeFiles(res.files);
    const box = $("#cards");
    box.replaceChildren(...Object.keys(res.files).sort().map((p) => el("figure", {},
      el("a", { href: state.files[p], download: p.replace("/", "_") }, el("img", { src: state.files[p], alt: p })),
      el("figcaption", {}, p))));
    setStatus(`Done: ${Object.keys(res.files).length} cards.`);
    await runVerify();
  } catch (e) {
    setStatus(e.message, false, true);
  } finally {
    setBusy(false);
  }
}

// ---------------------------------------------------------------- step 4: download

async function download() {
  setBusy(true);
  try {
    setStatus("Packing the zip", true);
    const res = await call("zip");
    const url = URL.createObjectURL(new Blob([res.zip], { type: "application/zip" }));
    el("a", { href: url, download: "photo-kit-out.zip" }).click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    setStatus(`Zip ready: ${(res.zip.byteLength / 1e6).toFixed(1)} MB.`);
  } catch (e) {
    setStatus(e.message, false, true);
  } finally {
    setBusy(false);
  }
}

async function resetAll() {
  setBusy(true);
  await call("reset");
  for (const url of Object.values(state.files)) URL.revokeObjectURL(url);
  Object.assign(state, { picked: new Map(), sent: new Set(), report: {}, web: {}, files: {}, overrides: {}, headlines: {}, brandFiles: {} });
  for (const id of ["#photos", "#sheets", "#cards", "#picked"]) $(id).replaceChildren();
  for (const id of ["#step-review", "#step-cards", "#step-download", "#log"]) $(id).hidden = true;
  $("#log").textContent = "";
  $("#pick").value = $("#logo").value = $("#font").value = "";
  setStatus("Ready.");
  setBusy(false);
}

// ---------------------------------------------------------------- start

const drop = $("#drop");
$("#pick").addEventListener("change", (ev) => addPicked(ev.target.files));
drop.addEventListener("dragover", (ev) => { ev.preventDefault(); drop.classList.add("over"); });
drop.addEventListener("dragleave", () => drop.classList.remove("over"));
drop.addEventListener("drop", (ev) => { ev.preventDefault(); drop.classList.remove("over"); addPicked(ev.dataTransfer.files); });
$("#run").addEventListener("click", () => runProcess(""));
$("#reset").addEventListener("click", resetAll);
$("#make-cards").addEventListener("click", makeCards);
$("#download").addEventListener("click", download);
$("#logo").addEventListener("change", (ev) => brandFile(ev.target, "logo").catch((e) => setStatus(e.message, false, true)));
$("#font").addEventListener("change", (ev) => brandFile(ev.target, "font").catch((e) => setStatus(e.message, false, true)));

setBusy(true);
call("init").then(({ versions, defaults }) => {
  state.defaults = defaults;
  for (const [k, v] of Object.entries(defaults.brand)) {
    const input = $("#c-" + k);
    if (input && typeof v === "string") input.value = v.toLowerCase();
  }
  $("#versions").textContent = `photo_kit ${versions.photo_kit}, Python ${versions.python}, Pillow ${versions.pillow}, ` +
    `numpy ${versions.numpy}, OpenCV ${versions.opencv}.`;
  state.ready = true;
  setStatus("Ready. Choose photos to start.");
  setBusy(false);
}).catch((e) => setStatus("Python could not load: " + e.message, false, true));
