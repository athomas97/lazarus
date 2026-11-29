// Lazarus Parts Reuse UI. Plain JS over the FastAPI backend.
// Three screens: 1 Take in a car, 2 Find a part, 3 Inbox. Details live behind expanders.
let HOME = 1; // dealership the user is acting as
try { HOME = Number(localStorage.getItem("dealer")) || 1; } catch { /* storage blocked */ }
const EMPLOYEE = "Demo employee";
const $ = (sel) => document.querySelector(sel);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const money = (n) => `$${Number(n).toLocaleString(undefined, { maximumFractionDigits: 0 })}`;
const label = (c) => c.replace(/_/g, " ");
const carName = (v) => `${v.year} ${v.make} ${v.model}`;
let EBAY = false; // eBay keys set: price checks against used listings
let PHOTOS = false; // car photos: true when VinAudit Vehicle Images is set up; the drawn car diagram is the fallback

async function api(path, opts = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = data.detail;
    throw new Error(typeof d === "string" ? d : d?.message || (Array.isArray(d) ? d.map((e) => e.msg).join("; ") : "Something went wrong"));
  }
  return data;
}

function modal(html) { $("#modal-body").innerHTML = html; if (!$("#modal").open) $("#modal").showModal(); }
function closeModal() { $("#modal").close(); }
function alertBox(msg) { modal(`<p class="error">${esc(msg)}</p><div class="row"><button onclick="closeModal()">OK</button></div>`); }
// Workflow events, used by the guided demo (guide.js) to tick off steps.
const emit = (name, detail = {}) => window.dispatchEvent(new CustomEvent(`lz:${name}`, { detail }));

const LOADERS = { intake: () => { loadStock(); loadVehicles(); }, inbox: () => loadInbox() };
function showTab(name) {
  document.querySelectorAll(".tabs button, .tab").forEach((el) => el.classList.remove("active"));
  document.querySelector(`.tabs button[data-tab="${name}"]`).classList.add("active");
  $(`#tab-${name}`).classList.add("active");
  (LOADERS[name] || (() => {}))();
}
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));

function setDealer(id) {
  HOME = Number(id);
  $("#dealer-select").value = String(HOME);
  try { localStorage.setItem("dealer", String(HOME)); } catch { /* storage blocked */ }
  $("#results").innerHTML = "";
  refreshHeader();
  const active = document.querySelector(".tabs button.active").dataset.tab;
  (LOADERS[active] || (() => {}))();
}

async function refreshHeader() {
  const [s, h] = await Promise.all([api(`/api/summary?dealership_id=${HOME}`), api("/api/health")]);
  $("#saved").textContent = s.parts_reused ? `${money(s.savings_total)} saved · ${s.parts_reused} part${s.parts_reused > 1 ? "s" : ""} reused` : "";
  const n = s.network.incoming_pending;
  $("#inbox-badge").hidden = !n;
  $("#inbox-badge").textContent = n;
  PHOTOS = Boolean(h.vehicle_images && h.vehicle_images.configured && h.online);
  EBAY = Boolean(h.part_photos && h.part_photos.ebay_configured && h.online);
  const mv = h.market_values;
  $("#status").textContent = `${h.online ? "Online" : "Offline mode"} · Clippy: ${h.clippy === "claude" ? "on" : "templates"} · Market values: ${
    mv.configured ? `${mv.calls_used}/${mv.budget} lookups used` : "not set up"}`;
}

async function decode(vin) {
  try { return await api(`/api/vin/${encodeURIComponent(vin.trim())}`); } catch (err) { return { error: err.message }; }
}
function fill(form, d) { for (const k of ["year", "make", "model", "engine"]) if (form[k] && d[k]) form[k].value = d[k]; }

// ================================================================ 1. Take in a car
const vform = $("#vehicle-form");
vform.addEventListener("submit", async (e) => {
  e.preventDefault();
  const body = { vin: vform.vin.value.trim(), dealership_id: HOME };
  if (vform.mileage_km.value) body.mileage_km = Number(vform.mileage_km.value);
  if (!$("#vehicle-extra").hidden) {
    for (const k of ["make", "model", "engine"]) if (vform[k].value.trim()) body[k] = vform[k].value.trim();
    if (vform.year.value) body.year = Number(vform.year.value);
  }
  $("#vehicle-msg").textContent = "Reading the VIN…";
  try {
    const v = await api("/api/vehicles", { method: "POST", body });
    vform.reset(); $("#vehicle-extra").hidden = true;
    $("#vehicle-msg").textContent = "";
    showAddParts(v);
    emit("registered", { vin: v.vin });
  } catch (err) {
    if (/Could not decode/.test(err.message)) {
      fill(vform, await decode(body.vin));
      $("#vehicle-extra").hidden = false;
      $("#vehicle-msg").textContent = "We couldn't read everything from this VIN. Fill in the blanks and click Add car again.";
    } else {
      $("#vehicle-msg").textContent = err.message;
    }
  }
});

function showAddParts(v) {
  const groups = v.salvageable_groups;
  const listed = groups.filter((g) => !g.generic), other = groups.filter((g) => g.generic);
  const row = (g) => `<label>
        <input type="checkbox" value="${g.id}"><span>${esc(g.name)} <span class="muted">· ${money(g.new_price)} new</span></span>
        <select data-cond="${g.id}" aria-label="Condition"><option>A</option><option selected>B</option><option>C</option></select></label>`;
  const otherNote = `<p class="muted small">We don't have fit data for ${listed.length ? "these" : "this model"}. They'll match the same model (up to 2 years apart) and need a part number check.</p>`;
  $("#add-parts").innerHTML = `<div class="card">
    <h3>${esc(carName(v))} added</h3>
    <p class="muted">Tick the parts that are in good shape. A is like new, C is worn.</p>
    ${listed.length ? `<div class="parts-list">${listed.map(row).join("")}</div>` : otherNote}
    ${other.length && listed.length ? `<details class="more"><summary>Other parts (${other.length})</summary>${otherNote}
      <div class="parts-list">${other.map(row).join("")}</div></details>` : ""}
    ${other.length && !listed.length ? `<div class="parts-list">${other.map(row).join("")}</div>` : ""}
    <div class="row"><button id="save-parts" disabled>Save parts</button><span id="save-msg" class="muted"></span></div></div>`;
  if (!groups.length) return;
  const boxes = [...$("#add-parts").querySelectorAll("input[type=checkbox]")];
  const btn = $("#save-parts");
  boxes.forEach((b) => (b.onchange = () => {
    const n = boxes.filter((x) => x.checked && !x.disabled).length;
    btn.disabled = !n; btn.textContent = n ? `Save ${n} part${n > 1 ? "s" : ""}` : "Save parts";
  }));
  btn.onclick = async () => {
    const picked = boxes.filter((x) => x.checked && !x.disabled);
    btn.disabled = true;
    try {
      for (const b of picked) {
        await api(`/api/vehicles/${v.id}/parts`, { method: "POST", body: { group_id: b.value, condition: $(`[data-cond="${b.value}"]`).value } });
        b.disabled = true;
      }
      $("#save-msg").textContent = "Saved. They'll show up when a car needs them.";
      btn.textContent = "Saved";
      emit("part_added", { vehicle_id: v.id });
      loadStock(); loadVehicles();
    } catch (err) { $("#save-msg").textContent = err.message; btn.disabled = false; }
  };
}

async function loadStock() {
  const mine = await api(`/api/parts?dealership_id=${HOME}`);
  $("#stock-details summary").textContent = `Our parts in stock (${mine.filter((p) => p.status === "available").length})`;
  $("#ourstock").innerHTML = mine.length ? `<table><tr><th>Part</th><th>From</th><th>Price</th><th>Status</th><th>Shared</th></tr>
    ${mine.map((p) => `<tr><td>${esc(p.part_name)}${p.safety_critical ? ` <span class="pill">not reusable, safety part</span>` : ""}</td><td>${esc(carName(p))}</td><td>${p.safety_critical
      ? `<span class="muted">not reusable, safety part</span>`
      : p.status === "available"
        ? `<input class="price" type="number" min="1" step="10" value="${Math.round(p.price)}" data-price="${p.id}" aria-label="Price">`
        : money(p.price)}</td>
      <td>${p.status}</td><td><input type="checkbox" data-share="${p.id}" ${p.shared ? "checked" : ""}></td></tr>`).join("")}</table>`
    : `<p class="muted">No parts yet.</p>`;
  $("#ourstock").querySelectorAll("[data-share]").forEach((c) => (c.onchange = () =>
    api(`/api/parts/${c.dataset.share}`, { method: "PATCH", body: { shared: c.checked } })));
  // Suggested prices are estimates: staff set the real asking price here.
  $("#ourstock").querySelectorAll("[data-price]").forEach((inp) => (inp.onchange = async () => {
    const v = Number(inp.value);
    if (!(v > 0)) return;
    try { await api(`/api/parts/${inp.dataset.price}`, { method: "PATCH", body: { price: v } }); inp.classList.add("ok"); }
    catch (err) { alertBox(err.message); }
  }));
}

async function loadVehicles() {
  const vs = (await api("/api/vehicles")).filter((v) => v.dealership_id === HOME);
  $("#vehicles").innerHTML = vs.length ? `<table><tr><th>Car</th><th>Parts left</th><th></th></tr>
    ${vs.map((v) => `<tr><td>${esc(carName(v))} <span class="muted">${esc(v.trim || "")}</span></td><td>${v.parts_available}</td>
      <td><button class="secondary small" data-afterlife="${v.id}">Its afterlife</button></td></tr>`).join("")}</table>`
    : `<p class="muted">No trade-ins yet.</p>`;
  $("#vehicles").querySelectorAll("[data-afterlife]").forEach((b) => (b.onclick = () => showAfterlife(Number(b.dataset.afterlife))));
}

// ---------------------------------------------------------------- a trade-in's afterlife
const FATE = { reused: ["Reused", "good"], sold: ["Sold", "good"], swapped: ["Swapped", "good"],
  on_hold: ["On hold", "check"], available: ["Waiting", ""] };

async function showAfterlife(vehicleId) {
  modal(`<p class="muted">Loading…</p>`);
  let r;
  try { r = await api(`/api/vehicles/${vehicleId}/afterlife`); } catch (err) { alertBox(err.message); return; }
  const v = r.vehicle, t = r.totals;
  const whole = t.market_value
    ? `vs ${money(t.market_value.value)} ${t.market_value.type === "retail" ? "retail" : "trade-in"} value whole (VinAudit)`
    : `vs about ${money(t.scrap_value_estimate)} if scrapped whole`;
  const imgSrc = v.image_url || (PHOTOS && v.vin ? `/api/images/${encodeURIComponent(v.vin)}` : "");
  modal(`<div class="afterlife">
    <p class="eyebrow">The afterlife of a</p>
    <h2>${esc(carName(v))}</h2>
    ${imgSrc ? `<div class="al-car"><img src="${esc(imgSrc)}" alt="${esc(carName(v))}"
      onerror="this.parentElement.remove()"></div>` : ""}
    ${v.mileage_km ? `<p class="muted small">${v.mileage_km.toLocaleString()} km at trade-in</p>` : ""}
    <div class="al-stats">
      <div><b>${money(t.money_recovered)}</b><span>recovered so far<br>${esc(whole)}</span></div>
      <div><b>${t.parts_with_new_life} of ${t.parts_recorded}</b><span>parts living on${t.money_still_available ? `<br>${money(t.money_still_available)} more waiting` : ""}</span></div>
      <div><b>${t.kg_diverted.toLocaleString()} kg</b><span>kept out of the landfill<br>(rough estimate)</span></div>
    </div>
    ${r.parts.length ? `<ul class="al-parts">${r.parts.map((p) => `<li class="${p.new_life ? "lives" : ""}">
        ${partPhoto(p.category, v.make, v.model)}
        <div><b>${esc(p.name)}</b><span class="muted">${esc(p.text)}</span></div>
        <span class="pill ${FATE[p.fate][1]}">${FATE[p.fate][0]}</span></li>`).join("")}</ul>`
      : `<p class="muted">No parts saved from this car yet.</p>`}
    <p class="muted small">${esc(r.estimate_note)}</p>
    <div class="row"><button onclick="closeModal()">Close</button></div></div>`);
  hydratePhotos($("#modal-body"));
  emit("afterlife", { vehicle_id: vehicleId });
}

// ---------------------------------------------------------------- eBay used-price check (only with eBay keys)
async function priceCheck(root) {
  const li = root.querySelector(".mkt");
  if (!li) return;
  try {
    const q = new URLSearchParams({ category: li.dataset.cat, make: li.dataset.make, model: li.dataset.model });
    const u = (await api(`/api/part-price?${q}`)).used_market;
    li.textContent = u ? `eBay used listings: ${money(u.median)} typical (${u.count} listings, ${money(u.low)} to ${money(u.high)})`
      : "Not enough eBay used listings to compare prices";
  } catch { li.remove(); }
}

// ---------------------------------------------------------------- real part photos (no drawings: no photo = no picture)
const photoCache = new Map();
function partPhoto(cat, make, model) {
  return `<span class="pphoto" data-cat="${esc(cat)}" data-make="${esc(make || "")}" data-model="${esc(model || "")}"></span>`;
}
function hydratePhotos(root) {
  root.querySelectorAll(".pphoto:not([data-done])").forEach(async (el) => {
    el.dataset.done = "1";
    const q = new URLSearchParams({ category: el.dataset.cat, make: el.dataset.make, model: el.dataset.model });
    const key = q.toString();
    if (!photoCache.has(key)) photoCache.set(key, api(`/api/part-photo?${key}`).then((r) => r.photo).catch(() => null));
    const ph = await photoCache.get(key);
    if (!ph || !ph.url) { el.remove(); return; }
    const credit = ph.source === "ebay" ? "Photo: eBay listing" : `Photo: ${ph.credit || "unknown"}${ph.license ? `, ${ph.license}` : ""}${ph.source === "wikimedia" || ph.page ? " (Wikimedia Commons)" : ""}`;
    el.innerHTML = `<a href="${esc(ph.page || ph.url)}" target="_blank" rel="noopener" title="${esc(credit)}">
      <img src="${esc(ph.url)}" alt="" loading="lazy"></a>`;
    el.querySelector("img").addEventListener("error", () => el.remove());
  });
}

// ================================================================ 2. Find a part
const fform = $("#find-form");
fform.vin.addEventListener("change", async () => {
  if (fform.vin.value.trim().length !== 17) { $("#find-vin-msg").textContent = ""; return; }
  const d = await decode(fform.vin.value);
  if (d.error) { $("#find-vin-msg").textContent = d.error; return; }
  fill(fform, d);
  $("#find-vin-msg").textContent = d.model ? `${carName(d)}${d.engine ? " · " + d.engine : ""}`
    : `${d.year ?? ""} ${d.make ?? ""}: enter the model under "No VIN?"`;
});

fform.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!fform.category.value) { $("#find-vin-msg").textContent = "Pick the part you need."; return; }
  const body = { category: fform.category.value, dealership_id: HOME };
  for (const k of ["vin", "make", "model", "engine"]) if (fform[k].value.trim()) body[k] = fform[k].value.trim();
  if (fform.year.value) body.year = Number(fform.year.value);
  $("#results").innerHTML = `<p class="muted">Searching your stock and partner dealers…</p>`;
  try {
    const res = await api("/api/requests", { method: "POST", body });
    renderResults(res);
    emit("searched", { category: res.category, matches: res.matches.length });
  } catch (err) { $("#results").innerHTML = `<p class="error">${esc(err.message)}</p>`; }
});

// ---------------------------------------------------------------- match visual (donor car -> car being fixed)
// Where each part sits on a side view of a car (viewBox 200x80, front on the left).
const SPOTS = {
  headlight_left: [18, 41, "Front, headlight"], headlight_right: [18, 41, "Front, headlight"],
  tail_light_right: [188, 40, "Rear, tail light"], seat_front_left: [112, 34, "Front seat"], seat_front_right: [112, 34, "Front seat"], front_bumper: [11, 50, "Front bumper"], hood: [48, 30, "Hood"],
  radiator: [20, 42, "Front, behind the grille"], alternator: [36, 38, "Engine bay"], water_pump: [32, 39, "Engine bay"],
  starter: [28, 44, "Engine bay, low"], turbocharger: [42, 38, "Engine bay"], ac_compressor: [26, 43, "Engine bay"],
  engine_computer: [54, 35, "Engine bay"], transmission: [100, 48, "Under the cabin"], air_suspension: [160, 47, "At the wheels"],
  wheel: [160, 56, "Wheel"], mirror_left: [80, 30, "Door mirror"], mirror_right: [80, 30, "Door mirror"],
  door_front_left: [96, 42, "Front door"], door_front_right: [96, 42, "Front door"], head_unit: [92, 33, "Dashboard"],
  tail_light_left: [188, 40, "Rear, tail light"], tailgate: [186, 34, "Rear, tailgate"],
};
const where = (cat) => (SPOTS[cat] || [100, 40, "On the car"])[2];

function carSvg(cat, caption) {
  const [x, y] = SPOTS[cat] || [100, 40];
  return `<svg viewBox="0 0 200 80" class="car-svg" role="img" aria-label="${esc(caption)}: ${esc(where(cat))}">
    <path d="M10,52 L14,38 Q20,34 40,32 L62,30 L80,16 Q86,13 100,13 L132,13 Q142,13 150,20 L166,32 L184,34 Q192,36 192,44 L192,54 Z" class="body"/>
    <path d="M84,19 Q88,17 100,17 L118,17 L118,30 L70,30 Z M122,17 L132,17 Q140,17 146,22 L156,30 L122,30 Z" class="glass"/>
    <circle cx="45" cy="56" r="10" class="tyre"/><circle cx="160" cy="56" r="10" class="tyre"/>
    ${cat ? `<circle cx="${x}" cy="${y}" r="9" class="spot-ring"/><circle cx="${x}" cy="${y}" r="4.5" class="spot"/>` : ""}</svg>`;
}

// A photo of the car when available; if it fails to load, the diagram replaces it (see the error listener below).
function carThumb(car, cat, caption) {
  const svg = carSvg(cat, caption);
  const src = car.image_url || (PHOTOS && car.vin ? `/api/images/${encodeURIComponent(car.vin)}` : "");
  const img = src
    ? `<img src="${esc(src)}" alt="${esc(carName(car))}" loading="lazy" data-cat="${esc(cat)}">` : "";
  return `<figure class="thumb${img ? " has-photo" : ""}">${img || svg}${img ? `<span class="photo-spot">${svg}</span>` : ""}
    <figcaption>${esc(caption)}<br><b>${esc(carName(car))}</b></figcaption></figure>`;
}
document.addEventListener("error", (e) => {
  const img = e.target;
  if (!(img instanceof HTMLImageElement) || !img.closest(".thumb")) return;
  const fig = img.closest(".thumb");
  const svg = fig.querySelector(".photo-spot svg");
  fig.classList.remove("has-photo");
  if (svg) img.replaceWith(svg); else img.remove(); // show the drawn diagram instead of the photo
  fig.querySelector(".photo-spot")?.remove();
}, true);

function matchVisual(m, cat, target) {
  return `<div class="visual">${carThumb(m.donor, cat, "Take it from")}
    <div class="arrow"><span>→</span><small>${esc(where(cat))}</small></div>
    ${carThumb(target, cat, "Put it on")}</div>`;
}

const fitWord = (c) => (c >= 0.85 ? ["Strong match", "good"] : c >= 0.7 ? ["Good match", "good"] : ["Check carefully", "check"]);

function matchCard(m, cat, target) {
  const [word, cls] = fitWord(m.confidence);
  return `<div class="card">
    <div class="result">
      <div>
        <h3 class="with-photo">${partPhoto(cat, target.make, target.model)}${esc(m.part_name)}</h3>
        <div class="sub">From a ${esc(carName(m.donor))}${m.donor.mileage_km ? ` · ${m.donor.mileage_km.toLocaleString()} km` : ""} ·
          ${m.external ? `at <b>${esc(m.dealership_name)}</b>` : "in our stock"}</div>
        ${matchVisual(m, cat, target)}
        <div style="margin-top:6px"><span class="pill ${cls}">${word}</span><span class="pill">Condition ${m.condition}</span></div>
        <details class="why"><summary>Why?</summary><ul>${m.reasons.map((r) => `<li>${esc(r)}</li>`).join("")}
          <li>${Math.round(m.confidence * 100)}% confidence</li>
          ${EBAY ? `<li class="mkt" data-cat="${esc(cat)}" data-make="${esc(target.make)}" data-model="${esc(target.model)}">Checking eBay used prices…</li>` : ""}${m.notes ? `<li>${esc(m.notes)}</li>` : ""}</ul></details>
      </div>
      <div class="save"><b>Save ${money(m.savings)}</b><small>${money(m.price)} instead of about ${money(m.new_price)} new</small>
        <div class="row" style="justify-content:flex-end;margin-top:10px"><button data-part="${m.part_id}">Use this part</button></div></div>
    </div></div>`;
}

function renderResults(res) {
  const car = carName(res.target);
  if (res.no_match) {
    $("#results").innerHTML = `<h3>No used ${esc(label(res.category))} for a ${esc(car)}</h3>
      <p class="muted">Not in our stock or at partner dealers. Order a new one:</p><div id="offers"></div>`;
    loadOffers(res);
    return;
  }
  const card = (m) => matchCard(m, res.category, res.target);
  const [top, rest] = [res.matches.slice(0, 3), res.matches.slice(3)];
  $("#results").innerHTML = `<h3>${res.matches.length} used part${res.matches.length > 1 ? "s" : ""} fit this ${esc(car)}</h3>
    <p class="muted">Best first. Check the part before you approve. New prices are estimates.</p>
    ${top.map(card).join("")}
    ${rest.length ? `<details class="why"><summary>Show ${rest.length} more</summary>${rest.map(card).join("")}</details>` : ""}
    <p class="muted"><button class="link" id="see-offers">None of these work? Order new from a supplier</button></p>
    <div id="offers"></div>`;
  hydratePhotos($("#results"));
  $("#results").querySelectorAll("details.why").forEach((d) => d.addEventListener("toggle", () => d.open && priceCheck(d), { once: true }));
  $("#results").querySelectorAll("[data-part]").forEach((b) => (b.onclick = () => selectPart(res, Number(b.dataset.part), b)));
  $("#see-offers").onclick = () => loadOffers(res);
}

async function selectPart(res, partId, button) {
  modal(`<p class="muted">Getting the checklist…</p>`);
  let a;
  try { a = await api(`/api/requests/${res.request_id}/select`, { method: "POST", body: { part_id: partId } }); }
  catch (err) { alertBox(err.message); return; }
  modal(`<h2>Check before you approve</h2>
    <p class="muted">${esc(a.part.part_name)} from the ${esc(carName(a.part))}${a.part.dealership_id !== HOME ? ` at ${esc(a.part.dealership_name)}` : ""}</p>
    <div class="checklist">${a.checklist.map((c, i) => `<label><input type="checkbox" value="${i}"> ${esc(c)}</label>`).join("")}</div>
    <details class="why"><summary>Clippy's note</summary><p>${esc(a.clippy_note)}</p></details>
    <p id="approve-msg" class="error"></p>
    <div class="row"><button id="approve" disabled>Approve</button>
      <button class="secondary" id="reject">Not this one</button></div>`);
  const boxes = [...document.querySelectorAll(".checklist input")];
  boxes.forEach((b) => (b.onchange = () => ($("#approve").disabled = !boxes.every((x) => x.checked))));
  const decide = async (decision) => {
    try {
      const r = await api(`/api/approvals/${a.id}/decide`, { method: "POST", body: { employee: EMPLOYEE, decision,
        checks_done: boxes.filter((x) => x.checked).map((x) => Number(x.value)) } });
      closeModal();
      refreshHeader();
      if (decision === "approve") {
        button.textContent = r.trade_request_id ? `Requested from ${a.part.dealership_name}` : "Reserved for this job";
        button.disabled = true;
        emit("approved", { external: Boolean(r.trade_request_id) });
      } else {
        button.textContent = "Skipped"; button.disabled = true;
      }
    } catch (err) { $("#approve-msg").textContent = err.message; }
  };
  $("#approve").onclick = () => decide("approve");
  $("#reject").onclick = () => decide("reject");
}

// ---------------------------------------------------------------- supplier offers (no match)
async function loadOffers(res) {
  $("#offers").innerHTML = `<p class="muted">Asking suppliers…</p>`;
  const o = await api(`/api/requests/${res.request_id}/offers`);
  const line = (x, ad) => `<div class="card offer">
    <div class="result"><div>
      <h3>${esc(x.supplier)} ${ad ? `<span class="pill ad">Sponsored</span>` : ""}${x.lowest_price ? `<span class="pill good">Lowest price</span>` : ""}</h3>
      <div class="sub">${ad ? `${esc(x.headline)} · ` : ""}${esc(x.kind_label)}</div></div>
      <div class="offer-right"><span><b>${money(x.price)}</b><small>${x.delivery_days} days</small></span>
        <button class="${ad ? "secondary" : ""}" data-order="${x.supplier_id}" ${ad ? `data-campaign="${x.campaign_id}"` : ""}>Order</button></div>
    </div></div>`;
  const best = o.offers.slice(0, 3);
  const rest = o.offers.slice(3);
  $("#offers").innerHTML = !o.offers.length ? `<p class="muted">No supplier covers this make yet.</p>` : `
    ${o.sponsored.map((s) => line(s, true)).join("")}
    ${best.map((x) => line(x, false)).join("")}
    ${rest.length ? `<details class="why"><summary>All ${o.offers.length} suppliers</summary>${rest.map((x) => line(x, false)).join("")}</details>` : ""}
    <p class="muted" style="font-size:12px">Sponsored listings are paid ads and always labeled. Every supplier is still listed by price.</p>`;
  const all = [...o.sponsored, ...o.offers];
  $("#offers").querySelectorAll("[data-order]").forEach((b) => (b.onclick = () => {
    const offer = all.find((x) => x.supplier_id === Number(b.dataset.order));
    openOrderDraft(res, { ...offer, campaign_id: b.dataset.campaign ? Number(b.dataset.campaign) : null }, o.part_name);
  }));
}

async function openOrderDraft(res, offer, partName) {
  const t = res.target;
  modal(`<h2>Order from ${esc(offer.supplier)}</h2>
    <p class="muted">${esc(partName)} for a ${esc(carName(t))} · ${money(offer.price)} · ${offer.delivery_days} days</p>
    <details class="why"><summary>Add a note</summary><input id="order-notes" style="width:100%;margin-top:6px" placeholder="e.g. urgent, ship to the service bay"></details>
    <div id="order-out"><div class="row"><button id="draft">Write the email with Clippy</button>
      <button class="secondary" onclick="closeModal()">Cancel</button></div></div>`);
  $("#draft").onclick = async () => {
    const notes = $("#order-notes").value || null;
    $("#order-out").innerHTML = `<p class="muted">Clippy is writing…</p>`;
    try {
      const o = await api(`/api/requests/${res.request_id}/supplier-order`, { method: "POST", body: {
        supplier_id: offer.supplier_id, campaign_id: offer.campaign_id || null,
        part_description: `${partName} for ${t.year} ${t.make} ${t.model}`, notes } });
      $("#order-out").innerHTML = `<p class="muted">To ${esc(o.supplier.email)}${o.language !== "en" ? ` · written in ${o.language.toUpperCase()}` : ""}</p>
        <pre class="email">${esc(o.subject)}\n\n${esc(o.body)}</pre>
        ${o.language !== "en" ? `<details class="why"><summary>English copy</summary><pre class="email">${esc(o.body_english)}</pre></details>` : ""}
        <div class="row"><button id="approve-order">Approve order</button><button class="secondary" onclick="closeModal()">Later</button></div>`;
      $("#approve-order").onclick = async () => {
        await api(`/api/supplier-orders/${o.id}/approve`, { method: "POST", body: { employee: EMPLOYEE } });
        modal(`<h2>Order approved</h2><p>Send it from your email to ${esc(o.supplier.email)}. It's saved in your Inbox.</p>
          <div class="row"><button onclick="closeModal()">Done</button></div>`);
        emit("order_approved");
      };
    } catch (err) { $("#order-out").innerHTML = `<p class="error">${esc(err.message)}</p>`; }
  };
}

// ---------------------------------------------------------------- browse partner parts
$("#market-details").addEventListener("toggle", (e) => { if (e.target.open) loadMarket(); });
async function loadMarket() {
  const [parts, mine] = await Promise.all([api(`/api/marketplace?dealership_id=${HOME}`), api(`/api/parts?dealership_id=${HOME}`)]);
  const ours = mine.filter((p) => p.status === "available");
  $("#market").innerHTML = parts.length ? `<table><tr><th>Part</th><th>Dealer</th><th>Price</th><th></th></tr>
    ${parts.map((p) => `<tr><td>${esc(p.part_name)}<div class="muted">from a ${esc(carName(p))}</div></td><td>${esc(p.dealership_name)}</td>
      <td>${money(p.price)}</td><td style="white-space:nowrap"><button class="small" data-buy="${p.id}" data-price="${p.price}">Buy</button>
      <button class="secondary small" data-swap="${p.id}">Swap</button></td></tr>`).join("")}</table>`
    : `<p class="muted">Nothing shared right now.</p>`;
  $("#market").querySelectorAll("[data-buy]").forEach((b) => (b.onclick = async () => {
    try {
      await api("/api/trade-requests", { method: "POST", body: { part_id: Number(b.dataset.buy), from_dealership_id: HOME,
        kind: "purchase", offer_price: Number(b.dataset.price) } });
      b.textContent = "Requested"; b.disabled = true;
    } catch (err) { alertBox(err.message); }
  }));
  $("#market").querySelectorAll("[data-swap]").forEach((b) => (b.onclick = () => {
    const theirs = parts.find((p) => p.id === Number(b.dataset.swap));
    if (!ours.length) { alertBox("You have no available parts to offer in a swap."); return; }
    modal(`<h2>Swap for ${esc(theirs.part_name)}</h2><p class="muted">From ${esc(theirs.dealership_name)}. What do you offer?</p>
      <select id="offer" style="width:100%">${ours.map((p) => `<option value="${p.id}">${esc(p.part_name)} · ${esc(carName(p))} · ${money(p.price)}</option>`).join("")}</select>
      <p id="offer-err" class="error"></p>
      <div class="row"><button id="send-offer">Send offer</button><button class="secondary" onclick="closeModal()">Cancel</button></div>`);
    $("#send-offer").onclick = async () => {
      try {
        await api("/api/trade-requests", { method: "POST", body: { part_id: theirs.id, from_dealership_id: HOME, kind: "trade",
          offered_part_id: Number($("#offer").value) } });
        closeModal(); b.textContent = "Offered"; b.disabled = true;
      } catch (err) { $("#offer-err").textContent = err.message; }
    };
  }));
}

// ================================================================ 3. Inbox
async function loadInbox() {
  const [trades, orders, ads] = await Promise.all([api(`/api/trade-requests?dealership_id=${HOME}`),
    api(`/api/supplier-orders?dealership_id=${HOME}`), api("/api/ads/report")]);
  const pending = trades.incoming.filter((t) => t.status === "pending");
  const what = (t) => (t.kind === "trade" && t.offered_part ? `swap it for their ${esc(t.offered_part.part_name)}` : `buy it for ${money(t.offer_price || t.part.price)}`);
  $("#incoming").innerHTML = pending.length ? pending.map((t) => `<div class="card"><div class="result">
      <div><h3>${esc(t.from_dealership_name)} wants your ${esc(t.part.part_name)}</h3>
        <div class="sub">They'd like to ${what(t)}${t.message ? ` · "${esc(t.message)}"` : ""}</div></div>
      <div class="row" style="margin:0"><button data-accept="${t.id}">Accept</button><button class="secondary" data-decline="${t.id}">Decline</button></div>
    </div></div>`).join("") : `<div class="card quiet"><p class="muted" style="margin:0">Nothing waiting on you.</p></div>`;
  const respond = (id, decision) => api(`/api/trade-requests/${id}/respond`, { method: "POST", body: { dealership_id: HOME, decision } })
    .then(() => { loadInbox(); refreshHeader(); if (decision === "accept") emit("trade_accepted"); })
    .catch((err) => alertBox(err.message));
  $("#incoming").querySelectorAll("[data-accept]").forEach((b) => (b.onclick = () => respond(b.dataset.accept, "accept")));
  $("#incoming").querySelectorAll("[data-decline]").forEach((b) => (b.onclick = () => respond(b.dataset.decline, "decline")));

  const history = [
    ...trades.outgoing.map((t) => `You asked for a ${esc(t.part.part_name)} · <b>${t.status}</b>`),
    ...trades.incoming.filter((t) => t.status !== "pending").map((t) => `${esc(t.from_dealership_name)} asked for your ${esc(t.part.part_name)} · <b>${t.status}</b>`),
    ...orders.map((o) => `Order to ${esc(o.supplier_name)}${o.quoted_price ? ` · ${money(o.quoted_price)}` : ""} · <b>${o.status === "draft" ? "draft" : "approved"}</b>`),
  ];
  $("#orders").innerHTML = history.length ? `<h3 style="margin-top:24px">History</h3>
    <table>${history.map((h) => `<tr><td>${h}</td></tr>`).join("")}</table>` : "";

  $("#ads").innerHTML = `<p>Revenue from sponsored supplier listings: <b>${money(ads.revenue)}</b> <span class="muted">(suppliers pay per click)</span></p>
    <table><tr><th>Advertiser</th><th>Per click</th><th>Shown</th><th>Clicks</th><th>Spent</th></tr>
    ${ads.campaigns.map((c) => `<tr><td>${esc(c.supplier)}</td><td>${money(c.bid_per_click)}</td><td>${c.impressions}</td>
      <td>${c.clicks}</td><td>$${c.spent.toFixed(2)} of ${money(c.budget)}</td></tr>`).join("")}</table>`;
}

// ================================================================ boot
(async function init() {
  const [dealers, cats] = await Promise.all([api("/api/dealerships"), api("/api/categories")]);
  const sel = $("#dealer-select");
  sel.innerHTML = dealers.map((d) => `<option value="${d.id}" ${d.id === HOME ? "selected" : ""}>${esc(d.name)}</option>`).join("");
  sel.onchange = () => setDealer(sel.value);
  $("#category").innerHTML = `<option value="">Which part?</option>` + cats.map((c) => `<option value="${c}">${label(c)}</option>`).join("");
  $("#reset-demo").onclick = async () => {
    await api("/api/demo/reset", { method: "POST" });
    $("#add-parts").innerHTML = ""; $("#results").innerHTML = "";
    emit("reset"); setDealer(1); showTab("find");
  };
  refreshHeader();
})();
