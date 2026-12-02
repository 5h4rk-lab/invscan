const $ = s => document.querySelector(s);
{ const lg = $(".top .hen"); const fall = () => { lg.src = "/static/hen.png"; }; lg.addEventListener("error", fall, { once: true }); if (lg.complete && !lg.naturalWidth) fall(); }
const ls = (k, fb) => { try { return JSON.parse(localStorage.getItem(k)) ?? fb; } catch { return fb; } };  // a damaged saved value must never stop the page
let zxP = null;  // the code reader is only loaded when scanning needs it
function zxReady() {
  return zxP ||= new Promise((ok, no) => {
    const set = () => { ZXingWASM.setZXingModuleOverrides({ locateFile: p => "/static/vendor/" + p }); ok(); };
    if (window.ZXingWASM) return set();
    const sc = document.createElement("script"); sc.src = "/static/vendor/zxing-reader.js"; sc.onload = set;
    sc.onerror = () => { zxP = null; no(new Error("Could not load the code reader. Check your connection.")); }; document.head.append(sc);
  });
}
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const state = { pin: localStorage.pin || "", bin: ls("bin", null), view: "", cam: null, paused: false, last: "", lastT: 0, lastSeen: 0, busy: false, firstHome: true, open: new Set(ls("treeOpen", [])), hoverEl: null, cats: [], cat: { id: null, q: "", sort: "relevance", f: {} } };

/* ---------- api ---------- */
function setPin(p) {
  state.pin = p; localStorage.pin = p;
  document.cookie = "pin=" + encodeURIComponent(p) + ";path=/;max-age=31536000;SameSite=Strict;Secure";
}
function askPin() {
  return new Promise(res => openSheet(`<h3>Enter your PIN</h3><p class="muted sm">Needed once per device.</p>
    <input class="field" name="pin" aria-label="PIN" type="password" autocomplete="current-password" required autofocus>
    <button class="btn primary" type="submit">Unlock</button>`, f => { res(f.get("pin")); }, () => res(null)));
}
const NOCONN = "Cannot reach invscan. Check your connection.";
async function api(path, body, retry = true, method, signal) {
  const hdr = { "Content-Type": "application/json", "X-Pin": state.pin };
  const opts = method ? { method, headers: hdr, body: body ? JSON.stringify(body) : undefined } : body ? { method: "POST", headers: hdr, body: JSON.stringify(body) } : { headers: { "X-Pin": state.pin } };
  let r;
  try { r = await fetch(path, { ...opts, signal }); }
  catch (e) { throw Object.assign(new Error(e.name === "AbortError" ? "No answer from the server." : NOCONN), { net: true, timeout: e.name === "AbortError" }); }  // never show the browser's "Failed to fetch"
  if (r.status === 401 && retry) { const p = await askPin(); if (p) { setPin(p); return api(path, body, false, method, signal); } }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(typeof j.detail === "string" ? j.detail : Array.isArray(j.detail) ? "Check the numbers and try again." : r.status >= 500 ? "The server had a problem (" + r.status + "). Try again in a moment." : "Request failed (" + r.status + ")"), { status: r.status });
  return j;
}
/* a failed load is an error card with Retry, never an empty list */
function showFail(box, e, retry, what = "") {
  box.innerHTML = `<div class="card errcard" role="alert"><b>${esc(e.net || !what ? e.message : what + ": " + e.message)}</b><div class="acts"><button class="btn sm" type="button" data-retry>Retry</button></div></div>`;
  box.querySelector("[data-retry]").onclick = () => retry();
}
const img = (u, n) => u && !/blank_image/.test(u) ? `<img class="thumb" src="${esc(u)}" alt="" loading="lazy">` : `<div class="thumb empty">${esc((n || "?").slice(0, 3))}</div>`;
const tag = (path, unplaced, id) => `<${id ? `a href="#loc/${id}"` : "span"} class="tag${unplaced ? " warn" : ""}${id ? " link" : ""}" title="${esc(path)}">${esc(path).split("/").map(s => s.replace(/ /g, "&nbsp;")).join("/&#8203;")}</${id ? "a" : "span"}>`;  // lines break only after a slash
const safeUrl = u => /^https?:\/\//i.test(u || "") ? u : "";
const plink = (id, html, cls = "") => `<a class="${cls}" href="#part/${id}"${/thumb-link/.test(cls) ? ' tabindex="-1" aria-hidden="true"' : ""}>${html}</a>`;  // the picture link repeats the name link: keep it out of the tab order
const CHECK = '<svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>', WARN = '<svg viewBox="0 0 24 24"><path d="M12 7v6M12 17h.01"/></svg>', CROSS = '<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>';
/* toasts live in a polite status region, in the top layer so they show above an open sheet; {action, onAction} adds a button such as Undo */
function toast(t, o = {}) {
  const box = $("#toasts"), d = document.createElement("div"); d.className = "toast";
  const sp = document.createElement("span"); sp.textContent = t; d.append(sp);
  let tm; const gone = () => { clearTimeout(tm); d.remove(); if (!box.children.length) try { box.hidePopover(); } catch { /* not open */ } };
  if (o.action) { const b = document.createElement("button"); b.type = "button"; b.textContent = o.action; b.onclick = () => { gone(); o.onAction?.(); }; d.append(b); }
  try { box.showPopover(); } catch { /* already open, or no popover support */ }
  box.append(d);
  const arm = () => { clearTimeout(tm); if (!o.sticky) tm = setTimeout(gone, o.ms || (o.action ? 7000 : 4500)); };
  d.onmouseenter = d.onfocusin = () => clearTimeout(tm); d.onmouseleave = d.onfocusout = arm; arm();
  return gone;
}

/* ---------- sheet ---------- */
function openSheet(html, onSubmit, onCancel, cancelText = "Cancel") {
  const d = $("#sheet"), f = $("#sheetForm");
  f.innerHTML = html + `<button class="btn quiet" type="button" data-x>${cancelText}</button>`;
  const h = f.querySelector("h3"); if (h) { h.id = "sheetTitle"; d.setAttribute("aria-labelledby", "sheetTitle"); } else d.removeAttribute("aria-labelledby");
  let done = false;
  f.onsubmit = async e => { e.preventDefault(); if (done) return; const fd = new FormData(f); done = true; d.close(); await onSubmit?.(fd); };
  f.querySelector("[data-x]").onclick = () => d.close();
  d.onclose = () => { if (!done) onCancel?.(); state.paused = false; state.lastSeen = Date.now(); };
  state.paused = true; d.showModal();
}

/* ---------- editable quantity ---------- */
const qbtn = (id, name, v) => `<button class="qbtn" type="button" data-qty data-id="${id}" data-name="${esc(name)}" data-val="${esc(v)}" aria-label="Edit quantity of ${esc(name)}">${esc(v)}</button>`;
function qtySheet(id, name, val, after) {
  openSheet(`<h3>How many <span class="mono">${esc(name)}</span>?</h3>
   <p class="muted sm">Set the exact number on hand. The change is kept in the item's history.</p>
   <div class="stepper"><button class="btn" type="button" data-d="-1" aria-label="One less">&minus;</button>
    <input class="field mono" name="qty" aria-label="Quantity" type="number" inputmode="decimal" min="0" step="any" value="${esc(val)}" required autofocus>
    <button class="btn" type="button" data-d="1" aria-label="One more">+</button></div>
   <button class="btn primary" type="submit">Save quantity</button>`,
    async f => {
      try { const r = await api(`/api/stock/${id}/qty`, { qty: +f.get("qty") }); peekCache.clear(); toast(`${name}: ${r.qty}`); after ? after(r) : refresh(); }
      catch (e) { toast(e.message); }
    });
  const i = $("#sheetForm input[name=qty]");
  $("#sheetForm").querySelectorAll("[data-d]").forEach(b => b.onclick = () => { i.value = Math.max(0, (+i.value || 0) + +b.dataset.d); });
  i.select();
}
function refresh() { state.view === "builds" ? loadBuilds() : state.view === "build" ? loadBuild(state.partId) : state.view === "order" ? loadOrder() : state.view === "places" ? loadPlaces() : state.view === "loc" ? loadLoc(state.locId) : state.view === "find" ? runFind() : state.view === "home" ? loadHome() : state.view === "part" ? loadPart(state.partId) : state.view === "cat" ? loadCat(state.catId) : 0; }
document.addEventListener("click", e => {
  const b = e.target.closest("[data-qty]"); if (!b) return;
  qtySheet(+b.dataset.id, b.dataset.name, b.dataset.val, b.dataset.after ? r => { b.textContent = r.qty; b.dataset.val = r.qty; } : null);
});

/* ---------- photos ---------- */
async function shrinkPhoto(file, max = 1600) {
  const bm = await createImageBitmap(file), k = Math.min(1, max / Math.max(bm.width, bm.height));
  const c = document.createElement("canvas"); c.width = Math.round(bm.width * k); c.height = Math.round(bm.height * k);
  c.getContext("2d").drawImage(bm, 0, 0, c.width, c.height);
  return new Promise(r => c.toBlob(r, "image/jpeg", 0.82));
}
async function uploadPhoto(partId, file) {
  const blob = await shrinkPhoto(file);
  const r = await fetch(`/api/part/${partId}/image`, { method: "POST", headers: { "X-Pin": state.pin, "Content-Type": "image/jpeg" }, body: blob });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : "Photo upload failed (" + r.status + ")");
  return j;
}

/* ---------- add by hand ---------- */
function finishManual(r) {
  state.view === "scan" || (location.hash = "#scan");
  showResult("ok", r.new_part ? "Added to inventory (new part)" : "Added to inventory", r, r.message ? esc(r.message) : "");
  card("", `<div class="name">${esc(r.name)}</div><div class="sm muted">Added ${esc(r.qty)} to ${esc(r.path || "")}</div>`, r.thumbnail);
}
function damagedSheet(prefill = "") {
  openSheet(`<h3>Label won't scan</h3>
    <p class="muted sm">When the square code is worn or covered, type what is printed after <b>PN:</b> on the label. It ends in <span class="mono">-ND</span>. DigiKey fills in the rest.</p>
    <label>DigiKey part number<input class="field mono" name="pn" placeholder="2521-IS32CG5317EVK_KIT-ND" value="${esc(prefill)}" required autocapitalize="characters" autocomplete="off" spellcheck="false" autofocus></label>
    <label>Quantity<input class="field" name="qty" type="number" inputmode="numeric" min="1" required placeholder="1"></label>
    <div class="grid2"><label>Lot code (optional)<input class="field" name="lot" autocomplete="off"></label><label>Date code (optional)<input class="field" name="dc" autocomplete="off"></label></div>
    ${state.bin ? `<div>${tag(state.bin.path)}</div>` : `<label>Where is it?<textarea class="field" name="note" required placeholder="Blue box under the desk, left side"></textarea></label>`}
    <button class="btn primary" type="submit">Add to inventory</button>`,
    async f => {
      const body = { name: f.get("pn").trim(), qty: +f.get("qty"), location_id: state.bin?.id ?? null, note: (f.get("note") || "").trim() || null, lot_code: (f.get("lot") || "").trim(), date_code: (f.get("dc") || "").trim() };
      try { finishManual(await api("/api/part/new", body)); } catch (e) { toast(e.message); }
    });
}
const segHtml = kind => `<div class="seg" role="group" aria-label="What are you adding"><button type="button" data-seg="part" class="${kind === "part" ? "on" : ""}">Any part</button><button type="button" data-seg="supply" class="${kind === "supply" ? "on" : ""}">Power supply</button></div>`;
function wireSeg(kind, current) {
  document.querySelectorAll("#sheetForm [data-seg]").forEach(b => b.onclick = () => {
    if (b.dataset.seg === kind) return; const v = current(); $("#sheet").close();
    setTimeout(() => b.dataset.seg === "supply" ? supplySheet(v) : handSheet(v), 60);
  });
}
async function handSheet(prefill = "") {
  try { await loadCats(); } catch { /* the category choice is optional */ }
  openSheet(`<h3>Add a part</h3>${segHtml("part")}
   <p class="muted sm">For parts with no DigiKey label. Type a name or part number. A DigiKey number such as 296-19733-5-ND fills in the details for you.</p>
   <label>Part number or name<input class="field" name="name" value="${esc(prefill)}" placeholder="Blue relay module" required autocomplete="off"></label>
   <label>Description (optional)<input class="field" name="description" placeholder="5V 1-channel, from the bench drawer" autocomplete="off"></label>
   <label>Quantity<input class="field" name="qty" type="number" inputmode="numeric" min="1" required placeholder="1"></label>
   <label>Category<select class="field" name="category"><option value="">Automatic (DigiKey, else Miscellaneous)</option>${state.cats.slice().sort((a, b) => a.path.localeCompare(b.path)).map(c => `<option value="${c.id}">${esc(c.path.split("/").join(" / "))}</option>`).join("")}</select></label>
   <div class="photo-pick"><button class="btn sm" type="button" id="pickPhoto">Take or choose a photo</button><span id="photoName">So it shows up when you search</span></div>
   <input name="photo" id="photoIn" type="file" accept="image/*" capture="environment" hidden>
   ${state.bin ? `<div>${tag(state.bin.path)}</div>` : `<label>Where is it?<textarea class="field" name="note" required placeholder="Blue box under the desk, left side"></textarea></label>`}
   <button class="btn primary" type="submit">Add part</button>`,
    async f => {
      const body = { name: f.get("name").trim(), description: (f.get("description") || "").trim(), qty: +f.get("qty"), category: +f.get("category") || null, location_id: state.bin?.id ?? null, note: (f.get("note") || "").trim() || null };
      let r;
      try { r = await api("/api/part/new", body); } catch (e) { toast(e.message); return; }
      const photo = f.get("photo");
      if (photo && photo.size) {
        try { const u = await uploadPhoto(r.part_id, photo); r.thumbnail = u.thumbnail || r.thumbnail; }
        catch (e) { toast("Added, but the photo failed: " + e.message); }
      }
      finishManual(r);
    });
  $("#pickPhoto").onclick = () => $("#photoIn").click();
  $("#photoIn").onchange = e => { $("#photoName").textContent = e.target.files[0] ? "Photo ready: " + e.target.files[0].name : "So it shows up when you search"; };
  wireSeg("part", () => $("#sheetForm [name=name]").value);
}
async function supplySheet(prefill = "") {
  let info = { models: [], kinds: [] };
  try { info = await api("/api/supplies"); } catch { /* the form still works without suggestions */ }
  openSheet(`<h3>Add a part</h3>${segHtml("supply")}
   <p class="muted sm">One model can come in several configurations. Each voltage is kept as its own item under the model, with its own stock and bin.</p>
   <label>Model<input class="field mono" name="model" list="supModels" value="${esc(prefill)}" placeholder="LRS-350" required autocomplete="off"></label>
   <datalist id="supModels">${info.models.map(m => `<option value="${esc(m.name)}">`).join("")}</datalist>
   <div class="sm muted" id="supHave"></div>
   <div class="grid2"><label>Output voltage<input class="field" name="voltage" inputmode="decimal" placeholder="24" required autocomplete="off"></label>
    <label>Max current (A)<input class="field" name="current" inputmode="decimal" placeholder="14.6" autocomplete="off"></label></div>
   <div class="grid2"><label>Power (W, optional)<input class="field" name="watts" inputmode="decimal" placeholder="350" autocomplete="off"></label>
    <label>Quantity<input class="field" name="qty" type="number" inputmode="numeric" min="1" required placeholder="1"></label></div>
   <label>Manufacturer (optional)<input class="field" name="maker" placeholder="Mean Well" autocomplete="off"></label>
   <label>Type<select class="field" name="kind"><option value="">Not sure</option>${info.kinds.map(k => `<option>${esc(k)}</option>`).join("")}</select></label>
   <div class="grid2"><label>Input (optional)<input class="field" name="input_range" placeholder="90-264VAC" autocomplete="off"></label>
    <label>Connector (optional)<input class="field" name="connector" placeholder="Screw terminal" autocomplete="off"></label></div>
   <label>Mounting (optional)<input class="field" name="mounting" placeholder="Chassis, DIN rail, desktop" autocomplete="off"></label>
   <div class="photo-pick"><button class="btn sm" type="button" id="pickPhoto">Take or choose a photo</button><span id="photoName">So it shows up when you search</span></div>
   <input name="photo" id="photoIn" type="file" accept="image/*" capture="environment" hidden>
   ${state.bin ? `<div>${tag(state.bin.path)}</div>` : `<label>Where is it?<textarea class="field" name="note" required placeholder="Blue box under the desk, left side"></textarea></label>`}
   <button class="btn primary" type="submit">Add power supply</button>`,
    async f => {
      const body = { model: f.get("model").trim(), voltage: f.get("voltage").trim(), current: f.get("current").trim(), watts: f.get("watts").trim(), qty: +f.get("qty"),
        maker: f.get("maker").trim(), kind: f.get("kind"), input_range: f.get("input_range").trim(), connector: f.get("connector").trim(), mounting: f.get("mounting").trim(),
        location_id: state.bin?.id ?? null, note: (f.get("note") || "").trim() || null };
      let r;
      try { r = await api("/api/supply/new", body); } catch (e) { toast(e.message); return; }
      const photo = f.get("photo");
      if (photo && photo.size) {
        try { const u = await uploadPhoto(r.part_id, photo); r.thumbnail = u.thumbnail || r.thumbnail; }
        catch (e) { toast("Added, but the photo failed: " + e.message); }
      }
      finishManual(r);
    });
  const have = () => {
    const m = info.models.find(x => x.name.toLowerCase() === $("#sheetForm [name=model]").value.trim().toLowerCase());
    $("#supHave").innerHTML = m ? `Already have: ${m.variants.length ? m.variants.map(v => `<a href="#part/${v.id}">${esc(v.name.slice(m.name.length).trim())}</a> (${esc(v.stock)})`).join(", ") : "no configurations yet"}` : "";
  };
  wireSeg("supply", () => $("#sheetForm [name=model]").value);
  $("#sheetForm [name=model]").oninput = have; have();
  $("#supHave").onclick = e => { if (e.target.closest("a")) $("#sheet").close(); };
  $("#pickPhoto").onclick = () => $("#photoIn").click();
  $("#photoIn").onchange = e => { $("#photoName").textContent = e.target.files[0] ? "Photo ready: " + e.target.files[0].name : "So it shows up when you search"; };
}
$("#handBtn").onclick = () => handSheet();
$("#dmgBtn").onclick = () => damagedSheet();

/* ---------- printing ---------- */
let printBusy = false;  // one print job at a time: a second tap while one is in flight would print twice
async function printSheet(model, ids, title) {
  if (printBusy) { toast("A label is still being sent. Wait for it to finish."); return; }
  let info;
  try { info = await api(`/api/printing?model=${model}&ids=${ids.join(",")}`); } catch (e) { toast(e.message); return; }
  const sv = ls("printPrefs", {}), tpls = info.templates[model] || [], saved = sv && typeof sv === "object" && !Array.isArray(sv) ? sv : {};
  if (!tpls.length) { toast("InvenTree has no enabled label template for this. Add one in InvenTree."); return; }
  const up = info.printers.filter(p => p.ok), down = info.printers.filter(p => !p.ok);
  const outDefault = up.find(p => p.id === saved.machine)?.id || up[0]?.id || "pdf";
  // tape designs only go to the tape printer, and it only takes those
  const isTape = x => /^invscan tape/i.test(x.name);
  const fits = out => tpls.filter(x => isTape(x) === (out === "tape"));
  const options = out => {
    const list = fits(out), key = out === "tape" ? model + "Tape" : model;
    const pick = list.find(x => x.id === saved[key]) || list.find(x => /^invscan/i.test(x.name)) || list.find(x => x.name.includes("QR + Text")) || list[0];
    return list.map(x => `<option value="${x.id}" ${x === pick ? "selected" : ""}>${esc(/\d+x\d+|\d+ ?mm/.test(x.name) ? x.name : x.name + " (" + x.size + ")")}</option>`).join("");
  };
  const kind = { stocklocation: "bin label", stockitem: "item label", part: "part label" }[model] || "label";
  const heading = ids.length > 1 ? `${ids.length} ${kind}s` : kind;
  openSheet(`<h3>Print ${heading}</h3><p class="muted sm">${esc(title)}</p>
    <label>Send to<select class="field" name="out">${up.map(p => `<option value="${esc(p.id)}" ${p.id === outDefault ? "selected" : ""}>${esc(p.name)}</option>`).join("")}<option value="pdf" ${outDefault === "pdf" ? "selected" : ""}>PDF to open or AirPrint</option></select></label>
    <label>Label<select class="field" name="template">${options(outDefault)}</select></label>
    ${tpls.some(isTape) && !up.some(p => p.id === "tape") ? '<p class="muted sm">The tape printer is for equipment only.</p>' : ""}
    ${down.length ? `<div class="note">${down.map(p => `${esc(p.name)} is not available in InvenTree: ${esc(p.error || "inactive")}.`).join("<br>")}</div>` : ""}
    <button class="btn primary" type="submit">Print</button>`,
    async f => {
      const out = f.get("out"), template = +f.get("template");
      localStorage.printPrefs = JSON.stringify({ ...saved, [out === "tape" ? model + "Tape" : model]: template, machine: out === "pdf" ? saved.machine : out });
      printBusy = true; document.body.classList.add("printing");
      const stopMsg = toast(ids.length > 1 ? `Sending ${ids.length} labels...` : "Sending label...", { sticky: true });
      // the tape printer takes up to 30 labels per job; a job shares one blank lead, so batches of 30 waste the least
      const batches = out === "tape" ? Array.from({ length: Math.ceil(ids.length / 30) }, (_, i) => ids.slice(i * 30, i * 30 + 30)) : [ids];
      try {
        let last = null;
        for (const [i, batch] of batches.entries()) {
          const ac = new AbortController(), t = setTimeout(() => ac.abort(), 60000);
          try { last = await api("/api/print", { model, ids: batch, template, machine: out === "pdf" ? null : out }, true, undefined, ac.signal); }
          catch (e) {
            if (!e.net) throw e;  // no answer: the job may already be out there
            openSheet(`<h3>No answer yet</h3><p class="sm">${i ? `${i * 30} of ${ids.length} labels were sent. ` : ""}The label may still print. Check the printer before you try again, or you may get two copies.</p>`, null, null, "Close"); return;
          } finally { clearTimeout(t); }
          if (!last.ok) { openSheet(`<h3>Could not print</h3><p class="sm">${i ? `${i * 30} of ${ids.length} labels were sent. ` : ""}${esc(last.message)}</p>`, null, null, "Close"); return; }
        }
        if (last.mode === "printer") toast(batches.length > 1 ? `${ids.length} labels sent in ${batches.length} batches.` : last.message);
        else openSheet(`<h3>Label ready</h3>${last.message && last.message !== "PDF ready." ? `<p class="note">${esc(last.message)}</p>` : ""}
          <a class="btn primary" href="${esc(last.url)}" target="_blank" rel="noopener">Open label PDF</a>`, null, null, "Close");
      } catch (e) { toast(e.message); }
      finally { stopMsg(); printBusy = false; document.body.classList.remove("printing"); }
    });
  const out = $("#sheet [name=out]"), tpl = $("#sheet [name=template]");
  out.onchange = () => { tpl.innerHTML = options(out.value); };
}

/* ---------- bin ---------- */
function renderBin() {
  const b = $("#binbar");
  if (state.bin) {
    b.className = "binbar on";
    b.innerHTML = `<div class="binhead"><small>Putting bags in</small>${tag(state.bin.path)}</div>
      <div class="binacts">${hasRoom(state.bin.path) ? "" : '<button class="btn sm" data-room>Add room</button>'}<a class="btn sm" href="#loc/${state.bin.id}">What is inside</a><button class="btn sm" data-print>Print bin label</button><button class="btn sm" data-bin>Change</button></div>`;
  } else {
    b.className = "binbar note";
    b.innerHTML = `<div class="binhead"><b>No bin set</b><small>Scan a bin label, or write a note about where each bag goes.</small></div>
      <div class="binacts"><button class="btn sm primary" data-bin>Set bin</button></div>`;
  }
  b.querySelector("[data-bin]").onclick = binSheet;
  const rb = b.querySelector("[data-room]"); if (rb) rb.onclick = roomSheet;
  const pb = b.querySelector("[data-print]"); if (pb) pb.onclick = () => printSheet("stocklocation", [state.bin.id], state.bin.path);
}
function setBin(b) { state.bin = b; localStorage.bin = JSON.stringify(b); renderBin(); }
/* ---------- places: rooms are the top level; cabinets, drawers and bins sit inside ---------- */
const isRoom = n => /^room\b/i.test(n || "");
const byName = (a, b) => a.name.localeCompare(b.name, undefined, { numeric: true });
const kidsOf = id => (state.places || []).filter(p => (p.parent ?? null) === id);
const roomsOf = all => all.filter(p => !p.parent && isRoom(p.name)).sort(byName);
async function loadPlacesData() { try { state.places = await api("/api/places"); } catch { state.places = state.places || []; } return state.places; }
function roomPicker(rooms, current, { none = true } = {}) {
  const cur = rooms.some(r => r.name === current) ? current : (rooms[0]?.name ?? "__new");
  return `<div class="roomsec"><label>Room<select class="field" name="roomsel">${rooms.map(r => `<option value="${esc(r.name)}" ${r.name === cur ? "selected" : ""}>${esc(r.name)}</option>`).join("")}<option value="__new" ${cur === "__new" ? "selected" : ""}>New room...</option>${none ? '<option value="__none">No room</option>' : ""}</select></label>
    <input class="field" name="roomnew" placeholder="Room number, like 204" autocomplete="off" ${cur === "__new" ? "" : "hidden"}></div>`;
}
function wireRoomPicker(onChange) {
  const sel = $("#sheetForm [name=roomsel]"), nw = $("#sheetForm [name=roomnew]");
  sel.onchange = () => { nw.hidden = sel.value !== "__new"; if (!nw.hidden) nw.focus(); onChange?.(); };
  nw.oninput = () => onChange?.();
}
const readRoom = f => { const v = f.get("roomsel"); return v === "__new" ? (f.get("roomnew") || "").trim() : v === "__none" ? "" : (v || ""); };
function binBody(f) {
  const path = (f.get("path") || "").trim();
  if (path) return { path };
  if (f.get("roomsel") === "__new" && !readRoom(f)) { toast("Type the room number, or choose No room"); return null; }
  const b = { room: readRoom(f), cabinet: (f.get("cabinet") || "").trim(), drawer: (f.get("drawer") || "").trim(), bin: (f.get("bin") || "").trim() };
  if (!Object.values(b).some(Boolean)) { toast("Choose a room or fill in the place"); return null; }
  return b;
}
const hasRoom = p => (p || "").split("/").some(s => s.trim().toLowerCase().startsWith("room"));
async function binSheet() {
  const all = await loadPlacesData(), rooms = roomsOf(all), last = JSON.parse(localStorage.binParts || "{}");
  openSheet(`<h3>Where are bags going?</h3>
   <p class="muted sm">Point the camera at a bin label, or choose the place. Pick what is already there, or type a new name and it is created.</p>
   ${roomPicker(rooms, last.room)}
   <label>Cabinet or shelf<input class="field" name="cabinet" list="dlCab" placeholder="Cabinet A" value="${esc(last.cabinet || "")}" autocomplete="off"></label>
   <div class="grid2"><label>Drawer<input class="field" name="drawer" list="dlDr" placeholder="Drawer 3" autocomplete="off"></label><label>Bin or box<input class="field" name="bin" list="dlBin" placeholder="Bin 2" autocomplete="off"></label></div>
   <datalist id="dlCab"></datalist><datalist id="dlDr"></datalist><datalist id="dlBin"></datalist>
   <details><summary class="sm muted" style="cursor:pointer">Type a full path instead</summary><input class="field mono" name="path" aria-label="Full place path" placeholder="Room 204 / Cabinet A / Drawer 3 / Bin 2" style="margin-top:8px"></details>
   <button class="btn primary" type="submit">Use this place</button>
   <button class="btn" type="button" id="mkprint">Create it and print its label</button>
   <button class="btn" type="button" id="nobin">No bin label: I'll write a note instead</button>`,
    async f => { const body = binBody(f); if (body) { rememberBin(f); try { setBin(await api("/api/bin", body)); } catch (e) { toast(e.message); } } });
  // suggestions: what already exists inside the chosen room, cabinet and drawer, so names are picked, not retyped
  const lists = () => {
    const f = new FormData($("#sheetForm")), rn = readRoom(f), pl = state.places || [];
    const room = rn ? pl.find(p => !p.parent && p.name.toLowerCase() === rn.toLowerCase()) : null, root = rn ? (room ? room.id : -1) : null;
    const kids = id => id === -1 ? [] : kidsOf(id).filter(p => id !== null || (!isRoom(p.name) && p.name !== "Unplaced"));
    const named = (id, n) => kids(id).find(p => p.name.toLowerCase() === (n || "").trim().toLowerCase());
    const cab = named(root, f.get("cabinet")), dr = cab ? named(cab.id, f.get("drawer")) : null;
    const opts = a => a.sort(byName).map(p => `<option value="${esc(p.name)}">`).join("");
    $("#dlCab").innerHTML = opts(kids(root)); $("#dlDr").innerHTML = cab ? opts(kids(cab.id)) : ""; $("#dlBin").innerHTML = dr ? opts(kids(dr.id)) : "";
  };
  wireRoomPicker(lists); lists();
  ["cabinet", "drawer"].forEach(n => $(`#sheetForm [name=${n}]`).addEventListener("input", lists));
  $("#nobin").onclick = () => { setBin(null); $("#sheet").close(); };
  $("#mkprint").onclick = async () => {
    const f = new FormData($("#sheetForm")), body = binBody(f); if (!body) return;
    rememberBin(f);
    try { const b = await api("/api/bin", body); setBin(b); $("#sheet").close(); setTimeout(() => printSheet("stocklocation", [b.id], b.path), 80); } catch (e) { toast(e.message); }
  };
}
function rememberBin(f) { localStorage.binParts = JSON.stringify({ room: readRoom(f), cabinet: (f.get("cabinet") || "").trim() }); }
async function roomSheet() {
  const rooms = roomsOf(await loadPlacesData()), last = JSON.parse(localStorage.binParts || "{}");
  openSheet(`<h3>Put it in a room</h3>
   <p class="muted sm">${tag(state.bin.path)}</p>
   <p class="sm">The top level of this place and everything inside it moves into the room. Other bins in the same cabinet get the room too.</p>
   ${roomPicker(rooms, last.room, { none: false })}
   <button class="btn primary" type="submit">Put in this room</button>`,
    async f => { const room = readRoom(f); if (!room) { toast("Choose a room"); return; } try { const r = await api(`/api/bin/${state.bin.id}/room`, { room }); setBin(r); toast("Now in " + r.path); } catch (e) { toast(e.message); } });
  wireRoomPicker();
}
function newRoomSheet() {
  openSheet(`<h3>New room</h3><label>Room number or name<input class="field" name="room" placeholder="204" required autofocus autocomplete="off"></label>
    <button class="btn primary" type="submit">Add room</button>`,
    async f => { try { const r = await api("/api/bin", { room: f.get("room") }); toast("Added " + r.path); loadPlaces(); } catch (e) { toast(e.message); } });
}
async function moveToRoomSheet(id, name, after) {
  const rooms = roomsOf(await loadPlacesData());
  openSheet(`<h3>Move ${esc(name)} into a room</h3><p class="sm muted">${esc(name)} and everything inside it moves into the room you choose.</p>
    ${roomPicker(rooms, "", { none: false })}<button class="btn primary" type="submit">Move</button>`,
    async f => { const room = readRoom(f); if (!room) { toast("Choose a room"); return; } try { await api(`/api/bin/${id}/room`, { room }); toast("Moved into " + room); after(); } catch (e) { toast(e.message); } });
  wireRoomPicker();
}
function addInsideSheet(d) {
  openSheet(`<h3>Add inside ${esc(d.name)}</h3><label>Name<input class="field" name="name" placeholder="${isRoom(d.name) ? "Cabinet A" : "Drawer 4"}" required autofocus autocomplete="off"></label>
    <button class="btn primary" type="submit">Add</button>`,
    async f => { const n = f.get("name").trim().replace(/\s*\/\s*/g, "-"); try { await api("/api/bin", { path: d.path + " / " + n }); toast("Added " + n); loadLoc(d.id); } catch (e) { toast(e.message); } });
}
const DOOR = '<svg viewBox="0 0 24 24"><path d="M5 21V4.5A1.5 1.5 0 016.5 3h11A1.5 1.5 0 0119 4.5V21M3 21h18"/><circle cx="15" cy="12.5" r=".8" fill="currentColor"/></svg>';
async function loadPlaces() {
  const box = $("#placesBody");
  box.innerHTML = `<div class="findhead"><h1>Places</h1></div><div class="tiles">${'<div class="ctile"><div class="sk" style="width:45%;height:34px"></div><div class="sk" style="width:70%;margin-top:14px"></div></div>'.repeat(3)}</div>`;
  let all;
  try { all = state.places = await api("/api/places"); }
  catch (e) { showFail(box, e, loadPlaces, "Could not load places"); box.insertAdjacentHTML("afterbegin", '<div class="findhead"><h1>Places</h1></div>'); return; }  // a failed request is not "no places yet"
  const top = all.filter(p => !p.parent && p.name !== "Unplaced"), rooms = top.filter(p => isRoom(p.name)).sort(byName), loose = top.filter(p => !isRoom(p.name)).sort(byName);
  const sub = id => kidsOf(id).sort(byName).map(k => k.name);
  const tile = p => `<a class="ctile" href="#loc/${p.id}"><span class="stack"><i class="glyph">${DOOR}</i></span><span class="n">${esc(p.items)}</span><b>${esc(p.name)}</b><small>${esc(sub(p.id).slice(0, 3).join(", ") || "Nothing inside yet")}${sub(p.id).length > 3 ? ", more" : ""}</small></a>`;
  box.innerHTML = `<div class="findhead"><h1>Places</h1><span class="muted sm">${rooms.length} ${rooms.length === 1 ? "room" : "rooms"}${loose.length ? `, ${loose.length} not in a room` : ""}</span></div>
    <p class="muted sm" style="margin-bottom:12px">Rooms, then the cabinets, drawers and bins inside them. Open one to see everything stored there.</p>
    <div class="tiles">${rooms.map(tile).join("")}<button class="ctile add" type="button" id="newRoom"><span class="plus">+</span><b>New room</b><small>Keep track of another room</small></button></div>
    ${loose.length ? `<h2>Not in a room <small>${loose.length}</small></h2><p class="muted sm" style="margin:-4px 0 10px">Move each into the room it belongs to, so its label and lists say where it is.</p>
      <div class="list">${loose.map(p => `<div class="row"><div class="body"><div class="name"><a class="nm" href="#loc/${p.id}">${esc(p.name)}</a></div><div class="desc">${esc(p.items)} stock ${p.items === 1 ? "line" : "lines"}</div></div><button class="btn sm" type="button" data-mv="${p.id}" data-n="${esc(p.name)}">Move into a room</button></div>`).join("")}</div>` : ""}
    ${!all.length ? `<div class="list"><div class="empty-state">No places yet. Add a room, or scan a bin label.</div></div>` : ""}`;
  $("#newRoom").onclick = newRoomSheet;
  box.querySelectorAll("[data-mv]").forEach(b => b.onclick = () => moveToRoomSheet(+b.dataset.mv, b.dataset.n, loadPlaces));
}

/* ---------- scanning ---------- */
function card(cls, html, thumb) {
  const d = document.createElement("div"); d.className = "fc " + cls;
  d.innerHTML = (thumb ? img(thumb) : "") + `<div class="body">${html}</div>`;
  $("#feed").prepend(d); navigator.vibrate?.(cls ? [70, 50, 70] : 50);
}
function haveHtml(r) {
  const oth = r.others || [];
  if (!oth.length) return "";
  return `<div class="have"><b>You already have this part</b>${oth.map(o => `<div class="hv">${tag(o.path, o.unplaced)}<span class="mono">${esc(o.qty)} there</span>${o.path === r.path ? '<span class="sm muted">same bin</span>' : `<button class="btn sm primary" type="button" data-moveto="${esc(o.path)}">Put this bag there</button>`}</div>`).join("")}</div>`;
}
function showResult(kind, title, r, extra = "") {
  const box = $("#result"), cls = kind === "ok" ? "" : kind;
  box.className = "result " + cls; box.hidden = false;
  box.innerHTML = `<div class="bar">${kind === "ok" ? CHECK : kind === "dup" ? WARN : CROSS}<span>${esc(title)}</span><button class="x" type="button" aria-label="Dismiss" id="resX">&times;</button></div>
   <div class="inner">${r.part_id ? plink(r.part_id, img(r.thumbnail, r.name), "thumb-link") : ""}
    <div class="body">${r.part_id ? plink(r.part_id, esc(r.name || r.mpn), "nm") : `<span class="mono">${esc(r.mpn || "")}</span>`}
     ${r.description ? `<div class="sm muted">${esc(r.description)}</div>` : ""}
     ${r.stock_id ? `<div class="rline">${tag(r.path || "No location", r.path === "Unplaced")}</div><div class="rline"><span class="sm muted">Quantity</span>${qbtn(r.stock_id, r.name || r.mpn, r.qty).replace("data-qty", 'data-qty data-after="1"')}</div>` : ""}
     ${r.note ? `<div class="note">${esc(r.note)}</div>` : ""}${extra ? `<div class="sm">${extra}</div>` : ""}
     ${kind === "ok" ? haveHtml(r) : ""}
     ${r.part_id ? `<div class="acts">${plink(r.part_id, "Open item", "btn sm")}${r.stock_id ? '<button class="btn sm primary" type="button" id="resPrint">Print item label</button>' : ""}</div>` : ""}</div></div>`;
  $("#resX").onclick = () => { box.hidden = true; };
  const rp = $("#resPrint"); if (rp) rp.onclick = () => printSheet("stockitem", [r.stock_id], r.name || r.mpn);
  box.querySelectorAll("[data-moveto]").forEach(b => b.onclick = async () => {
    b.disabled = true;
    try { const w = await api(`/api/stock/${r.stock_id}/place`, { path: b.dataset.moveto, note: null }); toast("Moved to " + w.path); showResult("ok", "Moved in with the rest", { ...r, path: w.path, others: [] }); }
    catch (e) { toast(e.message); b.disabled = false; }
  });
  const f = $("#finder"); f.classList.remove("f-ok", "f-dup", "f-err"); f.classList.add("f-" + kind); setTimeout(() => f.classList.remove("f-" + kind), 1200);
  window.scrollTo({ top: 0, behavior: "smooth" });
}
async function sendBag(raw, note, extra = {}) {
  state.busy = true;
  const typed = extra.qty ?? (+$("#qty").value || null); $("#qty").value = "";  // the typed quantity is for this one bag only
  const again = { ...extra, qty: typed };
  const qtyNote = r => typed && r.qty != null ? (+r.qty === +typed ? `Quantity ${esc(typed)} is the one you typed: the label has none.` : `The label says ${esc(r.qty)}, so the ${esc(typed)} you typed was not used.`) : "";
  try {
    const r = await api("/api/scan", { raw, location_id: extra.loc ?? state.bin?.id ?? null, qty: typed, note: note || null, mouser_pn: extra.mouser_pn || null });
    if (r.kind === "need_pn") { state.busy = false; return mouserSheet(raw, note, { ...again, mouser_pn: r.entered ?? extra.mouser_pn }, r.message || (extra.mouser_pn ? "That number needs its prefix, like 647-RL81C221MDN1KX. Check it against the P/N on the label." : "")); }
    if (r.kind === "part") { location.hash = "#part/" + r.part_id; }
    else if (r.kind === "bin") {
      setBin({ id: r.id, path: r.path });
      const n = r.parts.length;
      card("", `<div>Bin set</div>${tag(r.path)}<div class="sm muted" style="margin:6px 0">${n ? `${n} ${n === 1 ? "part is" : "parts are"} stored here` : "Nothing stored here yet"}${r.children.length ? `, and ${r.children.length} places inside it` : ""}</div><a class="btn sm" href="#loc/${r.id}">See what is inside</a>`);
      toast("Bin set");
    }
    else if (r.status === "created") {
      showResult("ok", r.new_part ? "Added to inventory (new part)" : "Added to inventory", r, [r.message ? esc(r.message) : "", qtyNote(r)].filter(Boolean).join("<br>"));
      card("", `<div class="name">${esc(r.name)}</div><div class="sm muted">Added ${esc(r.qty)} to ${esc(r.path || "")}</div>`, r.thumbnail);
    } else if (r.status === "duplicate") {
      showResult("dup", "Already in inventory. Nothing added.", r);
      card("dup", `<div class="name">${esc(r.name || r.mpn)}</div><div class="sm">Already scanned in.</div>`, r.thumbnail);
    } else { showResult("err", "Not added", { mpn: r.mpn }, esc(r.message)); card("err", `<div class="name">${esc(r.mpn)}</div><div class="sm">${esc(r.message)}</div>`); }
  } catch (e) {
    const retry = e.net || e.status >= 500, msg = e.net ? "No connection. Nothing was added." : e.status >= 500 ? "The server had a problem. The bag may not have been added: try again, or look under Recently added on Home." : e.message;
    showResult("err", "Not added", { mpn: "" }, esc(msg) + `<div class="acts" style="margin-top:8px">${retry ? '<button class="btn sm primary" type="button" id="resRetry">Try again</button>' : ""}${/quantity/i.test(msg) ? '<button class="btn sm" type="button" id="resQty">Type the quantity</button>' : ""}</div>`);
    card("err", `<div class="sm">${esc(msg)}</div>`);
    const rt = $("#resRetry"); if (rt) rt.onclick = () => { $("#result").hidden = true; sendBag(raw, note, again); };
    const rq = $("#resQty"); if (rq) rq.onclick = () => { $("#qty").scrollIntoView({ block: "center" }); $("#qty").focus(); };
    extra.onFail?.();  // a note that was typed in a sheet comes back
  }
  state.busy = false;
}
function mouserSheet(raw, note, extra = {}, msg = "") {
  openSheet(`<h3>Mouser part number</h3>${msg ? `<p class="note">${esc(msg)}</p>` : ""}
    <p class="muted sm">Mouser's square code does not include the part number. Type the one printed after <b>P/N:</b> on the label, for example <span class="mono">647-RL81C221MDN1KX</span>. In a photo, include the long P/N barcode and it is read for you.</p>
    <input class="field mono" name="pn" aria-label="Mouser part number" placeholder="647-RL81C221MDN1KX" value="${esc(extra.mouser_pn || "")}" required autocomplete="off" autocapitalize="characters" autofocus>
    <button class="btn primary" type="submit">Add to inventory</button>`,
    f => sendBag(raw, note, { ...extra, mouser_pn: f.get("pn").trim() }));
}
function handleCode(text, extra = {}) {
  const now = Date.now();
  if (state.busy || state.paused) return;
  state.last = text; state.lastT = now;
  $("#finder").classList.add("hit"); setTimeout(() => $("#finder").classList.remove("hit"), 400);
  const isBag = /^\[\)>|\x1d|\u241d/.test(text);
  if (!isBag || state.bin) return sendBag(text, null, extra);
  noBinSheet(text, extra);
}
// bag without a bin: ask where it is going so it can be found later. If saving fails, the sheet comes back with the note still typed.
function noBinSheet(text, extra = {}, prefill = "") {
  const mpn = (text.match(/33T/) ? (text.match(/30P([^\x1d␝]+)/) || [])[1] : (text.match(/1P([^\x1d␝]+)/) || [])[1]) || "this bag";  // NXP bags: 1P is an order code, 30P the part
  openSheet(`<h3>Where is it going?</h3>
    <p class="muted sm"><span class="mono">${esc(mpn)}</span> has no bin. Write where you put it and you can search for these words later.</p>
    <div id="haveSlot"></div>
    <textarea class="field" name="note" aria-label="Where is it" placeholder="Blue box under the desk, left side" required autofocus>${esc(prefill)}</textarea>
    <button class="btn primary" type="submit">Save with note</button>
    <button class="btn" type="button" id="setbin">Set a bin instead</button>`,
    f => { const note = f.get("note").trim(); return sendBag(text, note, { ...extra, onFail: () => noBinSheet(text, extra, note) }); });
  $("#setbin").onclick = () => { $("#sheet").close(); setTimeout(binSheet, 60); };
  api("/api/check", { raw: text, mouser_pn: extra.mouser_pn || null }).then(c => {
    const slot = $("#haveSlot"); if (!slot || !(c.others || []).length) return;
    slot.innerHTML = `<div class="have"><b>You already have ${esc(c.name || "this part")}</b>${c.others.map(o => `<div class="hv">${tag(o.path, o.unplaced)}<span class="mono">${esc(o.qty)} there</span><button class="btn sm primary" type="button" data-usebin="${esc(o.path)}">Put this bag there</button></div>`).join("")}</div>`;
    slot.querySelectorAll("[data-usebin]").forEach(bt => bt.onclick = async () => {
      try {  // this bag only: the working bin stays as it was
        const b = await api("/api/bin", { path: bt.dataset.usebin }); $("#sheet").close();
        toast("This bag goes there. Your working bin is still " + (state.bin ? state.bin.path : "not set") + ".");
        sendBag(text, null, { ...extra, loc: b.id });
      } catch (e) { toast(e.message); }
    });
  }).catch(() => {});
}
// A Mouser square code has no part number: it is in the long "P/N:" barcode on the same label.
const isMouserCode = s => /(\x1d|<GS>|\u241d)14K\d/.test(s) && !/(\x1d|<GS>|\u241d)1P/.test(s);
async function readImage(src, w, h, draw, deep = false) {
  await zxReady();
  const c = document.createElement("canvas"); c.width = w; c.height = h; const x = c.getContext("2d", { willReadFrequently: true });
  draw(x); const data = x.getImageData(0, 0, w, h);
  let rs = await ZXingWASM.readBarcodes(data, { formats: ["DataMatrix", "QRCode"], tryHarder: true, maxNumberOfSymbols: 3 });
  // a photo is worth a few more attempts: glare and shadows change what counts as black
  for (const binarizer of deep && !rs.length ? ["GlobalHistogram", "FixedThreshold"] : []) {
    rs = await ZXingWASM.readBarcodes(data, { formats: ["DataMatrix", "QRCode"], tryHarder: true, tryInvert: true, maxNumberOfSymbols: 3, binarizer });
    if (rs.length) break;
  }
  const main = rs.find(r => r.format === "DataMatrix") || rs[0];
  if (!main) return null;
  const out = { text: main.text };
  if (isMouserCode(main.text)) {
    out.needsPn = true;
    const lin = await ZXingWASM.readBarcodes(data, { formats: ["Code128"], tryHarder: true, maxNumberOfSymbols: 16 });
    const mid = p => ({ x: (p.topLeft.x + p.bottomRight.x) / 2, y: (p.topLeft.y + p.bottomRight.y) / 2 }), me = mid(main.position);
    // other bags in the photo have P/N barcodes too, so take the one closest to this label's square code
    const best = lin.filter(r => /^\d{2,4}-\S+$/.test(r.text))
      .map(r => ({ r, d: Math.hypot(mid(r.position).x - me.x, mid(r.position).y - me.y) })).sort((a, b) => a.d - b.d)[0];
    if (best) out.mouser_pn = best.r.text;
  }
  return out;
}
async function startCam() {
  if (state.cam) return;
  const off = $("#camOff"), v = $("#v");
  try {
    const s = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment", width: { ideal: 3840 }, height: { ideal: 2160 } } });
    state.cam = s; v.srcObject = s; await v.play(); off.hidden = true;
  } catch (e) { off.hidden = false; off.textContent = "Camera unavailable (" + e.message + "). Use the photo button."; $("#st").hidden = true; return; }
  let frames = 0;
  (async function loop() {
    if (!state.cam) return;
    if (!state.paused && !state.busy && v.videoWidth) {
      try {
        const t = await readImage(v, v.videoWidth, v.videoHeight, x => x.drawImage(v, 0, 0));
        frames++; $("#st").textContent = `${v.videoWidth}x${v.videoHeight} - frame ${frames}`;
        if (t && t.needsPn && !t.mouser_pn) {
          $("#st").textContent = "Mouser label: show the long P/N barcode too";
        } else if (t) {
          // same code still in view: wait until it has been out of frame ~2.5s before reacting again
          const seen = Date.now(), same = t.text === state.last && seen - state.lastSeen < 2500;
          state.lastSeen = seen;
          if (!same) handleCode(t.text, { mouser_pn: t.mouser_pn });
        }
      } catch { /* keep trying */ }
    }
    setTimeout(loop, 160);
  })();
}
function stopCam() { state.cam?.getTracks().forEach(t => t.stop()); state.cam = null; }
$("#photoBtn").onclick = () => $("#photo").click();
$("#photo").onchange = async e => {
  const f = e.target.files[0]; if (!f) return;
  try {
    const bm = await createImageBitmap(f), k = Math.min(1, 3000 / Math.max(bm.width, bm.height)), w = Math.round(bm.width * k), h = Math.round(bm.height * k);
    const t = await readImage(bm, w, h, x => x.drawImage(bm, 0, 0, w, h), true);
    state.last = "";
    if (t) handleCode(t.text, { mouser_pn: t.mouser_pn }); else {
      ocrFlow(f, true);  // no square code in the photo: read the printed text instead
    }
  } catch (x) { card("err", `<div class="sm">${esc(x.message)}</div>`); }
  e.target.value = "";
};

/* ---------- labels with no readable square code: read the text, search DigiKey ---------- */
const OCR_DIR = new URL("/static/vendor/tess", location.href).href;
// [angle, enlarge, contrast]: small print on a label photo reads best enlarged and thresholded; glossy bags are rarely held square
const OCR_PASSES = [[0, 2, "thresh"], [0, 1, "none"], [-12, 1, "norm"], [12, 1, "norm"], [0, 2, "norm"], [-6, 1, "none"], [6, 1, "none"]];
let ocrWorker = null;
async function ocrLoad() {
  if (ocrWorker) return ocrWorker;
  if (!window.Tesseract) await new Promise((ok, no) => { const sc = document.createElement("script"); sc.src = OCR_DIR + "/tesseract.min.js"; sc.onload = ok; sc.onerror = () => no(new Error("Could not load the text reader")); document.head.appendChild(sc); });
  const w = await Tesseract.createWorker("eng", 1, { workerPath: OCR_DIR + "/worker.min.js", corePath: OCR_DIR + "/tesseract-core-simd-lstm.wasm.js", langPath: OCR_DIR, gzip: true });
  await w.setParameters({ tessedit_pageseg_mode: "11", preserve_interword_spaces: "1" });  // 11: scattered text, which is what a label is
  return (ocrWorker = w);
}
function rotated(bm, deg, enlarge = 1, prep = "none") {
  const k = Math.min(enlarge, 4000 / Math.max(bm.width, bm.height)), w = bm.width * k, h = bm.height * k, r = deg * Math.PI / 180;
  const W = Math.round(Math.abs(w * Math.cos(r)) + Math.abs(h * Math.sin(r))), H = Math.round(Math.abs(w * Math.sin(r)) + Math.abs(h * Math.cos(r)));
  const c = document.createElement("canvas"); c.width = W; c.height = H; const x = c.getContext("2d", { willReadFrequently: true });
  x.fillStyle = "#fff"; x.fillRect(0, 0, W, H); x.translate(W / 2, H / 2); x.rotate(r); x.drawImage(bm, -w / 2, -h / 2, w, h); x.setTransform(1, 0, 0, 1, 0, 0);
  if (prep !== "none") {  // stretch the contrast (ignoring the extreme 2%), and for "thresh" make it pure black and white
    const d = x.getImageData(0, 0, W, H), a = d.data, g = new Uint8Array(W * H), hist = new Uint32Array(256);
    for (let i = 0, j = 0; i < a.length; i += 4, j++) { g[j] = (a[i] * 299 + a[i + 1] * 587 + a[i + 2] * 114) / 1000; hist[g[j]]++; }
    let s2 = 0, lo = 0, hi = 255; while (lo < 255 && (s2 += hist[lo]) < g.length * 0.02) lo++; s2 = 0; while (hi > 0 && (s2 += hist[hi]) < g.length * 0.02) hi--;
    for (let i = 0, j = 0; i < a.length; i += 4, j++) {
      let v = Math.max(0, Math.min(255, (g[j] - lo) * 255 / Math.max(1, hi - lo)));
      if (prep === "thresh") v = v > 120 ? 255 : 0;
      a[i] = a[i + 1] = a[i + 2] = v;
    }
    x.putImageData(d, 0, 0);
  }
  return c;
}
async function ocrFlow(file, noCode = false) {
  let stop = false;
  openSheet(`<h3>Reading the label</h3>${noCode ? '<p class="sm"><b>No square code found in that photo.</b> It may be blurred or cut off. Retake it, or let the app read the printed text.</p>' : ""}<p class="muted sm" id="ocrMsg">Loading the text reader (first time only)...</p><div class="bar"><i id="ocrBar"></i></div>
    <button class="btn" type="button" id="ocrSkip">Skip: type the part number</button>`, null, () => { stop = true; });
  $("#ocrSkip").onclick = () => { stop = true; $("#sheet").close(); setTimeout(() => damagedSheet(), 60); };
  const step = (msg, f) => { const m = $("#ocrMsg"); if (m) { m.textContent = msg; $("#ocrBar").style.width = Math.round(f * 100) + "%"; } };
  const parts = [];
  try {
    const w = await ocrLoad(), bm = await createImageBitmap(file);
    for (let i = 0; i < OCR_PASSES.length && !stop; i++) {
      step(`Reading the label, pass ${i + 1} of up to ${OCR_PASSES.length}...`, i / (OCR_PASSES.length + 1));
      const [deg, big, prep] = OCR_PASSES[i];
      parts.push((await w.recognize(rotated(bm, deg, big, prep))).data.text);
      if (/\b[A-Z0-9][A-Z0-9._\/+%()-]{2,}-ND\b/i.test(parts[parts.length - 1])) break;  // a clean DigiKey number: no need to keep reading
    }
    if (stop) return;
    step("Searching DigiKey...", OCR_PASSES.length / (OCR_PASSES.length + 1));
    const text = parts.join("\n"), info = await api("/api/ocr", { text });
    if (stop) return;
    $("#sheet").close(); await new Promise(r => setTimeout(r, 40));  // let the close event pass before the next sheet opens
    ocrSheet(info, text);
  } catch (e) { if (!stop) { $("#sheet").close(); toast(e.message); } }
}
function ocrPicks(info) {
  if (!info.results.length) return `<div class="empty-state">${info.digikey ? "Nothing at DigiKey matched. Check the search text above and search again." : "DigiKey is not set up on this server."}</div>`;
  return info.results.map((r, i) => `<label class="pick"><input type="radio" name="pick" value="${esc(r.dk_pn || r.mpn)}" ${i === 0 ? "checked" : ""}>
    ${r.photo.startsWith("https://") ? `<img src="${esc(r.photo)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : `<span class="ph"></span>`}
    <span><b class="mono">${esc(r.mpn)}</b><small>${esc(r.manufacturer)}${r.score < 0.95 ? ", close match only" : ""}</small><small>${esc(r.description)}</small></span></label>`).join("");
}
function ocrSheet(info, text) {
  openSheet(`<h3>Which part is this?</h3>
    <p class="muted sm">This is what the photo seems to say. Check the part before you add it; text on a bag is easy to misread.</p>
    <div class="photo-pick"><input class="field mono" id="ocrQ" aria-label="Part number to search" value="${esc(info.results[0]?.mpn || info.queries[0] || "")}" placeholder="Part number" autocapitalize="characters" autocomplete="off" spellcheck="false" style="flex:1"><button class="btn sm" type="button" id="ocrGo">Search DigiKey</button></div>
    <div class="picks" id="ocrList">${ocrPicks(info)}</div>
    <label>Quantity<input class="field" name="qty" type="number" inputmode="numeric" min="1" required value="${esc(info.qty || "")}" placeholder="1"></label>
    <div class="grid2"><label>Lot code (optional)<input class="field" name="lot" value="${esc(info.lot || "")}" autocomplete="off"></label><label>Date code (optional)<input class="field" name="dc" value="${esc(info.date_code || "")}" autocomplete="off"></label></div>
    ${state.bin ? `<div>${tag(state.bin.path)}</div>` : `<label>Where is it?<textarea class="field" name="note" required placeholder="Blue box under the desk, left side"></textarea></label>`}
    <details><summary class="sm muted">What I read</summary><pre class="mono sm" style="white-space:pre-wrap;margin-top:6px">${esc(text.replace(/\n\s*\n+/g, "\n").trim().slice(0, 1500))}</pre></details>
    <button class="btn primary" type="submit">Add this part</button>
    <button class="btn quiet" type="button" id="ocrType">Type a DigiKey part number instead</button>`,
    async f => {
      const pick = f.get("pick");
      if (!pick) { toast("Pick the matching part, or search again"); return setTimeout(() => ocrSheet(info, text), 60); }
      const body = { name: pick, qty: +f.get("qty"), location_id: state.bin?.id ?? null, note: (f.get("note") || "").trim() || null, lot_code: (f.get("lot") || "").trim(), date_code: (f.get("dc") || "").trim() };
      try { finishManual(await api("/api/part/new", body)); } catch (e) { toast(e.message); }
    });
  const go = async () => {
    const q = $("#ocrQ").value.trim(); if (!q) return;
    $("#ocrList").innerHTML = `<div class="sk" style="height:56px"></div>`;
    try { $("#ocrList").innerHTML = ocrPicks(await api("/api/ocr", { text, term: q })); } catch (e) { $("#ocrList").innerHTML = ""; toast(e.message); }
  };
  $("#ocrGo").onclick = go;
  $("#ocrQ").onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); go(); } };  // Enter searches; it must not add a part
  $("#ocrType").onclick = () => { $("#sheet").close(); setTimeout(() => damagedSheet(info.queries[0] || ""), 60); };
}
$("#ocrBtn").onclick = () => $("#ocrPhoto").click();
$("#ocrPhoto").onchange = e => { const f = e.target.files[0]; e.target.value = ""; if (f) ocrFlow(f); };

/* ---------- home ---------- */
function stockRow(s, extra = "") {
  return `<div class="row" data-peek="${s.part_id}">${plink(s.part_id, img(s.thumbnail, s.name), "thumb-link")}<div class="body"><div class="name">${plink(s.part_id, esc(s.name), "nm")}</div>
    ${s.description ? `<div class="desc">${esc(s.description)}</div>` : ""}
    <div class="meta">${tag(s.path, s.unplaced)}</div>${s.note ? `<div class="note">${esc(s.note)}</div>` : ""}</div>
    <div class="qty">${qbtn(s.stock_id, s.name, s.qty)}${extra}</div></div>`;
}
async function loadHome() {
  $("#homeBody").innerHTML = `<h2>Loading</h2><div class="list">${'<div class="row"><div class="thumb empty sk"></div><div class="body"><div class="sk" style="width:60%"></div><div class="sk" style="width:85%;margin-top:8px"></div></div></div>'.repeat(3)}</div>`;
  try {
    const h = await api("/api/home");
    $("#stats").innerHTML = `<div><b>${h.counts.parts}</b><span>parts</span></div><div><b>${h.counts.stock}</b><span>stock lines</span></div><div><b>${h.counts.bins}</b><span>bins</span></div>` + (h.unsorted ? `<a href="#find" style="color:inherit;text-decoration:none"><b>${h.unsorted}</b><span>to sort</span></a>` : "");
    let out = "";
    out += `<h2>Needs a home <small>${h.unplaced.length ? h.unplaced.length + " waiting" : ""}</small></h2>`;
    out += h.unplaced.length
      ? `<div class="list">${h.unplaced.map(s => `<div data-s="${s.stock_id}" data-n="${esc(s.name)}" data-note="${esc(s.note)}">${stockRow(s, '')}<div style="padding:0 16px 14px"><button class="btn sm" data-place>Put in a bin</button></div></div>`).join("")}</div>`
      : `<div class="list"><div class="empty-state">Everything has a bin. Scan a bag without a bin and write a note, and it shows up here.</div></div>`;
    out += `<h2>Recently added</h2>`;
    out += h.recent.length ? `<div class="list stagger">${h.recent.map((s, i) => `<div style="--i:${i}">${stockRow(s, `<small>${esc(s.date)}</small>`)}</div>`).join("")}</div>`
      : `<div class="list"><div class="empty-state">Nothing scanned yet. Set a bin and scan your first bag.</div></div>`;
    $("#homeBody").innerHTML = out;
    $("#homeBody").querySelectorAll("[data-place]").forEach(b => b.onclick = () => { const d = b.closest("[data-s]"); placeSheet(+d.dataset.s, d.dataset.n, d.dataset.note); });
  } catch (e) { showFail($("#homeBody"), e, loadHome, "Could not load"); }
}
function placeSheet(id, name, note) {
  openSheet(`<h3>Where is <span class="mono">${esc(name)}</span> now?</h3>
   <label>Bin path<input class="field mono" name="path" placeholder="Cabinet A / Drawer 3 / Bin 2" autocomplete="off"></label>
   <label>Note, if there is no bin<textarea class="field" name="note" placeholder="Blue box under the desk">${esc(note || "")}</textarea></label>
   <button class="btn primary" type="submit">Save</button>`,
    async f => {
      const path = (f.get("path") || "").trim(), n = (f.get("note") || "").trim();
      try { await api(`/api/stock/${id}/place`, { path: path || null, note: path && n === (note || "") ? null : n }); toast("Saved"); state.view === "find" ? runFind() : loadHome(); }
      catch (e) { toast(e.message); }
    });
}

/* ---------- find ---------- */
let ft;
/* ---------- find: browse when the box is empty, search when it is not ---------- */
const rootOf = id => { let c = state.cats.find(x => x.id === id); while (c && c.parent) c = state.cats.find(x => x.id === c.parent); return c; };
const hl = (text, q) => {  // highlight what was searched for, in what is shown
  const t = esc(text ?? ""), words = q.split(/\s+/).filter(w => w.length > 1 && !/^(amp|lt|gt|quot|39)$/i.test(w)).map(w => esc(w).replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  return words.length ? t.replace(new RegExp("(" + words.join("|") + ")", "gi"), "<mark>$1</mark>") : t;
};
let found = { rows: [], more: false, q: "", cat: 0, stock: false, sort: "rel" }, findSeq = 0;
const SKEL_ROWS = n => `<div class="list">${'<div class="row"><div class="thumb empty sk"></div><div class="body"><div class="sk" style="width:55%"></div><div class="sk" style="width:80%;margin-top:8px"></div></div></div>'.repeat(n)}</div>`;
function foundRow(r, q) {
  const lines = r.where, note = lines.find(w => w.note);
  return `<a class="row frow" href="#part/${r.id}" data-peek="${r.id}">${img(r.thumbnail, r.name)}<div class="body"><div class="name">${hl(r.name, q)}</div>
    ${r.description ? `<div class="desc">${hl(r.description, q)}</div>` : ""}
    <div class="meta">${lines.slice(0, 2).map(w => tag(w.path, w.unplaced)).join("")}${lines.length > 2 ? `<span class="more">+${lines.length - 2} more</span>` : ""}${lines.length ? "" : '<span class="tag none">no stock</span>'}</div>
    ${note ? `<div class="note">${hl(note.note, q)}</div>` : ""}</div><div class="qty">${esc(r.total)}<small>in stock</small></div></a>`;
}
function renderFound(box) {
  const f = found, byCat = new Map();
  f.rows.forEach(r => { const k = r.category_id || 0; byCat.set(k, { name: r.category || "No category", n: (byCat.get(k)?.n || 0) + 1 }); });
  let rows = f.rows.filter(r => (!f.cat || (r.category_id || 0) === f.cat) && (!f.stock || r.total > 0));
  if (f.sort === "name") rows = rows.slice().sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
  if (f.sort === "stock") rows = rows.slice().sort((a, b) => b.total - a.total);
  const none = f.rows.length
    ? `<div class="list"><div class="empty-state">No results with these filters.<div style="margin-top:12px"><button class="btn sm" type="button" id="fReset">Clear filters</button></div></div></div>`
    : `<div class="list"><div class="empty-state">Nothing matches "${esc(f.q)}". Try fewer words, or part of the part number.<div style="margin-top:12px;display:flex;gap:8px;justify-content:center;flex-wrap:wrap"><button class="btn sm" type="button" id="clrQ">Clear search</button><button class="btn quiet sm" type="button" id="addFromFind">Not in the list? Add "${esc(f.q)}"</button></div></div></div>`;
  box.innerHTML = `<div class="resbar"><div><b>${rows.length}</b> ${rows.length === 1 ? "result" : "results"} <span class="muted">for "${esc(f.q)}"</span></div>
    ${f.rows.length ? `<div class="resctl"><label class="tog"><input type="checkbox" id="fStock" ${f.stock ? "checked" : ""}><span>In stock</span></label>
    <select id="fSort" class="field sm" aria-label="Sort results"><option value="rel">Best match</option><option value="name" ${f.sort === "name" ? "selected" : ""}>Name</option><option value="stock" ${f.sort === "stock" ? "selected" : ""}>Most stock</option></select></div>` : ""}</div>
    ${byCat.size > 1 ? `<div class="chips tight"><button type="button" class="chip ${f.cat ? "" : "on"}" data-fc="0">All <small>${f.rows.length}</small></button>${[...byCat].map(([id, c]) => `<button type="button" class="chip ${f.cat === id ? "on" : ""}" data-fc="${id}">${esc(c.name)} <small>${c.n}</small></button>`).join("")}</div>` : ""}
    ${rows.length ? `<div class="list">${rows.map(r => foundRow(r, f.q)).join("")}</div>` : none}
    ${f.more ? `<p class="muted sm capnote">Showing the first ${f.limit || f.rows.length} matches. There are more: add a word or part of the part number to narrow it down.</p>` : ""}`;
  box.querySelectorAll("[data-fc]").forEach(b => b.onclick = () => { found.cat = +b.dataset.fc; renderFound(box); });
  const st = $("#fStock"); if (st) st.onchange = () => { found.stock = st.checked; renderFound(box); };
  const so = $("#fSort"); if (so) so.onchange = () => { found.sort = so.value; renderFound(box); };
  const rs = $("#fReset"); if (rs) rs.onclick = () => { found.cat = 0; found.stock = false; renderFound(box); };
  const af = $("#addFromFind"); if (af) af.onclick = () => handSheet(f.q);
  const cq = $("#clrQ"); if (cq) cq.onclick = () => { $("#q").value = ""; runFind(); $("#q").focus(); };
}
async function renderBrowse(box) {
  const seq = ++findSeq;
  box.innerHTML = `<div class="tiles">${'<div class="ctile"><div class="sk" style="width:45%;height:34px"></div><div class="sk" style="width:70%;margin-top:14px"></div></div>'.repeat(4)}</div>`;
  let rows = [], total = 0;
  try { if (!state.cats.length) await loadCats(); const r = await api("/api/browse?sort=newest"); rows = r.parts; total = r.total; } catch (e) { if (!state.cats.length) { showFail(box, e, () => renderBrowse(box)); return; } }
  if (seq !== findSeq || $("#q").value.trim()) return;  // the box changed while this loaded
  const kids = treeKids(), roots = kids.get(0) || [];
  $("#findSub").textContent = roots.length ? `${total || state.cats.reduce((n, c) => n + (c.parent ? 0 : c.count), 0)} parts in ${roots.length} ${roots.length === 1 ? "category" : "categories"}` : "";
  const sec = c => {
    const subs = kids.get(c.id) || [];
    return `<section class="idxsec" data-n="${esc((c.name + " " + subs.map(k => k.name).join(" ")).toLowerCase())}"><h3><a href="#cat/${c.id}">${esc(c.name)}</a><small>${esc(c.count)} ${c.count === 1 ? "part" : "parts"}</small></h3>
      ${subs.length ? `<div class="idxcols">${subs.map(k => `<a href="#cat/${k.id}" data-n="${esc(k.name.toLowerCase())}"><span>${esc(k.name)}</span><small>${esc(k.count)}</small></a>`).join("")}</div>` : ""}</section>`;
  };
  box.innerHTML = organiseBanner() + (roots.length
    ? `<div class="idxhead"><h2 style="margin:12px 0 0">Product index <small>${roots.length}</small></h2><input id="idxQ" class="field sm" type="search" placeholder="Filter categories" autocomplete="off" aria-label="Filter categories"></div>
       <div id="idx">${roots.map(sec).join("")}</div><div class="empty-state" id="idxNone" hidden>No category matches.</div>`
      + (rows.length ? `<h2>Recently added</h2><div class="list">${rows.slice(0, 6).map(p => `<a class="row catrow" href="#part/${p.id}" data-peek="${p.id}">${img(p.thumbnail, p.name)}<div class="body"><div class="name">${esc(p.name)}</div><div class="desc">${esc(p.description || "")}</div></div><div class="qty">${esc(p.total)}<small>in stock</small></div></a>`).join("")}</div>` : "")
    : `<div class="list"><div class="empty-state">Nothing to browse yet. Scan a bag and its category appears here.</div></div>`);
  const iq = $("#idxQ"); if (iq) iq.oninput = () => {  // narrow the index as you type; a matching heading keeps all its sub-categories
    const q = iq.value.trim().toLowerCase(); let shown = 0;
    box.querySelectorAll(".idxsec").forEach(sc => {
      const head = sc.querySelector("h3 a").textContent.toLowerCase().includes(q); let any = head || !q;
      sc.querySelectorAll(".idxcols a").forEach(a => { const m = head || !q || a.dataset.n.includes(q); a.hidden = !m; any = any || m; });
      sc.hidden = !any; shown += any ? 1 : 0;
    });
    $("#idxNone").hidden = shown > 0;
  };
  wireOrganise(box);
}
async function runFind() {
  const q = $("#q").value.trim(), box = $("#res"), seq = ++findSeq;
  $("#qClear").hidden = !q;
  if (state.view === "find") {  // the search lives in the address, so Back and reload keep it
    const h = q ? "#find?q=" + encodeURIComponent(q) : "#find";
    if (location.hash !== h) { history.replaceState(null, "", h); state.key = "find:" + q; }
  }
  if (!q) return renderBrowse(box);
  $("#findSub").textContent = "";
  box.innerHTML = SKEL_ROWS(3);
  try {
    const r = await api("/api/find?meta=1&q=" + encodeURIComponent(q)), rows = Array.isArray(r) ? r : r.results || r.rows || [];
    if (seq !== findSeq) return;  // a newer search is under way
    found = { rows, more: Array.isArray(r) ? rows.length >= 20 : !!r.more, limit: r.limit || rows.length, q, cat: 0, stock: false, sort: "rel" }; renderFound(box);
  } catch (e) { if (seq === findSeq) showFail(box, e, runFind); }
}
$("#qClear").onclick = () => { $("#q").value = ""; runFind(); $("#q").focus(); };
$("#q").onkeydown = e => { if (e.key === "Escape" && $("#q").value) { $("#q").value = ""; runFind(); } };
$("#q").oninput = () => { clearTimeout(ft); ft = setTimeout(runFind, 250); };
$("#homeQ").onkeydown = e => { if (e.key === "Enter" && e.target.value.trim()) { $("#q").value = e.target.value.trim(); location.hash = "#find?q=" + encodeURIComponent($("#q").value); } };
/* the 3D chip on the home panel: loaded after first paint, only where WebGL exists; a drawing stands in until then */
let hero = null;
async function mountHero() {
  const c = $("#heroCanvas"); if (!c || hero) return;
  if (matchMedia("(prefers-reduced-motion: reduce)").matches || navigator.connection?.saveData) return;  // the 550 KB chip is for people who want it; the drawing stays
  let gl = false; try { gl = !!document.createElement("canvas").getContext("webgl2"); } catch { /* no WebGL */ }
  if (!gl) return;
  hero = "loading";
  try { const m = await import("/static/vendor/hero3d.js"); hero = m.mountChip(c); c.classList.add("on"); hero.setActive(state.view === "home"); } catch { hero = null; }
}
addEventListener("keydown", e => {  // "/" jumps to search, as the box says
  if (e.key !== "/" || e.metaKey || e.ctrlKey || /INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName) || $("#sheet").open) return;
  e.preventDefault(); if (state.view === "home") $("#homeQ").focus(); else { location.hash = "#find"; setTimeout(() => $("#q").focus(), 60); }
});
$("#homeHand").onclick = () => handSheet();
$("#pinBtn").onclick = async () => { const p = await askPin(); if (p) { setPin(p); toast("PIN saved"); } };

/* ---------- categories and browse ---------- */
async function loadCats() { state.cats = await api("/api/categories"); return state.cats; }
const catKids = id => state.cats.filter(c => (c.parent || null) === id && c.count > 0).sort((a, b) => a.name.localeCompare(b.name));
function crumbs(c) {
  const parts = c.path.split("/"), out = ['<a href="#find">All categories</a>']; let acc = [];
  parts.forEach((n, i) => {
    acc.push(n); const hit = state.cats.find(x => x.path === acc.join("/"));
    out.push(i === parts.length - 1 || !hit ? `<b>${esc(n)}</b>` : `<a href="#cat/${hit.id}">${esc(n)}</a>`);
  });
  return out.join('<span class="sep">/</span>');
}
function organiseBanner() {
  const u = state.cats.find(c => c.name === "Unsorted" && !c.parent);
  if (!u || !u.count) return "";
  return `<div class="banner"><p><b>${u.count} ${u.count === 1 ? "part is" : "parts are"} not sorted yet.</b><br><span class="muted">File them using DigiKey's categories, so you can browse and filter.</span></p><button class="btn primary sm" type="button" data-organise>Sort them</button></div>`;
}
function wireOrganise(root) { root.querySelectorAll("[data-organise]").forEach(b => b.onclick = organiseAll); }
async function organiseAll() {
  openSheet(`<h3>Sorting parts</h3><p class="muted sm" id="orgMsg">Looking each one up at DigiKey...</p>`, null, null, "Close");
  let moved = 0, misc = 0, skipped = 0;
  try {
    for (let i = 0; i < 12; i++) {
      const r = await api("/api/organise", { limit: 8 }); moved += r.moved; misc += r.misc || 0; skipped += r.skipped;
      const m = $("#orgMsg"); if (m) m.textContent = `Filed ${moved + misc}${r.remaining ? ", " + r.remaining + " to go..." : ""}`;
      if (!r.remaining) break;
    }
    const m = $("#orgMsg");
    if (m) m.textContent = `Done. ${moved} filed by DigiKey's categories` + (misc ? `, ${misc} with no supplier record put in Miscellaneous` : "") + "."
      + (skipped ? ` ${skipped} could not be matched at DigiKey and stay in Unsorted: open one and use Edit to pick a category.` : "");
  } catch (e) { const m = $("#orgMsg"); if (m) m.textContent = e.message; }
  await loadCats(); renderTrees(); if (state.view === "find") runFind(); else if (state.view === "cat") loadCat(state.catId);
}
const CHEVRON = '<svg viewBox="0 0 24 24"><path d="M9 5l7 7-7 7"/></svg>';
function treeKids() {
  const m = new Map();
  state.cats.filter(c => c.count > 0).forEach(c => { const k = c.parent || 0; if (!m.has(k)) m.set(k, []); m.get(k).push(c); });
  const rank = c => (c.parent ? 0 : c.name === "Unsorted" ? 2 : c.name === "Miscellaneous" ? 1 : 0);   // catch-all folders sit at the bottom
  for (const a of m.values()) a.sort((x, y) => rank(x) - rank(y) || x.name.localeCompare(y.name));
  return m;
}
function ancestorsOf(id) {
  const out = []; let c = state.cats.find(x => x.id === id);
  while (c && c.parent) { out.push(c.parent); c = state.cats.find(x => x.id === c.parent); }
  return out;
}
function treeHtml(activeId) {
  const kids = treeKids(), open = new Set([...state.open, ...(activeId ? ancestorsOf(activeId) : [])]);
  const row = (c, d) => {
    const sub = kids.get(c.id) || [], isOpen = sub.length && open.has(c.id);
    return `<div class="tn" style="--d:${d}"><button class="tg ${sub.length ? "" : "ghost"} ${isOpen ? "open" : ""}" type="button" data-tg="${c.id}" aria-label="${isOpen ? "Collapse" : "Expand"} ${esc(c.name)}" ${sub.length ? "" : "disabled tabindex=-1"}>${CHEVRON}</button><a class="tl ${c.id === activeId ? "on" : ""}" href="#cat/${c.id}" data-peekcat="${c.id}">${esc(c.name)}</a><span class="tc">${esc(c.count)}</span></div>`
      + (isOpen ? sub.map(k => row(k, d + 1)).join("") : "");
  };
  return (kids.get(0) || []).map(c => row(c, 0)).join("");
}
function renderTrees() {
  const active = state.view === "cat" ? state.catId : null;
  $("#treeSide").innerHTML = `<div class="side-h">Categories</div>${treeHtml(active)}`;
  const box = $("#treeBox"); if (box) box.innerHTML = treeHtml(null);
}
document.addEventListener("click", e => {
  const g = e.target.closest("[data-tg]"); if (!g) return;
  const id = +g.dataset.tg; state.open.has(id) ? state.open.delete(id) : state.open.add(id);
  localStorage.treeOpen = JSON.stringify([...state.open]); renderTrees();
});
/* ---------- previews: hover on a computer, tap the picture on a phone ---------- */
const HOVER = matchMedia("(hover: hover) and (pointer: fine)").matches;
const peekCache = new Map();  // stock changes while the page is open, so a preview is reused for 30 s only
async function peekData(kind, id) {
  const k = kind + id, hit = peekCache.get(k);
  if (!hit || Date.now() - hit.t > 30000) peekCache.set(k, { t: Date.now(), p: api(`/api/peek/${kind}/${id}`) });
  try { return await peekCache.get(k).p; } catch (e) { peekCache.delete(k); throw e; }
}
function peekPartHtml(d) {
  return `<div class="peek">${d.image ? `<img class="peek-img" src="${esc(d.image)}" alt="">` : ""}
    <div><div class="name">${esc(d.name)}</div><div class="muted sm">${esc(d.description || "")}</div>${d.category ? `<div class="catline">${esc(d.category)}</div>` : ""}</div>
    ${d.specs.length ? `<div class="list" style="box-shadow:none"><table class="kv">${d.specs.map(s => `<tr><td>${esc(s.name)}</td><td>${esc(s.value)}</td></tr>`).join("")}</table></div>${d.more_specs ? `<div class="sm muted">and ${d.more_specs} more</div>` : ""}` : ""}
    <h4>${d.where.length ? `${esc(d.total)} in stock` : "Not in stock"}</h4>
    ${d.where.length ? `<div class="where">${d.where.map(w => `<div class="w2">${tag(w.path, w.unplaced)}<span class="mono">${esc(w.qty)}</span>${w.note ? `<div class="note" style="margin:0;width:100%">${esc(w.note)}</div>` : ""}</div>`).join("")}</div>` : ""}</div>`;
}
function peekCatHtml(d) {
  return `<div class="peek"><div><div class="name" style="font-family:var(--sans)">${esc(d.name)}</div><div class="muted sm">${esc(d.count)} ${d.count === 1 ? "part" : "parts"}</div></div>
    ${d.children.length ? `<div><h4>Sub-categories</h4><div class="chips" style="margin:6px 0 0">${d.children.map(k => `<a class="chip" href="#cat/${k.id}">${esc(k.name)} <small>${esc(k.count)}</small></a>`).join("")}</div></div>` : ""}
    ${d.parts.length ? `<div><h4>Parts</h4><div class="pgrid">${d.parts.map(p => `<a href="#part/${p.id}" title="${esc(p.name)}">${img(p.thumbnail, p.name)}<span>${esc(p.name)}</span></a>`).join("")}</div></div>` : ""}</div>`;
}
const pop = $("#pop"); let showT, hideT;
addEventListener("mousemove", e => { state.mx = e.clientX; state.my = e.clientY; }, { passive: true });
function placePop(rect, flyout) {
  const w = pop.offsetWidth, h = pop.offsetHeight, vw = innerWidth, vh = innerHeight;
  let x, y;
  if (flyout) {  // a category in the sidebar: open beside the sidebar, level with the row
    x = Math.max(rect.right, $("#treeSide").getBoundingClientRect().right) + 8; y = rect.top - 8;
  } else {       // a part row is wide, so follow the pointer like a tooltip
    x = (state.mx ?? rect.left) + 24; y = (state.my ?? rect.top) - 24;
    if (x + w > vw - 8) x = Math.max(8, (state.mx ?? rect.right) - w - 24);
  }
  pop.style.left = x + "px"; pop.style.top = Math.max(68, Math.min(y, vh - h - 90)) + "px";
}
async function showPop(el) {
  const part = el.dataset.peek, cat = el.dataset.peekcat;
  try {
    const d = part ? await peekData("part", part) : await peekData("category", cat);
    if (state.hoverEl !== el) return;
    pop.innerHTML = part ? peekPartHtml(d) : peekCatHtml(d); pop.hidden = false;
    placePop(el.getBoundingClientRect(), !part && !!el.closest("#treeSide"));
  } catch { /* a preview is a nicety */ }
}
function hidePop() { clearTimeout(showT); clearTimeout(hideT); hideT = setTimeout(() => { pop.hidden = true; state.hoverEl = null; }, 150); }
document.addEventListener("mouseover", e => {
  if (!HOVER) return;
  const el = e.target.closest("[data-peek],[data-peekcat]");
  if (e.target.closest("#pop")) { clearTimeout(hideT); return; }
  if (!el) return hidePop();
  if (el !== state.hoverEl) { clearTimeout(hideT); clearTimeout(showT); state.hoverEl = el; showT = setTimeout(() => showPop(el), 200); }
  else clearTimeout(hideT);
});
document.addEventListener("mouseout", e => { if (HOVER && !(e.relatedTarget && e.relatedTarget.closest && e.relatedTarget.closest("[data-peek],[data-peekcat],#pop"))) hidePop(); });
addEventListener("hashchange", () => { pop.hidden = true; state.hoverEl = null; });
addEventListener("scroll", () => { if (!pop.hidden) { pop.hidden = true; state.hoverEl = null; } }, { passive: true });
async function peekSheet(id) {
  try {
    const d = await peekData("part", id);
    openSheet(peekPartHtml(d) + `<a class="btn primary" href="#part/${id}" id="peekOpen">Open item</a>`, null, null, "Close");
    $("#peekOpen").onclick = () => $("#sheet").close();
  } catch (e) { toast(e.message); }
}
// touch screens have no hover: tapping a part's picture opens the same preview
document.addEventListener("click", e => {
  if (HOVER) return;
  const th = e.target.closest(".thumb"), row = th && th.closest("[data-peek]");
  if (row) { e.preventDefault(); e.stopPropagation(); peekSheet(+row.dataset.peek); }
}, true);

/* a category page the way DigiKey does it: filter columns with counts, a table with sortable spec columns, paging */
const nk = t => String(t).toLowerCase().split(/(\d+(?:\.\d+)?)/).filter(Boolean).map(x => /^\d/.test(x) ? parseFloat(x) : x);
function natCmp(a, b) {  // '4.7 uF' < '22 uF' < '100 uF'
  const x = nk(a), y = nk(b);
  for (let i = 0; i < Math.min(x.length, y.length); i++) {
    if (x[i] === y[i]) continue;
    if (typeof x[i] === typeof y[i]) return x[i] < y[i] ? -1 : 1;
    return typeof x[i] === "number" ? -1 : 1;
  }
  return x.length - y.length;
}
let catData = null;
async function loadCat(id) {
  const top = $("#catTop");
  try { if (!state.cats.length) await loadCats(); } catch (e) { showFail(top, e, () => loadCat(id)); $("#catRes").innerHTML = ""; return; }
  const c = state.cats.find(x => x.id === id);
  if (!c) { top.innerHTML = '<div class="card">That category no longer exists.</div>'; $("#catRes").innerHTML = ""; return; }
  Object.assign(state.cat, { page: 1, per: state.cat.per || 25, tsort: state.cat.tsort || null, fq: state.cat.fq || {}, stock: !!state.cat.stock });
  const kids = catKids(id);
  top.innerHTML = `<div class="crumbs" style="margin-top:6px">${crumbs(c)}</div>
    <div class="findhead"><h1 style="font-size:28px">${esc(c.name)}</h1><span class="muted sm" id="catCount"></span></div>
    ${kids.length ? `<div class="chips">${kids.map(k => `<a class="chip" href="#cat/${k.id}">${esc(k.name)} <small>${k.count}</small></a>`).join("")}</div>` : ""}
    <div class="controls cc"><input id="catQ" class="field" type="search" aria-label="Search within ${esc(c.name)}" placeholder="Search within ${esc(c.name)}" value="${esc(state.cat.q)}" autocomplete="off">
    <label class="tog"><input type="checkbox" id="catStock" ${state.cat.stock ? "checked" : ""}><span>In stock</span></label></div>`;
  let dt; $("#catQ").oninput = e => { clearTimeout(dt); dt = setTimeout(() => { state.cat.q = e.target.value.trim(); loadCatResults(); }, 250); };
  $("#catStock").onchange = e => { state.cat.stock = e.target.checked; state.cat.page = 1; loadCatResults(); };
  loadCatResults();
}
async function loadCatResults() {
  const box = $("#catRes"), c = state.cat;
  const qs = new URLSearchParams({ category: c.id, q: c.q, sort: "newest", wide: "1" }); if (c.stock) qs.set("in_stock", "1");  // counts in the filters follow the toggle Object.entries(c.f).forEach(([n, vs]) => vs.forEach(v => qs.append("f", n + "::" + v)));
  if (!box.firstChild) box.innerHTML = SKEL_ROWS(3);
  try {
    catData = await api("/api/browse?" + qs); c.page = 1;
    const cat = state.cats.find(x => x.id === c.id);
    box.innerHTML = (cat && cat.name === "Unsorted" ? organiseBanner() : "") + `<div id="fBox"></div><div id="tBox"></div>`;
    renderFilters(); renderTable(); wireOrganise(box);
  } catch (e) { showFail(box, e, loadCatResults); }
}
function renderFilters() {
  const r = catData, c = state.cat, box = $("#fBox"); if (!box) return;
  const open = state.fOpen ?? matchMedia("(min-width: 700px)").matches, nSel = Object.values(c.f).reduce((n, v) => n + v.length, 0);
  const pills = Object.entries(c.f).flatMap(([n, vs]) => vs.map(v => `<button class="pill" data-rm="${esc(n)}::${esc(v)}">${esc(n)}: ${esc(v)} <b>&times;</b></button>`)).join("");
  box.innerHTML = r.facets.length ? `<details class="fdet" ${open ? "open" : ""}><summary><b>Filters</b> <small>${r.facets.length}</small>${nSel ? `<span class="badge">${nSel} on</span>` : ""}</summary>
      <div class="fgrid">${r.facets.map((f, i) => `<div class="fcol"><div class="fh">${esc(f.name)}</div>
        ${f.values.length > 7 ? `<input class="field sm" type="search" data-fs="${i}" placeholder="Search filter" autocomplete="off">` : ""}
        <div class="fl">${f.values.map(v => `<label class="chk"><input type="checkbox" data-fn="${i}" value="${esc(v.value)}" ${v.selected ? "checked" : ""}><span>${esc(v.value)}</span><small>${v.count}</small></label>`).join("")}</div></div>`).join("")}</div></details>` : "";
  box.insertAdjacentHTML("beforeend", pills ? `<div class="pills">${pills}<button class="btn quiet sm" id="clrAll">Clear all</button></div>` : "");
  box.querySelector("details")?.addEventListener("toggle", e => { state.fOpen = e.target.open; });
  box.querySelectorAll("[data-fn]").forEach(cb => cb.onchange = () => {
    const f = r.facets[+cb.dataset.fn], vs = [...box.querySelectorAll(`[data-fn="${cb.dataset.fn}"]:checked`)].map(x => x.value);
    if (vs.length) c.f[f.name] = vs; else delete c.f[f.name]; loadCatResults();
  });
  box.querySelectorAll("[data-fs]").forEach(inp => inp.oninput = () => {  // search inside one filter, without redrawing the panel
    const q = inp.value.trim().toLowerCase();
    inp.nextElementSibling.querySelectorAll("label").forEach(l => { l.hidden = !!q && !l.firstElementChild.value.toLowerCase().includes(q); });
  });
  box.querySelectorAll("[data-rm]").forEach(b => b.onclick = () => { const [n, v] = b.dataset.rm.split("::"); c.f[n] = (c.f[n] || []).filter(x => x !== v); if (!c.f[n].length) delete c.f[n]; loadCatResults(); });
  const ca = $("#clrAll"); if (ca) ca.onclick = () => { c.f = {}; loadCatResults(); };
}
function catRows() {
  const c = state.cat; let rows = catData.parts.filter(p => !c.stock || p.total > 0);
  if (c.tsort) {
    const { k, dir } = c.tsort, val = p => k === "__name" ? p.name : k === "__stock" ? p.total : (p.cols[k] || "");
    const num = p => p.num && typeof p.num[k] === "number" ? p.num[k] : null;  // 10 kOhms is 10000: sort by the value, not the text
    rows = rows.slice().sort((a, b) => {
      const x = val(a), y = val(b); if (k === "__stock") return (x - y) * dir;
      if (!x && y) return 1; if (x && !y) return -1;  // empty cells always last
      const nx = num(a), ny = num(b); if (nx !== null && ny !== null) return (nx - ny) * dir;
      return natCmp(x, y) * dir;
    });
  }
  return rows;
}
function renderTable() {
  const r = catData, c = state.cat, box = $("#tBox"); if (!box) return;
  const rows = catRows(), per = c.per, pages = Math.max(1, Math.ceil(rows.length / per)); c.page = Math.min(c.page, pages);
  const from = rows.length ? (c.page - 1) * per + 1 : 0, to = Math.min(rows.length, c.page * per);
  $("#catCount") && ($("#catCount").textContent = `Results: ${rows.length}`);
  const th = (k, label, cls = "") => `<th class="${cls}" data-k="${esc(k)}" aria-sort="${c.tsort?.k === k ? (c.tsort.dir > 0 ? "ascending" : "descending") : "none"}"><button type="button">${esc(label)}<i>${c.tsort?.k === k ? (c.tsort.dir > 0 ? "▲" : "▼") : ""}</i></button></th>`;
  box.innerHTML = rows.length ? `<div class="tblbar"><span class="sm muted">Showing <b>${from}-${to}</b> of ${rows.length}</span>
      <span class="tblctl"><select id="perPage" class="field sm" aria-label="Rows per page">${[25, 50, 100].map(n => `<option ${n === per ? "selected" : ""}>${n}</option>`).join("")}</select>
      <button class="btn sm" type="button" id="csv">Download CSV</button></span></div>
    <div class="tblwrap"><table class="dtable"><thead><tr>${th("__name", "Part", "pcell")}${th("__stock", "In stock", "num")}${r.columns.map(n => th(n, n)).join("")}</tr></thead>
    <tbody>${rows.slice(from - 1, to).map(p => `<tr data-peek="${p.id}" data-id="${p.id}"><td class="pcell"><a class="pc" href="#part/${p.id}">${img(p.thumbnail, p.name)}<span><b>${esc(p.name)}</b><small>${esc(p.description || "")}</small></span></a></td>
      <td class="num">${esc(p.total)}</td>${r.columns.map(n => `<td>${esc(p.cols[n] || "")}</td>`).join("")}</tr>`).join("")}</tbody></table></div>
    <div class="pager"><button class="btn sm" type="button" id="pPrev" ${c.page <= 1 ? "disabled" : ""}>Previous</button><span class="sm muted">Page ${c.page} of ${pages}</span><button class="btn sm" type="button" id="pNext" ${c.page >= pages ? "disabled" : ""}>Next</button></div>`
    : `<div class="list"><div class="empty-state">No parts match.${Object.keys(c.f).length || c.stock ? " Remove a filter to see more." : ""}</div></div>`;
  box.querySelectorAll("th[data-k]").forEach(h => h.onclick = () => { const k = h.dataset.k; c.tsort = c.tsort?.k === k ? (c.tsort.dir > 0 ? { k, dir: -1 } : null) : { k, dir: 1 }; renderTable(); });
  box.querySelectorAll("tbody tr").forEach(t => t.onclick = e => { if (!e.target.closest("a")) location.hash = "#part/" + t.dataset.id; });
  const pp = $("#perPage"); if (pp) pp.onchange = () => { c.per = +pp.value; c.page = 1; renderTable(); };
  const pv = $("#pPrev"), nx = $("#pNext"); if (pv) pv.onclick = () => { c.page--; renderTable(); window.scrollTo(0, $("#tBox").offsetTop - 80); }; if (nx) nx.onclick = () => { c.page++; renderTable(); window.scrollTo(0, $("#tBox").offsetTop - 80); };
  const cv = $("#csv"); if (cv) cv.onclick = () => {  // the whole filtered table, not just this page
    const q = t => `"${String(t ?? "").replace(/"/g, '""')}"`, head = ["Part", "Description", "In stock", ...r.columns];
    const csv = [head.map(q).join(","), ...rows.map(p => [p.name, p.description, p.total, ...r.columns.map(n => p.cols[n] || "")].map(q).join(","))].join("\r\n");
    const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" })); a.download = (state.cats.find(x => x.id === c.id)?.name || "parts").replace(/[^\w-]+/g, "_") + ".csv"; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  };
}

/* ---------- item page ---------- */
async function loadPart(id) {
  const box = $("#partBody");
  box.innerHTML = `<button class="back" id="back"><svg viewBox="0 0 24 24"><path d="M15 5l-7 7 7 7"/></svg>Back</button><div class="card"><div class="sk" style="width:55%;height:22px"></div><div class="sk" style="width:80%;margin-top:12px"></div></div>`;
  box.querySelector(".back").onclick = goBack;
  try {
    const d = await api("/api/part/" + id);
    const dk = d.suppliers.map(s => `<tr><td>DigiKey ${esc(s.variant || "")}</td><td class="mono">${safeUrl(s.link) ? `<a href="${esc(s.link)}" target="_blank" rel="noopener noreferrer">${esc(s.sku)}</a>` : esc(s.sku)}</td></tr>`).join("");
    box.innerHTML = `<button class="back" id="back"><svg viewBox="0 0 24 24"><path d="M15 5l-7 7 7 7"/></svg>Back</button>
     <div class="hero">${d.image ? `<img src="${esc(d.image)}" alt="">` : ""}<div><h1>${esc(d.name)}</h1><p class="muted" style="margin-top:6px">${esc(d.description || "No description yet.")}</p></div></div>
     <div class="facts"><div><small>In stock</small><b>${esc(d.total)}</b></div><div><small>Last scanned</small><b>${esc(d.last_scanned || "never")}</b></div><div><small>Category</small><b>${d.category_id ? `<a href="#cat/${d.category_id}" style="color:inherit">${esc(d.category.split("/").pop())}</a>` : "none"}</b></div></div>
     <div class="actions2"><button class="btn primary" id="printPart">Print part label</button><button class="btn" id="photoPart">${d.image ? "Change photo" : "Add photo"}</button></div>
     <input id="photoFile" type="file" accept="image/*" capture="environment" hidden>
     <div class="linkrow"><button class="btn quiet sm" id="addOrder">Add to order list</button><button class="btn quiet sm" id="editPart">Edit name and description</button>${safeUrl(d.link) ? `<a class="btn quiet sm" href="${esc(d.link)}" target="_blank" rel="noopener noreferrer">Datasheet</a>` : ""}<a class="btn quiet sm" href="${esc(d.inventree_url)}" target="_blank" rel="noopener noreferrer">Open in InvenTree</a></div>
     ${d.template ? `<p class="sm muted" style="margin-top:10px">A configuration of <a href="#part/${d.template.id}">${esc(d.template.name)}</a></p>` : ""}
     ${d.variants.length ? `<h2>Configurations <small>${d.variants.length}</small></h2><div class="list">${d.variants.map(v => `<a class="line" href="#part/${v.id}" style="display:flex;justify-content:space-between;text-decoration:none;color:inherit"><b>${esc(v.name.slice(d.name.length).trim() || v.name)}</b><span class="muted">${esc(v.stock)} in stock</span></a>`).join("")}</div>` : ""}
     <h2>Where it is <small>${d.stock.length} ${d.stock.length === 1 ? "line" : "lines"}</small></h2>
     <div class="list">${d.stock.length ? d.stock.map(s => `<div class="line"><div class="top2">${tag(s.path, s.unplaced, s.unplaced ? 0 : s.location_id)}<span class="sm muted">quantity ${qbtn(s.stock_id, d.name, s.qty)}</span></div>
        ${s.note ? `<div class="note" style="margin:0">${esc(s.note)}</div>` : ""}
        ${s.details ? `<div class="sm muted">${esc(s.details)}</div>` : ""}<div class="sm muted">Added ${esc(s.date)}${s.batch ? ` &nbsp;<span class="mono">${esc(s.batch)}</span>` : ""}</div>
        <div class="rowacts"><button class="btn sm" data-place="${s.stock_id}" data-n="${esc(d.name)}" data-note="${esc(s.note)}">Move or edit note</button><button class="btn sm" data-printstock="${s.stock_id}">Print item label</button></div></div>`).join("") : '<div class="empty-state">No stock on hand.</div>'}</div>
     ${d.manufacturers.length || dk ? `<h2>Part details</h2><div class="list"><table class="kv">${d.manufacturers.map(m => `<tr><td>Manufacturer</td><td>${esc(m.name)}</td></tr><tr><td>Manufacturer part no.</td><td class="mono">${esc(m.mpn)}</td></tr>`).join("")}${dk}</table></div>` : ""}
     ${d.params.length ? `<h2>Specifications <small>${d.params.length}</small></h2><div class="list"><table class="kv">${d.params.map(x => `<tr><td>${esc(x.name)}</td><td>${esc(x.value)}</td></tr>`).join("")}</table></div>` : ""}`;
    box.querySelector(".back").onclick = goBack;
    $("#addOrder").onclick = () => orderSheet(id, d.name);
    $("#editPart").onclick = async () => {
      try { await loadCats(); } catch { /* the picker is optional */ }
      openSheet(`<h3>Edit item</h3>
      <label>Name<input class="field mono" name="name" value="${esc(d.name)}" required></label>
      <label>Description<textarea class="field" name="description">${esc(d.description || "")}</textarea></label>
      <label>Category<select class="field" name="category">${state.cats.slice().sort((a, b) => a.path.localeCompare(b.path)).map(c => `<option value="${c.id}" ${c.id === d.category_id ? "selected" : ""}>${esc(c.path.split("/").join(" / "))}</option>`).join("")}</select></label>
      <button class="btn primary" type="submit">Save</button>`,
        async f => { try { await api(`/api/part/${id}/edit`, { name: f.get("name"), description: f.get("description"), category: +f.get("category") || null }); toast("Saved"); loadPart(id); } catch (e) { toast(e.message); } });
    };
    box.querySelectorAll("[data-place]").forEach(b => b.onclick = () => placeSheet(+b.dataset.place, b.dataset.n, b.dataset.note));
    $("#printPart").onclick = () => printSheet("part", [id], d.name);
    $("#photoPart").onclick = () => $("#photoFile").click();
    $("#photoFile").onchange = async e => {
      const f = e.target.files[0]; if (!f) return;
      toast("Uploading photo..."); try { await uploadPhoto(id, f); toast("Photo saved"); loadPart(id); } catch (x) { toast(x.message); }
    };
    box.querySelectorAll("[data-printstock]").forEach(b => b.onclick = () => printSheet("stockitem", [+b.dataset.printstock], d.name));
  } catch (e) { showFail(box, e, () => loadPart(id), "Could not load this item"); box.insertAdjacentHTML("afterbegin", '<button class="back" id="back">Back</button>'); box.querySelector(".back").onclick = goBack; }
}
function goBack() {  // someone who arrived on this page from a QR code or a link has no in-app history: Back must not leave the app
  if (state.navs > 1) return history.back();
  location.hash = state.view === "loc" ? "#places" : state.view === "build" || state.view === "order" ? "#builds" : "#find";
}

/* ---------- a place: what is stored in a cabinet, drawer or bin ---------- */
async function loadLoc(id) {
  const box = $("#locBody");
  box.innerHTML = `<button class="back" id="back"><svg viewBox="0 0 24 24"><path d="M15 5l-7 7 7 7"/></svg>Back</button><div class="card"><div class="sk" style="width:50%;height:22px"></div><div class="sk" style="width:80%;margin-top:12px"></div></div>`;
  box.querySelector(".back").onclick = goBack;
  try {
    const d = await api("/api/location/" + id), n = d.parts.length;
    const crumbs = [...d.ancestors.map(a => `<a href="#loc/${a.id}">${esc(a.name)}</a>`), `<b>${esc(d.name)}</b>`].join('<span class="sep">/</span>');
    box.innerHTML = `<button class="back" id="back"><svg viewBox="0 0 24 24"><path d="M15 5l-7 7 7 7"/></svg>Back</button>
      <div class="crumbs">${crumbs}</div><h1 class="locname">${esc(d.name)}</h1>
      <div class="facts"><div><small>Parts here</small><b>${n}</b></div><div><small>Stock lines</small><b>${d.lines}</b></div><div><small>Places inside</small><b>${d.children.length}</b></div></div>
      <div class="actions2"><button class="btn primary" id="useBin">Put bags here</button><button class="btn" id="printLoc">Print label</button></div>
      <div class="linkrow"><button class="btn quiet sm" id="addIn">Add a place inside</button>${d.children.length || d.lines ? '<button class="btn quiet sm" id="printMany">Print many labels</button>' : ""}${!d.ancestors.length && !isRoom(d.name) ? '<button class="btn quiet sm" id="mvRoom">Move into a room</button>' : ""}</div>
      ${d.children.length ? `<h2>Inside <small>${d.children.length}</small></h2><div class="tiles">${d.children.map(c => `<a class="ctile" href="#loc/${c.id}"><span class="stack"><i class="glyph">${esc(c.name.slice(0, 1))}</i></span><span class="n">${esc(c.items)}</span><b>${esc(c.name)}</b><small>${c.items ? `${esc(c.items)} stock ${c.items === 1 ? "line" : "lines"}` : "Empty"}</small></a>`).join("")}</div>` : ""}
      <h2>Parts here <small>${n}</small></h2>
      ${n ? `<div class="list">${d.parts.map(p => `<a class="row frow" href="#part/${p.part_id}" data-peek="${p.part_id}">${img(p.thumbnail, p.name)}<div class="body"><div class="name">${esc(p.name)}</div>${p.description ? `<div class="desc">${esc(p.description)}</div>` : ""}
          <div class="meta">${p.lines.filter(l => !l.here).slice(0, 2).map(l => tag(l.path.startsWith(d.path + "/") ? l.path.slice(d.path.length + 1) : l.path)).join("")}</div>
          ${p.lines.find(l => l.note) ? `<div class="note">${esc(p.lines.find(l => l.note).note)}</div>` : ""}</div><div class="qty">${esc(p.total)}<small>here</small></div></a>`).join("")}</div>`
        : `<div class="list"><div class="empty-state">Nothing is stored here yet.${d.children.length ? " Look inside the places above." : ""}</div></div>`}`;
    box.querySelector(".back").onclick = goBack;
    $("#useBin").onclick = () => { setBin({ id: d.id, path: d.path }); location.hash = "#scan"; toast("Putting bags in " + d.name); };
    $("#printLoc").onclick = () => printSheet("stocklocation", [d.id], d.path);
    $("#addIn").onclick = () => addInsideSheet(d);
    const many = $("#printMany"); if (many) many.onclick = () => printManySheet(d);
    const mv = $("#mvRoom"); if (mv) mv.onclick = () => moveToRoomSheet(d.id, d.name, () => loadLoc(d.id));
  } catch (e) { showFail(box, e, () => loadLoc(id), "Could not load this place"); box.insertAdjacentHTML("afterbegin", '<button class="back" id="back">Back</button>'); box.querySelector(".back").onclick = goBack; }
}

/* print the labels for everything in a place in one go: one batch uses less tape than the same labels one by one */
function printManySheet(d) {
  const stock = [...new Set(d.parts.flatMap(p => p.lines.map(l => l.stock_id)))], places = d.children.map(c => c.id);
  const direct = d.parts.some(p => p.lines.some(l => l.here));  // is anything stored in this place itself, not only in the places inside it?
  const opts = [stock.length && ["items", `Every item here and below (${stock.length})`], places.length && ["places", `Each place inside (${places.length})`]].filter(Boolean);
  if (places.length && !direct) opts.sort((a, b) => (b[0] === "places") - (a[0] === "places"));  // a cabinet of drawers: the drawers' labels first
  openSheet(`<h3>Print many labels</h3><p class="muted sm">${esc(d.path)}</p>
    <label>Which labels<select class="field" name="what">${opts.map(([v, t]) => `<option value="${v}">${esc(t)}</option>`).join("")}</select></label>
    <p class="muted sm">Labels printed together on the tape printer share one blank lead, so they waste less tape than printing one at a time. You cut them apart yourself if they come out as one strip.</p>
    <button class="btn primary" type="submit">Choose printer</button>`,
    f => { const items = f.get("what") === "items"; setTimeout(() => printSheet(items ? "stockitem" : "stocklocation", items ? stock : places, `${items ? "Items in" : "Places inside"} ${d.path}`), 80); });
}

/* ---------- builds: upload a BOM, see whether the parts on hand are enough, order what is missing ---------- */
const fmtN = n => Number.isInteger(+n) ? String(+n) : String(+(+n).toFixed(2));
function orderSheet(partId, name, qty = 10, note = "") {
  openSheet(`<h3>Add to the next DigiKey order</h3><p class="mono sm">${esc(name)}</p>
    <label>Quantity<input class="field" name="qty" type="number" inputmode="numeric" min="1" required value="${esc(qty)}" autofocus></label>
    <label>What is it for? (optional)<input class="field" name="note" placeholder="Little Foot rev F" value="${esc(note)}" autocomplete="off"></label>
    <button class="btn primary" type="submit">Add to list</button>`,
    async f => { await addToOrder([{ part_id: partId, qty: +f.get("qty") }], (f.get("note") || "").trim(), name); });
}
async function addToOrder(items, note = "", label = "") {
  try {
    const r = await api("/api/order/add", { items, note: note || null });
    if (r.failed.length) toast(r.failed[0].reason);
    if (r.added.length) {
      const inc = r.added.filter(a => a.increased);
      toast(inc.length && r.added.length === 1 ? `${label || "That part"} was already on the list. Now ${fmtN(inc[0].total ?? inc[0].qty)}.`
        : r.added.length === 1 && label ? `Added ${fmtN(r.added[0].qty)} x ${label} to the order list` : `Added ${r.added.length} ${r.added.length === 1 ? "part" : "parts"} to the order list` + (inc.length ? `, ${inc.length} already on it and increased` : ""));
      return r;
    }
  } catch (e) { toast(e.status === 422 ? "Enter a quantity of 1 or more." : e.message); }
  return null;
}
async function loadBuilds() {
  const box = $("#buildsBody");
  box.innerHTML = `<div class="findhead"><h1>Builds</h1></div>${SKEL_ROWS(2)}`;
  let builds = [], order = { lines: [] };
  try { [builds, order] = await Promise.all([api("/api/builds"), api("/api/order")]); } catch (e) { showFail(box, e, loadBuilds); box.insertAdjacentHTML("afterbegin", '<div class="findhead"><h1>Builds</h1></div>'); return; }
  const n = order.lines.length;
  box.innerHTML = `<div class="findhead"><h1>Builds</h1><span class="muted sm">${builds.length} ${builds.length === 1 ? "build" : "builds"}</span></div>
    <p class="muted sm" style="margin-bottom:12px">Upload a BOM (KiCad, Excel or Sheets) to see whether you have the parts to build it, and add what is missing to the next DigiKey order.</p>
    <div class="actions" style="margin:0 0 16px"><button class="btn primary" type="button" id="bomUp"><svg viewBox="0 0 24 24"><path d="M12 16V4M7 9l5-5 5 5M5 20h14"/></svg>Upload a BOM</button></div>
    <a class="ordercard" href="#order"><span><b>Next DigiKey order</b><small>${n ? `${n} ${n === 1 ? "part" : "parts"} waiting` : "Nothing on the list yet"}</small></span><span class="btn sm">${n ? "Open list" : "Open"}</span></a>
    <h2>Your builds <small>${builds.length}</small></h2>
    ${builds.length ? `<div class="list">${builds.map(b => `<a class="row frow" href="#build/${b.id}"><div class="body"><div class="name">${esc(b.name)}</div><div class="desc">${b.lines} ${b.lines === 1 ? "part" : "parts"} in the BOM</div></div>
      <div class="qty" style="display:grid;gap:4px;justify-items:end">${b.missing ? `<span class="stchip s-short">${b.missing} short</span>` : b.incomplete ? "" : `<span class="stchip s-ok">Can build ${esc(b.can_build)}</span>`}${b.incomplete ? `<span class="stchip s-inc">Incomplete: ${b.incomplete} left out</span>` : ""}</div></a>`).join("")}</div>`
      : `<div class="list"><div class="empty-state">No builds yet. Upload a BOM and name it, for example "Little Foot rev F".</div></div>`}`;
  $("#bomUp").onclick = () => { const inp = document.createElement("input"); inp.type = "file"; inp.accept = ".xlsx,.xlsm,.csv,.tsv,.txt"; inp.onchange = () => inp.files[0] && uploadBom(inp.files[0]); inp.click(); };
}
async function uploadBom(file) {
  openSheet(`<h3>Reading the BOM</h3><p class="muted sm" id="bomMsg">Reading ${esc(file.name)} and matching it to your parts...</p><div class="bar"><i style="width:60%"></i></div>`, null, () => {});
  let r;
  try {
    let res; try { res = await fetch("/api/builds/parse?filename=" + encodeURIComponent(file.name), { method: "POST", headers: { "X-Pin": state.pin, "Content-Type": "application/octet-stream" }, body: file }); } catch { throw new Error(NOCONN); }
    const j = await res.json().catch(() => ({})); if (!res.ok) throw new Error(typeof j.detail === "string" ? j.detail : "Could not read that file. Use an Excel (.xlsx) or CSV file.");
    r = j;
  } catch (e) { $("#sheet").close(); await new Promise(x => setTimeout(x, 60)); infoSheet("That file was not used", e.message + (/limit/i.test(e.message) && !/split/i.test(e.message) ? " Split the BOM into smaller files." : "")); return; }
  $("#sheet").close(); await new Promise(x => setTimeout(x, 60));
  bomSheet(r);
}
// a message that matters stays until it is read: a sheet with OK, not a toast
function infoSheet(title, msg) { openSheet(`<h3>${esc(title)}</h3><p class="sm">${esc(msg)}</p>`, null, null, "OK"); $("#sheetForm [data-x]").className = "btn primary"; }
function bomRow(l, i) {
  const id = l.mpn || l.value || l.dk_pn, refs = l.refs.slice(0, 4).join(", ") + (l.refs.length > 4 ? ` +${l.refs.length - 4}` : "");
  const head = `<div class="bh"><b>x${fmtN(l.qty)}</b><span class="mono">${esc(id)}</span><small>${esc(refs)}${l.footprint ? " " + esc(l.footprint) : ""}</small></div>`;
  if (l.part_id) return `<div class="bl ok" data-i="${i}">${head}<div class="bm"><svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg><span>${esc(l.part_name)}</span><small>${esc(l.how)}</small></div>
    <select class="field sm" name="sel${i}" aria-label="Part for ${esc(id)}"><option value="part:${l.part_id}">Use ${esc(l.part_name)}</option><option value="skip">Leave this line out</option></select></div>`;
  const create = l.mpn || l.dk_pn || (l.value && /[A-Za-z]/.test(l.value) && /\d/.test(l.value) && l.value.length > 5);
  return `<div class="bl no" data-i="${i}">${head}<div class="bm warn"><span>Not in your inventory</span></div>
    <select class="field sm" name="sel${i}" aria-label="Part for ${esc(id)}"><option value="skip">Leave this line out</option>${l.candidates.map(c => `<option value="part:${c.id}">Use ${esc(c.name)}</option>`).join("")}${create ? `<option value="create" ${l.mpn || l.dk_pn ? "selected" : ""}>Create it from DigiKey: ${esc(l.mpn || l.dk_pn || l.value)}</option>` : ""}</select>
    <input class="field sm" type="search" data-find="${i}" placeholder="Find a part of yours..." aria-label="Find a part of yours for this line" autocomplete="off"></div>`;
}
function bomSheet(r, keep = {}) {
  const matched = r.lines.filter(l => l.part_id).length, warns = r.warnings || [];
  openSheet(`<h3>Check the BOM</h3>
    ${keep.err ? `<p class="note warnnote" role="alert"><b>The build was not created.</b> ${esc(keep.err)}</p>` : ""}
    ${warns.length ? `<div class="note warnnote"><b>Check this before you go on</b><ul>${warns.map(w => `<li>${esc(w)}</li>`).join("")}</ul></div>` : ""}
    <label>Build name<input class="field" name="name" value="${esc(keep.name ?? r.name)}" placeholder="Little Foot rev F" required autocomplete="off"></label>
    <p class="muted sm"><b>${matched}</b> of ${r.lines.length} lines are parts you already have.${r.skipped ? ` ${r.skipped} do-not-populate ${r.skipped === 1 ? "row was" : "rows were"} left out.` : ""} For the rest, choose a part of yours, or create it from its part number.</p>
    <div class="bomlist">${r.lines.map(bomRow).join("")}</div>
    <div class="note warnnote sm" id="bomLeft" hidden></div>
    <button class="btn primary" type="submit" id="bomCreate">Create build</button>`,
    async f => {
      const picks = [...document.querySelectorAll("#sheetForm select[name^=sel]")].map(x => [x.name, x.value, x.selectedOptions[0]?.text || ""]);  // kept if the name is taken
      const lines = r.lines.map((l, i) => {
        const v = f.get("sel" + i), base = { qty: l.qty, refs: l.refs, value: l.value, footprint: l.footprint, mpn: l.mpn || (l.dk_pn ? "" : l.value), dk_pn: l.dk_pn, maker: l.maker, desc: l.desc };
        return v === "skip" ? { skip: true, qty: l.qty, refs: l.refs, value: l.value, mpn: l.mpn, dk_pn: l.dk_pn, name: idOf(l) } : v === "create" ? { ...base, create: true } : { ...base, part_id: +v.slice(5) };
      });
      toast("Creating the build...");
      try { const b = await api("/api/builds", { name: f.get("name"), lines }); toast(`Created ${b.name}` + (b.created_parts.length ? `, with ${b.created_parts.length} new ${b.created_parts.length === 1 ? "part" : "parts"}` : "") + (b.incomplete ? `. Incomplete: ${b.incomplete} ${b.incomplete === 1 ? "line" : "lines"} left out.` : "")); location.hash = "#build/" + b.id; }
      catch (e) { setTimeout(() => bomSheet(r, { name: f.get("name"), picks, err: e.message }), 60); }
    });
  const idOf = l => l.mpn || l.value || l.dk_pn || "?";
  const left = () => {  // lines left out must be impossible to miss: the build page will say incomplete too
    const out = [...document.querySelectorAll("#sheetForm select[name^=sel]")].filter(x => x.value === "skip").map(x => r.lines[+x.name.slice(3)]), n = out.length, box = $("#bomLeft");
    box.hidden = !n; $("#bomCreate").textContent = n ? `Create build, ${n} left out` : "Create build";
    box.innerHTML = n ? `<b>Incomplete: ${n} ${n === 1 ? "line is" : "lines are"} left out of this build.</b> It will be marked incomplete, and "can build" will not count ${n === 1 ? "it" : "them"}.<br><span class="mono">${out.slice(0, 6).map(l => esc("x" + fmtN(l.qty) + " " + idOf(l))).join("<br>")}${n > 6 ? `<br>and ${n - 6} more` : ""}</span>` : "";
  };
  document.querySelectorAll("#sheetForm select[name^=sel]").forEach(x => x.onchange = left);
  (keep.picks || []).forEach(([n, v, t]) => { const sel = $(`#sheetForm [name=${n}]`); if (!sel) return; if (![...sel.options].some(o => o.value === v)) sel.add(new Option(t, v), 1); sel.value = v; });
  left();
  document.querySelectorAll("#sheetForm [data-find]").forEach(inp => inp.onkeydown = async e => {  // search your own parts for this line
    if (e.key !== "Enter") return; e.preventDefault();
    const sel = $(`#sheetForm [name=sel${inp.dataset.find}]`);
    try { const res = await api("/api/find?q=" + encodeURIComponent(inp.value.trim()));
      res.slice(0, 6).reverse().forEach(p => { if (![...sel.options].some(o => o.value === "part:" + p.id)) sel.insertBefore(new Option("Use " + p.name, "part:" + p.id), sel.options[1]); });
      if (res.length) sel.value = "part:" + res[0].id; else toast("Nothing matches that"); left();
    } catch (x) { toast(x.message); }
  });
}
let buildN = {};
async function loadBuild(id) {
  const box = $("#buildBody"), n = buildN[id] || 1;
  box.innerHTML = `<button class="back" id="back"><svg viewBox="0 0 24 24"><path d="M15 5l-7 7 7 7"/></svg>Back</button>${SKEL_ROWS(3)}`; box.querySelector(".back").onclick = goBack;
  try {
    const d = await api(`/api/builds/${id}?n=${n}`), short = d.lines.filter(l => l.status === "short");
    const inc = d.incomplete || 0, skipped = d.skipped || [];
    box.innerHTML = `<button class="back" id="back"><svg viewBox="0 0 24 24"><path d="M15 5l-7 7 7 7"/></svg>Back</button>
      <div class="findhead"><h1 style="font-size:28px">${esc(d.name)}</h1><span class="muted sm">${d.lines.length} ${d.lines.length === 1 ? "part" : "parts"}</span></div>
      <div class="stepline"><span>Boards to build</span><div class="stepper sm"><button class="btn sm" type="button" id="nMinus" aria-label="Fewer">&minus;</button><input class="field sm" id="nBoards" aria-label="Boards to build" type="number" inputmode="numeric" min="1" value="${n}"><button class="btn sm" type="button" id="nPlus" aria-label="More">+</button></div></div>
      ${inc ? `<div class="note warnnote" role="note"><b>Incomplete: ${inc} ${inc === 1 ? "line was" : "lines were"} left out of this build.</b> The answers below only cover the lines listed. Check these by hand:
        <ul class="skiplist">${skipped.map(s => `<li><b class="mono">x${fmtN(s.qty)}</b> ${esc(s.name || "unnamed line")}${(Array.isArray(s.refs) ? s.refs.join(", ") : s.refs) ? ` <small class="muted">${esc(Array.isArray(s.refs) ? s.refs.join(", ") : s.refs)}</small>` : ""}</li>`).join("")}</ul></div>` : ""}
      <div class="sumcard ${d.complete && !inc ? "ok" : short.length ? "short" : "ordered"}"><b>${typeof d.verdict === "string" && d.verdict ? esc(d.verdict) : d.complete ? (inc ? `The ${d.lines.length === 1 ? "part" : "parts"} listed below ${d.lines.length === 1 ? "is" : "are"} on hand for ${n} ${n === 1 ? "board" : "boards"}` : `You have the parts for ${n} ${n === 1 ? "board" : "boards"}`) : short.length ? `Missing parts for ${n} ${n === 1 ? "board" : "boards"}` : "Covered once the order arrives"}</b>
        <small>${d.complete || (inc && !short.length && !d.lines.some(l => l.status === "ordered")) ? `What is on hand makes up to ${d.can_build} ${d.can_build === 1 ? "board" : "boards"}.` : `${short.length} ${short.length === 1 ? "part is" : "parts are"} short${d.lines.some(l => l.status === "ordered") ? `, ${d.lines.filter(l => l.status === "ordered").length} already on an order` : ""}. What is on hand makes ${d.can_build} ${d.can_build === 1 ? "board" : "boards"}.`}</small>
        <small class="muted">On hand, not reserved: another build may need the same parts.</small>
        ${short.length ? `<button class="btn primary" type="button" id="orderAll">Add ${short.length === 1 ? "the missing part" : `all ${short.length} missing parts`} to the order list</button>` : ""}</div>
      <div class="list">${d.lines.map(l => `<div class="row bline"><a href="#part/${l.part_id}" class="thumb-link">${img(l.thumbnail, l.name)}</a><div class="body"><div class="name"><a class="nm" href="#part/${l.part_id}">${esc(l.name)}</a></div>
        <div class="desc">${esc(l.refs || "")}${l.note ? ` ${esc(l.note)}` : ""}</div>
        <div class="meta sm muted"><span>need <b>${fmtN(l.need)}</b>, have <b>${fmtN(l.have)}</b>${l.on_order ? `, on order <b>${fmtN(l.on_order)}</b>` : ""}</span></div></div>
        <div class="qty"><span class="stchip s-${l.status}">${l.status === "ok" ? "In stock" : l.status === "optional" ? "Optional" : l.status === "ordered" ? "On order" : `Short ${fmtN(l.short)}`}</span>
        ${l.status === "short" || l.status === "ordered" ? `<button class="btn sm" type="button" data-ord="${l.part_id}" data-q="${l.short}" data-n="${esc(l.name)}">Order ${fmtN(l.short || 1)}</button>` : ""}</div></div>`).join("")}</div>`;
    box.querySelector(".back").onclick = goBack;
    const set = v => { buildN[id] = Math.max(1, Math.min(10000, Math.round(+v) || 1)); loadBuild(id); };
    $("#nMinus").onclick = () => set(n - 1); $("#nPlus").onclick = () => set(n + 1); $("#nBoards").onchange = e => set(e.target.value);
    const oa = $("#orderAll"); if (oa) oa.onclick = async () => { if (await addToOrder(short.map(l => ({ part_id: l.part_id, qty: Math.ceil(l.short) })), d.name)) loadBuild(id); };
    box.querySelectorAll("[data-ord]").forEach(b => b.onclick = async () => { if (await addToOrder([{ part_id: +b.dataset.ord, qty: Math.ceil(+b.dataset.q || 1) }], d.name, b.dataset.n)) loadBuild(id); });
  } catch (e) { showFail(box, e, () => loadBuild(id), "Could not load this build"); box.insertAdjacentHTML("afterbegin", '<button class="back" id="back">Back</button>'); box.querySelector(".back").onclick = goBack; }
}
async function loadOrder() {
  const box = $("#orderBody");
  box.innerHTML = `<button class="back" id="back"><svg viewBox="0 0 24 24"><path d="M15 5l-7 7 7 7"/></svg>Back</button>${SKEL_ROWS(2)}`; box.querySelector(".back").onclick = goBack;
  try {
    const d = await api("/api/order"), total = d.lines.reduce((n, l) => n + l.qty, 0);
    box.innerHTML = `<button class="back" id="back"><svg viewBox="0 0 24 24"><path d="M15 5l-7 7 7 7"/></svg>Back</button>
      <div class="findhead"><h1 style="font-size:28px">Next DigiKey order</h1><span class="muted sm">${d.lines.length} ${d.lines.length === 1 ? "part" : "parts"}${d.lines.length ? `, ${fmtN(total)} pieces` : ""}</span></div>
      ${d.lines.length ? `<div class="actions2"><a class="btn primary" href="/api/order/export?fmt=xlsx" download>Download Excel</a><a class="btn" href="/api/order/export?fmt=csv" download>Download CSV</a></div>
        <p class="muted sm" style="margin:8px 0 0">DigiKey: Upload a List, then choose this file. Quantity and part number are what it reads.</p>
        <div class="list" style="margin-top:14px">${d.lines.map(l => `<div class="row"><div class="body"><div class="name">${l.part_id ? `<a class="nm" href="#part/${l.part_id}">${esc(l.name || l.mpn)}</a>` : esc(l.name || l.mpn)}</div>
          <div class="desc mono">${esc(l.sku)}</div>${l.note ? `<div class="desc">${esc(l.note)}</div>` : ""}</div>
          <div class="qty"><button class="qbtn" type="button" data-q="${l.id}" data-v="${l.qty}" aria-label="Edit quantity of ${esc(l.name)}">${fmtN(l.qty)}</button><button class="btn quiet sm" type="button" data-rm="${l.id}" aria-label="Remove ${esc(l.name)}">Remove</button></div></div>`).join("")}</div>
        <div class="actions2" style="margin-top:16px"><button class="btn" type="button" id="ordered">Mark as ordered</button></div>
        <p class="muted sm">When you have placed the order with DigiKey, mark it as ordered so the next part you add starts a new list.</p>`
      : `<div class="list"><div class="empty-state">Nothing on the list yet. Add a part from its page, or add what a build is missing.</div></div>`}`;
    box.querySelector(".back").onclick = goBack;
    box.querySelectorAll("[data-q]").forEach(b => b.onclick = () => openSheet(`<h3>Quantity</h3><div class="stepper"><input class="field" name="q" aria-label="Quantity" type="number" inputmode="numeric" min="1" value="${esc(b.dataset.v)}" autofocus></div><button class="btn primary" type="submit">Save</button>`,
      async f => { try { await api(`/api/order/line/${b.dataset.q}`, { qty: +f.get("q") }, true, "PATCH"); loadOrder(); } catch (e) { toast(e.message); } }));
    box.querySelectorAll("[data-rm]").forEach(b => b.onclick = async () => {
      const l = d.lines.find(x => String(x.id) === b.dataset.rm);
      try { await api(`/api/order/line/${b.dataset.rm}`, null, true, "DELETE"); } catch (e) { toast(e.message); return; }
      loadOrder();
      toast(`Removed ${l?.name || "the line"}`, l?.part_id ? { action: "Undo", onAction: async () => { try { await api("/api/order/add", { items: [{ part_id: l.part_id, qty: l.qty }], note: l.note || null }); loadOrder(); toast("Put back"); } catch (e) { toast(e.message); } } } : {});
    });
    const od = $("#ordered"); if (od) od.onclick = () => openSheet(`<h3>Mark as ordered?</h3><p class="sm">Use this after you have placed the order with DigiKey. The list closes, and the next part you add starts a new one.</p><button class="btn primary" type="submit">Yes, it is ordered</button>`,
      async () => { try { await api("/api/order/issue", {}); toast("Order list closed"); loadOrder(); } catch (e) { toast(e.message); } });
  } catch (e) { showFail(box, e, loadOrder, "Could not load the list"); box.insertAdjacentHTML("afterbegin", '<button class="back" id="back">Back</button>'); box.querySelector(".back").onclick = goBack; }
}

/* ---------- router ---------- */
function route() {
  const [h, hq] = location.hash.slice(1).split("?"), fq = new URLSearchParams(hq || "").get("q"); let v = "home", arg = null;
  if (h.startsWith("part/") && +h.slice(5)) { v = "part"; arg = +h.slice(5); }
  else if (h.startsWith("cat/") && +h.slice(4)) { v = "cat"; arg = +h.slice(4); }
  else if (h.startsWith("loc/") && +h.slice(4)) { v = "loc"; arg = +h.slice(4); }
  else if (h.startsWith("build/") && +h.slice(6)) { v = "build"; arg = +h.slice(6); }
  else if (["home", "scan", "find", "places", "builds", "order"].includes(h)) v = h;
  const key = v + ":" + (arg ?? (v === "find" ? fq ?? "" : "")); if (key === state.key) return;
  state.key = key; state.navs = (state.navs || 0) + 1; state.view = v; state.partId = arg; state.catId = arg; state.locId = arg;
  if (v === "cat" && state.cat.id !== arg) state.cat = { id: arg, q: "", sort: "relevance", f: {} };
  for (const n of ["home", "scan", "find", "places", "builds", "build", "order", "part", "cat", "loc"]) {
    const s = $("#v-" + n); s.hidden = n !== v; if (n === v) { s.classList.remove("in"); void s.offsetWidth; s.classList.add("in"); }
  }
  document.querySelectorAll(".tabs a").forEach(a => a.dataset.v === (v === "cat" ? "find" : v === "loc" ? "places" : v === "build" || v === "order" ? "builds" : v) ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  v === "scan" ? startCam() : stopCam();
  document.body.classList.toggle("has-tree", v === "find" || v === "cat");
  if (v === "find" || v === "cat") (state.cats.length ? Promise.resolve() : loadCats()).then(renderTrees).catch(() => {});
  if (v === "home") { loadHome(); setTimeout(mountHero, 250); }
  if (hero && typeof hero === "object") hero.setActive(v === "home");
  if (v === "find") { if (fq !== null) $("#q").value = fq; runFind(); $("#q").focus({ preventScroll: true }); }
  if (v === "part") loadPart(arg);
  if (v === "loc") loadLoc(arg);
  if (v === "places") loadPlaces();
  if (v === "builds") loadBuilds();
  if (v === "build") loadBuild(arg);
  if (v === "order") loadOrder();
  if (v === "cat") loadCat(arg);
  window.scrollTo(0, 0);
}
addEventListener("hashchange", route);
if (state.pin) setPin(state.pin);
renderBin(); route();
if ("serviceWorker" in navigator) addEventListener("load", () => navigator.serviceWorker.register("/sw.js").catch(() => { /* works without it */ }));
